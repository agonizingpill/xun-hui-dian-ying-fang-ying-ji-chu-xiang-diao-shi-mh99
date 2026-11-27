"""双盲复核域集成测试（标准库 unittest + SQLite 内存库，不依赖 MySQL/Redis）。

运行：python -m tests.test_review
"""
import os
import sys
import unittest

# 必须在导入业务模块前注入环境变量
os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import core.db as db  # noqa: E402
from core.roles import Role  # noqa: E402
from domain import review, scoreboard as scores  # noqa: E402
from domain.booth_tables import booths, measurements  # noqa: E402
from domain.review_tables import adjudications, scoreboards  # noqa: E402
from domain.schema import (Arbitration, OpenAdjudication, PublishBoard, Revocation,  # noqa: E402
                           Verdict)
from domain.states import AdjudicationState, ScoreboardState  # noqa: E402

# 单一连接的内存库，配合 with_for_update 无害
db.engine = create_engine('sqlite://', connect_args={'check_same_thread': False},
                          poolclass=StaticPool)

REVIEWER_A = {'sub': 'reviewer@demo.test', 'role': Role.REVIEWER}
REVIEWER_B = {'sub': 'reviewer2@demo.test', 'role': Role.REVIEWER2}
CHIEF = {'sub': 'chief@demo.test', 'role': Role.CHIEF}
OPERATOR = {'sub': 'operator@demo.test', 'role': Role.OPERATOR}
VIEWER = {'sub': 'viewer@demo.test', 'role': Role.VIEWER}


def user(role):
    return {'sub': f'{role}@demo.test', 'role': role}


