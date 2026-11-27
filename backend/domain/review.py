from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select

from core.audit import record
from core.db import transaction
from core.roles import Role
from domain import scoreboard as scores
from domain.blind import (OPEN_STATES, blind, is_review_account, masked_measurement,
                          open_measurement_codes)
from domain.booth_tables import measurements
from domain.catalog import lookup, records
from domain.review_tables import adjudications, scoreboards, verdicts
from domain.states import AdjudicationState, ScoreboardState


def now():
    return datetime.now(timezone.utc)


def active_for_measurement(conn, measurement_code, lock=False):
    statement = (select(adjudications).where(adjudications.c.measurement_code == measurement_code,
                 adjudications.c.state != AdjudicationState.REVOKED).order_by(adjudications.c.round.desc()))
    if lock:
        statement = statement.with_for_update()
    row = conn.execute(statement).mappings().first()
    return dict(row) if row else None


def open_adjudication(form, user):
    with transaction() as conn:
        lookup(conn, measurements, form.measurement_code)
        existing = active_for_measurement(conn, form.measurement_code, lock=True)
        if existing:
            raise HTTPException(409, '该检测单已有进行中的定案，定案前不能重复发起')
        round_no = conn.execute(
            select(adjudications.c.round).where(
                adjudications.c.measurement_code == form.measurement_code)).mappings().all()
        next_round = len(round_no) + 1
        conn.execute(adjudications.insert().values(
            code=form.code, measurement_code=form.measurement_code, round=next_round,
            state=AdjudicationState.OPEN, opened_by=user['sub']))
        record(conn, user, f'adjudication-open:{form.code}:{form.measurement_code}')
        return lookup(conn, adjudications, form.code)


def submit_verdict(form, user):
    with transaction() as conn:
        case = lookup(conn, adjudications, form.adjudication_code, lock=True)
        if case['state'] == AdjudicationState.REVOKED:
            raise HTTPException(409, '该定案已被撤销，请在重新发起的定案中提交意见')
        if case['state'] == AdjudicationState.FINALIZED:
            raise HTTPException(409, '该检测单已定案，意见不再接受修改')
        mine = conn.execute(select(verdicts).where(
            verdicts.c.adjudication_code == form.adjudication_code,
            verdicts.c.reviewer == user['sub'])).mappings().first()
        if mine:
            raise HTTPException(409, '你已提交过本轮意见，双盲意见提交后不可更改')
        # 一轮定案只收两个独立复核账号的意见
        given = records(conn, verdicts, (verdicts.c.adjudication_code == form.adjudication_code,))
        if len(given) >= 2:
            raise HTTPException(409, '本轮两个复核名额已用完，等待第三人定案')
        conn.execute(verdicts.insert().values(
            code=f"{form.adjudication_code}-V{len(given) + 1}",
            adjudication_code=form.adjudication_code, reviewer=user['sub'],
            category=form.category, submitted_at=now()))
        all_verdicts = records(conn, verdicts, (verdicts.c.adjudication_code == form.adjudication_code,))
        state = case['state']
        if len(all_verdicts) == 2:
            categories = {item['category'] for item in all_verdicts}
            if len(categories) == 1:
                # 两名复核意见一致：自动定案
                state = AdjudicationState.FINALIZED
                conn.execute(adjudications.update().where(
                    adjudications.c.code == form.adjudication_code).values(
                    state=state, final_category=all_verdicts[0]['category'],
                    finalized_by='review-consensus', finalized_at=now()))
            else:
                # 意见不合：转第三人
                state = AdjudicationState.DISPUTED
                conn.execute(adjudications.update().where(
                    adjudications.c.code == form.adjudication_code).values(state=state))
        record(conn, user, f'verdict:{form.adjudication_code}:{form.category}')
        return {'adjudication_code': form.adjudication_code, 'state': state,
                'my_category': form.category, 'opinions': len(all_verdicts)}


def arbitrate(form, user):
    with transaction() as conn:
        case = lookup(conn, adjudications, form.adjudication_code, lock=True)
        if case['state'] != AdjudicationState.DISPUTED:
            raise HTTPException(409, '只有两名复核意见不合的定案才能请第三人定案')
        given = records(conn, verdicts, (verdicts.c.adjudication_code == form.adjudication_code,))
        if len(given) != 2 or len({item['category'] for item in given}) < 2:
            raise HTTPException(409, '定案材料不完整，第三人介入需要两份不同意见')
        conn.execute(adjudications.update().where(
            adjudications.c.code == form.adjudication_code).values(
            state=AdjudicationState.FINALIZED, final_category=form.category,
            finalized_by=user['sub'], finalized_at=now()))
        record(conn, user, f'arbitrate:{form.adjudication_code}:{form.category}')
        return lookup(conn, adjudications, form.adjudication_code)


