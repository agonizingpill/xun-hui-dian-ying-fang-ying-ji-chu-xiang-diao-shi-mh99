"""双盲封存判定与字段遮蔽。

独立于业务事务模块，避免 core.queueing / domain.catalog 与 domain.review 之间的循环导入。
复核账号（含第三人）在检测单未定案期间，看不到模型判别和彼此的意见。
"""

from sqlalchemy import select

from core.roles import Role
from domain.booth_tables import measurements
from domain.review_tables import adjudications
from domain.states import AdjudicationState

REVIEW_ACCOUNTS = (Role.REVIEWER, Role.REVIEWER2, Role.CHIEF)
OPEN_STATES = (AdjudicationState.OPEN, AdjudicationState.DISPUTED)
SEALED_RESULT_FIELDS = ('artifact', 'probability', 'votes')
# 双盲阶段对复核账号屏蔽的模型判别字段与内部状态字段
HIDDEN_FIELDS = ('artifact', 'probability', 'votes', 'model_version',
                 'compute_token', 'measured_by')


def open_measurement_codes(conn):
    """所有处于未定案状态（待双盲 / 意见不合待第三人）的检测单。"""
    rows = conn.execute(select(adjudications.c.measurement_code).where(
        adjudications.c.state.in_(OPEN_STATES))).mappings()
    return {row['measurement_code'] for row in rows}


def is_review_account(user):
    return user['role'] in REVIEW_ACCOUNTS


def measurement_sealed(conn, measurement_code, user):
    if not is_review_account(user):
        return False
    return measurement_code in open_measurement_codes(conn)


def token_sealed(conn, token, user):
    """计算任务签入检测单后，按该检测单的定案状态封存；未签入时提交人可正常查看。"""
    if not is_review_account(user):
        return False
    row = conn.execute(select(measurements.c.code).where(
        measurements.c.compute_token == token)).mappings().first()
    if row is None:
        return False
    return row['code'] in open_measurement_codes(conn)


def blind(measurement):
    """双盲阶段对复核账号隐藏模型判别，只留原始读数。"""
    return {key: value for key, value in measurement.items() if key not in HIDDEN_FIELDS}


def masked_measurement(conn, measurement, user):
    if measurement_sealed(conn, measurement['code'], user):
        return blind(measurement)
    return measurement