class ReviewTest(unittest.TestCase):
    def setUp(self):
        db.metadata.drop_all(db.engine)
        db.metadata.create_all(db.engine)
        with db.transaction() as conn:
            conn.execute(booths.insert().values(
                code='LM-T1', venue='测试场', projector='RIG-X', mount='PL',
                title_card='GRID-1', show_slot='测试场', state='powered',
                receipt_revision=1, optical_epoch=0))

    def add_measurement(self, code, artifact, probability=.8):
        with db.transaction() as conn:
            conn.execute(measurements.insert().values(
                code=code, booth_code='LM-T1', source_measurement=None, card='GRID-1',
                receipt_revision=1, optical_epoch=0, edge_loss=.5, color_error=.1,
                flicker_index=.1, frame_var=.1, artifact=artifact, probability=probability,
                votes={artifact: probability}, model_version='m1',
                compute_token=('tok' + code).lower().replace('-', '')[:32].ljust(32, '0'),
                measured_by='operator@demo.test'))

    def open(self, measurement, code):
        return review.open_adjudication(
            OpenAdjudication(code=code, measurement_code=measurement), CHIEF)

    def verdict(self, adj, category, actor):
        return review.submit_verdict(
            Verdict(adjudication_code=adj, category=category), actor)

    # ---- 纯函数：漏判成绩 ----
    def test_scoreboard_math(self):
        cases = [
            {'final_category': 'soft_focus', 'model_artifact': 'clean'},       # 漏判
            {'final_category': 'soft_focus', 'model_artifact': 'soft_focus'},  # 判对
            {'final_category': 'color_shift', 'model_artifact': 'clean'},      # 漏判
            {'final_category': 'flicker', 'model_artifact': 'flicker'},        # 判对
            {'final_category': 'clean', 'model_artifact': 'clean'},            # 干净，不入漏判
        ]
        report = scores.build(cases)
        self.assertEqual(report['categories']['soft_focus']['finalized'], 2)
        self.assertEqual(report['categories']['soft_focus']['missed'], 1)
        self.assertAlmostEqual(report['categories']['soft_focus']['miss_rate'], .5)
        self.assertEqual(report['categories']['color_shift']['miss_rate'], 1.0)
        self.assertEqual(report['categories']['flicker']['miss_rate'], 0.0)
        self.assertEqual(report['summary']['anomaly_total'], 4)
        self.assertEqual(report['summary']['missed_total'], 2)
        self.assertAlmostEqual(report['summary']['overall_miss_rate'], .5)
        self.assertEqual(report['summary']['model_clean_total'], 3)
        self.assertFalse(scores.build([])['summary']['anomaly_total'])
        self.assertFalse(scores.ready([]))
        self.assertTrue(scores.ready(cases))

    # ---- 双盲一致：自动定案 ----
    def test_consensus_finalizes(self):
        self.add_measurement('RD-1', 'soft_focus')
        self.open('RD-1', 'ADJ-1-A01')
        r1 = self.verdict('ADJ-1-A01', 'soft_focus', REVIEWER_A)
        self.assertEqual(r1['state'], AdjudicationState.OPEN)
        r2 = self.verdict('ADJ-1-A01', 'soft_focus', REVIEWER_B)
        self.assertEqual(r2['state'], AdjudicationState.FINALIZED)
        with db.transaction() as conn:
            case = review.lookup(conn, adjudications, 'ADJ-1-A01')
        self.assertEqual(case['final_category'], 'soft_focus')
        self.assertEqual(case['finalized_by'], 'review-consensus')

    # ---- 意见不合：第三人定案 ----
    def test_dispute_goes_to_chief(self):
        self.add_measurement('RD-2', 'clean', .7)
        self.open('RD-2', 'ADJ-2-A01')
        self.verdict('ADJ-2-A01', 'clean', REVIEWER_A)
        r = self.verdict('ADJ-2-A01', 'color_shift', REVIEWER_B)
        self.assertEqual(r['state'], AdjudicationState.DISPUTED)
        # 第三人不能在非争议状态定案；这里正是争议态
        out = review.arbitrate(Arbitration(adjudication_code='ADJ-2-A01',
                                           category='color_shift'), CHIEF)
        self.assertEqual(out['state'], AdjudicationState.FINALIZED)
        self.assertEqual(out['final_category'], 'color_shift')
        self.assertEqual(out['finalized_by'], CHIEF['sub'])

    def test_chief_cannot_arbitrate_consensus(self):
        self.add_measurement('RD-2B', 'clean')
        self.open('RD-2B', 'ADJ-2B-A01')
        self.verdict('ADJ-2B-A01', 'clean', REVIEWER_A)
        self.verdict('ADJ-2B-A01', 'clean', REVIEWER_B)
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            review.arbitrate(Arbitration(adjudication_code='ADJ-2B-A01',
                                         category='flicker'), CHIEF)
        self.assertEqual(ctx.exception.status_code, 409)

    # ---- 双盲规则：不可重复、不可改、看不到对方和模型 ----
    def test_blind_rules(self):
        from fastapi import HTTPException
        self.add_measurement('RD-3', 'soft_focus', .91)
        self.open('RD-3', 'ADJ-3-A01')
        self.verdict('ADJ-3-A01', 'soft_focus', REVIEWER_A)
        # 本人不能重复提交
        with self.assertRaises(HTTPException) as ctx:
            self.verdict('ADJ-3-A01', 'clean', REVIEWER_A)
        self.assertEqual(ctx.exception.status_code, 409)
        # B 看不到 A 的意见，也看不到模型判别
        view = review.detail('ADJ-3-A01', REVIEWER_B)
        self.assertNotIn('artifact', view['measurement'])
        self.assertNotIn('probability', view['measurement'])
        self.assertNotIn('votes', view['measurement'])
        other = [v for v in view['verdicts'] if v['reviewer'] != REVIEWER_B['sub']][0]
        self.assertIsNone(other['category'])
        # A 能看到自己的意见
        own_view = review.detail('ADJ-3-A01', REVIEWER_A)
        mine = [v for v in own_view['verdicts'] if v['reviewer'] == REVIEWER_A['sub']][0]
        self.assertEqual(mine['category'], 'soft_focus')
        # 作业员不受双盲限制，仍可看到模型判别
        op_view = review.detail('ADJ-3-A01', OPERATOR)
        self.assertEqual(op_view['measurement']['artifact'], 'soft_focus')

    def test_cannot_open_twice(self):
        from fastapi import HTTPException
        self.add_measurement('RD-4', 'clean')
        self.open('RD-4', 'ADJ-4-A01')
        with self.assertRaises(HTTPException) as ctx:
            self.open('RD-4', 'ADJ-4-X')
        self.assertEqual(ctx.exception.status_code, 409)

    def test_verdict_after_finalize_rejected(self):
        from fastapi import HTTPException
        self.add_measurement('RD-5', 'flicker')
        self.open('RD-5', 'ADJ-5-A01')
        self.verdict('ADJ-5-A01', 'flicker', REVIEWER_A)
        self.verdict('ADJ-5-A01', 'flicker', REVIEWER_B)
        with self.assertRaises(HTTPException) as ctx:
            self.verdict('ADJ-5-A01', 'clean', REVIEWER_A)
        self.assertEqual(ctx.exception.status_code, 409)

    # ---- 发布：必须全部定案 ----
    def test_publish_requires_all_finalized(self):
        from fastapi import HTTPException
        self.add_measurement('RD-6', 'clean')
        self.open('RD-6', 'ADJ-6-A01')
        with self.assertRaises(HTTPException) as ctx:
            review.publish(PublishBoard(code='SCORE-1'), CHIEF)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_publish_snapshot_and_miss_rate(self):
        # M1：定案软焦，模型判干净 → 漏判
        self.add_measurement('RD-7', 'clean', .62)
        self.open('RD-7', 'ADJ-7-A01')
        self.verdict('ADJ-7-A01', 'soft_focus', REVIEWER_A)
        self.verdict('ADJ-7-A01', 'soft_focus', REVIEWER_B)
        # M2：定案色偏，模型判色偏 → 判对
        self.add_measurement('RD-8', 'color_shift', .86)
        self.open('RD-8', 'ADJ-8-A01')
        self.verdict('ADJ-8-A01', 'color_shift', REVIEWER_A)
        self.verdict('ADJ-8-A01', 'color_shift', REVIEWER_B)
        board = review.publish(PublishBoard(code='SCORE-V1'), CHIEF)
        self.assertEqual(board['state'], ScoreboardState.ACTIVE)
        self.assertEqual(board['version'], 1)
        self.assertEqual(board['categories']['soft_focus']['missed'], 1)
        self.assertEqual(board['categories']['soft_focus']['miss_rate'], 1.0)
        self.assertEqual(board['categories']['color_shift']['miss_rate'], 0.0)
        self.assertEqual(len(board['basis']), 2)
        # 不能重复发布
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            review.publish(PublishBoard(code='SCORE-V2'), CHIEF)
        self.assertEqual(ctx.exception.status_code, 409)

    # ---- 撤销：成绩失效并留痕，重新定案后再发布 ----
    def test_revoke_withdraws_and_reopens(self):
        self.add_measurement('RD-9', 'clean', .7)
        self.open('RD-9', 'ADJ-9-A01')
        self.verdict('ADJ-9-A01', 'flicker', REVIEWER_A)
        self.verdict('ADJ-9-A01', 'flicker', REVIEWER_B)
        board = review.publish(PublishBoard(code='SCORE-R1'), CHIEF)
        result = review.revoke(Revocation(adjudication_code='ADJ-9-A01',
                                          reason='校准卡批次错误'), CHIEF)
        # 已发布成绩被撤下
        self.assertIn(board['code'], result['withdrawn_scoreboards'])
        with db.transaction() as conn:
            old = review.lookup(conn, adjudications, 'ADJ-9-A01')
            stored = review.lookup(conn, scoreboards, board['code'])
        self.assertEqual(old['state'], AdjudicationState.REVOKED)
        self.assertEqual(stored['state'], ScoreboardState.WITHDRAWN)
        # 快照内容保留：定案类别仍在
        self.assertEqual(stored['basis'][0]['final_category'], 'flicker')
        # 新一轮定案已开放
        self.assertEqual(result['reopened'], 'ADJ-9-A01-R2')
        with db.transaction() as conn:
            reopened = review.lookup(conn, adjudications, result['reopened'])
        self.assertEqual(reopened['state'], AdjudicationState.OPEN)
        self.assertEqual(reopened['round'], 2)
        # 撤销后旧成绩发不出：重新定案完成前发布被拒（存在未定案）
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            review.publish(PublishBoard(code='SCORE-R2'), CHIEF)
        self.assertEqual(ctx.exception.status_code, 409)
        # 重新定案
        self.verdict(result['reopened'], 'soft_focus', REVIEWER_A)
        self.verdict(result['reopened'], 'soft_focus', REVIEWER_B)
        new_board = review.publish(PublishBoard(code='SCORE-R2'), CHIEF)
        self.assertEqual(new_board['version'], 2)
        self.assertEqual(new_board['categories']['soft_focus']['finalized'], 1)
        # 漏判重算依据的是新定案（模型 clean + 定案 soft_focus → 漏判）
        self.assertEqual(new_board['categories']['soft_focus']['missed'], 1)

    def test_revoke_requires_finalized(self):
        from fastapi import HTTPException
        self.add_measurement('RD-10', 'clean')
        self.open('RD-10', 'ADJ-10-A01')
        with self.assertRaises(HTTPException) as ctx:
            review.revoke(Revocation(adjudication_code='ADJ-10-A01', reason='测试'), CHIEF)
        self.assertEqual(ctx.exception.status_code, 409)

    # ---- 并发语义：撤销先于发布 → 旧成绩发不出 ----
    def test_race_revoke_first_blocks_stale_publish(self):
        self.add_measurement('RD-11', 'clean', .7)
        self.open('RD-11', 'ADJ-11-A01')
        self.verdict('ADJ-11-A01', 'soft_focus', REVIEWER_A)
        self.verdict('ADJ-11-A01', 'soft_focus', REVIEWER_B)
        review.publish(PublishBoard(code='SCORE-C1'), CHIEF)
        # 撤销先提交
        review.revoke(Revocation(adjudication_code='ADJ-11-A01', reason='并发测试'), CHIEF)
        # 随后的发布：存在重新开放的未定案 → 失败，旧成绩发不出
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            review.publish(PublishBoard(code='SCORE-C2'), CHIEF)
        self.assertEqual(ctx.exception.status_code, 409)

    # ---- 并发语义：发布先于撤销 → 撤下成绩但留快照 ----
    def test_race_publish_first_then_revoke_keeps_snapshot(self):
        self.add_measurement('RD-12', 'soft_focus', .8)
        self.open('RD-12', 'ADJ-12-A01')
        self.verdict('ADJ-12-A01', 'soft_focus', REVIEWER_A)
        self.verdict('ADJ-12-A01', 'soft_focus', REVIEWER_B)
        board = review.publish(PublishBoard(code='SCORE-P1'), CHIEF)
        result = review.revoke(Revocation(adjudication_code='ADJ-12-A01', reason='后到的撤销'), CHIEF)
        self.assertEqual(result['withdrawn_scoreboards'], [board['code']])
        view = review.board()
        self.assertIsNone(view['active'])
        self.assertEqual(view['history'][0]['state'], ScoreboardState.WITHDRAWN)
        # 历史快照内容仍可追溯
        self.assertEqual(view['history'][0]['basis'][0]['final_category'], 'soft_focus')

    # ---- 权限边界 ----
    def test_roles(self):
        from fastapi import HTTPException
        from core.auth import allow
        allow(REVIEWER_A, (Role.REVIEWER, Role.REVIEWER2))
        allow(CHIEF, (Role.CHIEF,))
        allow(VIEWER, tuple(Role))
        with self.assertRaises(HTTPException):
            allow(OPERATOR, (Role.CHIEF,))
        with self.assertRaises(HTTPException):
            allow(REVIEWER_A, (Role.CHIEF,))
        with self.assertRaises(HTTPException):
            allow(CHIEF, (Role.REVIEWER, Role.REVIEWER2))

    # ---- 看板：撤销后成绩失效，重新定案后重算 ----
    def test_board_live_preview(self):
        self.add_measurement('RD-13', 'clean', .66)
        self.open('RD-13', 'ADJ-13-A01')
        self.verdict('ADJ-13-A01', 'color_shift', REVIEWER_A)
        self.verdict('ADJ-13-A01', 'color_shift', REVIEWER_B)
        view = review.board()
        self.assertEqual(view['finalized_count'], 1)
        self.assertEqual(view['live_preview']['categories']['color_shift']['missed'], 1)
        self.assertIsNone(view['active'])  # 尚未发布

    # ---- join 两张都含 code 的表时，单号不得串列 ----
    def test_worklist_code_columns_not_collapsed(self):
        self.add_measurement('RD-14', 'soft_focus', .8)
        self.open('RD-14', 'ADJ-14-A01')
        view = review.worklist(CHIEF)
        item = next(x for x in view['items'] if x['adjudication']['code'] == 'ADJ-14-A01')
        self.assertEqual(item['adjudication']['code'], 'ADJ-14-A01')
        self.assertEqual(item['measurement']['code'], 'RD-14')  # 不能被定案单号覆盖
        cases = None
        with db.transaction() as conn:
            cases = review.finalized_cases(conn)
        # 未定案前不进入成绩样本
        self.assertEqual(cases, [])
        self.verdict('ADJ-14-A01', 'soft_focus', REVIEWER_A)
        self.verdict('ADJ-14-A01', 'soft_focus', REVIEWER_B)
        with db.transaction() as conn:
            cases = review.finalized_cases(conn)
        self.assertEqual(cases[0]['code'], 'ADJ-14-A01')
        self.assertEqual(cases[0]['measurement_code'], 'RD-14')
        self.assertEqual(cases[0]['model_artifact'], 'soft_focus')


if __name__ == '__main__':
    unittest.main(verbosity=2)