def finalized_cases(conn, lock=False):
    """当前生效（未撤销）的定案样本，关联模型判别用于漏判统计。"""
    statement = (select(
        adjudications.c.code.label('code'),
        adjudications.c.measurement_code.label('measurement_code'),
        adjudications.c.round.label('round'),
        adjudications.c.final_category.label('final_category'),
        measurements.c.artifact.label('model_artifact'),
        measurements.c.probability.label('model_probability'),
        measurements.c.model_version.label('model_version'))
        .select_from(adjudications)
        .join(measurements, measurements.c.code == adjudications.c.measurement_code)
        .where(adjudications.c.state == AdjudicationState.FINALIZED)
        .order_by(adjudications.c.code))
    if lock:
        statement = statement.with_for_update()
    return [dict(row) for row in conn.execute(statement).mappings()]


def revoke(form, user):
    with transaction() as conn:
        # 先锁定定案行；与发布事务在此串行，先到者决定并发结果
        case = lookup(conn, adjudications, form.adjudication_code, lock=True)
        if case['state'] == AdjudicationState.REVOKED:
            raise HTTPException(409, '该定案已经撤销，等待重新定案')
        if case['state'] != AdjudicationState.FINALIZED:
            raise HTTPException(409, '只有已定案的检测单才能撤销，未定案意见可直接在定案中处理')
        # 锁定并撤下所有仍在发布中的成绩快照（快照内容保留）
        active_boards = conn.execute(select(scoreboards).where(
            scoreboards.c.state == ScoreboardState.ACTIVE).with_for_update()).mappings()
        withdrawn = []
        for board in active_boards:
            conn.execute(scoreboards.update().where(scoreboards.c.code == board['code']).values(
                state=ScoreboardState.WITHDRAWN, withdrawn_by=user['sub'], withdrawn_at=now()))
            withdrawn.append(board['code'])
        next_round = case['round'] + 1
        conn.execute(adjudications.update().where(
            adjudications.c.code == form.adjudication_code).values(
            state=AdjudicationState.REVOKED, revoked_by=user['sub'], revoked_at=now(),
            revoke_reason=form.reason))
        # 撤销后立即重新开放一轮定案，相关成绩在重新定案前保持失效
        reopen_code = f"{form.adjudication_code}-R{next_round}"
        conn.execute(adjudications.insert().values(
            code=reopen_code, measurement_code=case['measurement_code'], round=next_round,
            state=AdjudicationState.OPEN, opened_by=user['sub']))
        record(conn, user, f'adjudication-revoke:{form.adjudication_code}')
        return {'revoked': form.adjudication_code, 'reopened': reopen_code,
                'withdrawn_scoreboards': withdrawn}


def publish(form, user):
    with transaction() as conn:
        # 锁定所有定案行，确保与撤销事务互斥
        conn.execute(select(adjudications).with_for_update()).mappings().all()
        pending = conn.execute(select(adjudications.c.code).where(
            adjudications.c.state.in_(OPEN_STATES))).mappings().all()
        if pending:
            raise HTTPException(409, '尚有 ' + str(len(pending)) + ' 份检测单未定案，成绩不能发布')
        cases = finalized_cases(conn, lock=True)
        if not scores.ready(cases):
            raise HTTPException(409, '还没有任何已定案检测单，无法计算漏判成绩')
        # 撤销先提交时，相关定案已不在生效样本内，旧成绩自然发不出来
        previous = conn.execute(select(scoreboards).with_for_update()).mappings().all()
        if any(board['state'] == ScoreboardState.ACTIVE for board in previous):
            raise HTTPException(409, '已有发布中的成绩，撤销或撤下后才能重新发布')
        version = max((board['version'] for board in previous), default=0) + 1
        report = scores.build(cases)
        basis = [{'adjudication_code': item['code'], 'measurement_code': item['measurement_code'],
                  'final_category': item['final_category'], 'model_artifact': item['model_artifact'],
                  'model_probability': item['model_probability']} for item in cases]
        conn.execute(scoreboards.insert().values(
            code=form.code, version=version, state=ScoreboardState.ACTIVE,
            categories=report['categories'], summary=report['summary'], basis=basis,
            published_by=user['sub'], published_at=now()))
        record(conn, user, f'scoreboard-publish:{form.code}:v{version}')
        return lookup(conn, scoreboards, form.code)


def withdraw_scoreboard(form, user):
    with transaction() as conn:
        board = lookup(conn, scoreboards, form.code, lock=True)
        if board['state'] != ScoreboardState.ACTIVE:
            raise HTTPException(409, '该成绩快照已撤下')
        conn.execute(scoreboards.update().where(scoreboards.c.code == form.code).values(
            state=ScoreboardState.WITHDRAWN, withdrawn_by=user['sub'], withdrawn_at=now()))
        record(conn, user, f'scoreboard-withdraw:{form.code}')
        return lookup(conn, scoreboards, form.code)


def worklist(user):
    with transaction() as conn:
        # 两张表都有 code，显式别名避免结果列相互覆盖
        stmt = select(
            adjudications.c.code.label('adj_code'),
            adjudications.c.measurement_code.label('measurement_code'),
            adjudications.c.round.label('round'),
            adjudications.c.state.label('adj_state'),
            adjudications.c.final_category, adjudications.c.finalized_by,
            adjudications.c.finalized_at, adjudications.c.opened_by,
            adjudications.c.revoked_by, adjudications.c.revoked_at, adjudications.c.revoke_reason,
            *[measurements.c[key].label('m_' + key) for key in measurements.c.keys()]
        ).select_from(adjudications).join(
            measurements, measurements.c.code == adjudications.c.measurement_code
        ).order_by(adjudications.c.round, adjudications.c.code)
        rows = [dict(r) for r in conn.execute(stmt).mappings()]
        items = []
        blind_codes = open_measurement_codes(conn)
        for case in rows:
            measurement = {key: case['m_' + key] for key in measurements.c.keys()}
            adjudication = {
                'code': case['adj_code'], 'measurement_code': case['measurement_code'],
                'round': case['round'], 'state': case['adj_state'],
                'final_category': case['final_category'], 'finalized_by': case['finalized_by'],
                'finalized_at': case['finalized_at'], 'opened_by': case['opened_by'],
                'revoked_by': case['revoked_by'], 'revoked_at': case['revoked_at'],
                'revoke_reason': case['revoke_reason'],
            }
            if measurement['code'] in blind_codes and is_review_account(user):
                measurement = blind(measurement)
            given = records(conn, verdicts, (verdicts.c.adjudication_code == adjudication['code'],))
            visible = []
            for item in given:
                # 双盲期间复核员只能看到自己的意见；定案/撤销后全员可见
                own = item['reviewer'] == user['sub']
                sealed = adjudication['state'] in OPEN_STATES
                if sealed and not own and user['role'] in (Role.REVIEWER, Role.REVIEWER2):
                    visible.append({'reviewer': '（双盲封存）', 'category': None,
                                    'submitted_at': item['submitted_at']})
                else:
                    visible.append(dict(item))
            items.append({'adjudication': adjudication,
                          'measurement': measurement, 'verdicts': visible})
        return {'items': items}


def detail(code, user):
    with transaction() as conn:
        case = lookup(conn, adjudications, code)
        measurement = lookup(conn, measurements, case['measurement_code'])
        given = records(conn, verdicts, (verdicts.c.adjudication_code == code,))
        sealed = case['state'] in OPEN_STATES
        visible = []
        for item in given:
            own = item['reviewer'] == user['sub']
            if sealed and not own and user['role'] in (Role.REVIEWER, Role.REVIEWER2):
                visible.append({'reviewer': '（双盲封存）', 'category': None,
                                'submitted_at': item['submitted_at']})
            else:
                visible.append(dict(item))
        return {'adjudication': case,
                'measurement': masked_measurement(conn, measurement, user), 'verdicts': visible}


def board():
    with transaction() as conn:
        published = [dict(row) for row in conn.execute(
            select(scoreboards).order_by(scoreboards.c.version.desc())).mappings()]
        cases = finalized_cases(conn)
        live = scores.build(cases) if cases else None
        active = next((item for item in published if item['state'] == ScoreboardState.ACTIVE), None)
        return {'active': active, 'history': published, 'live_preview': live,
                'finalized_count': len(cases)}
