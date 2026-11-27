from sqlalchemy import (CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON, String, Table,
                        UniqueConstraint)

from core.db import metadata

# 检测单的双盲定案：每张检测单同一时刻只允许一条未撤销定案，撤销后可重新发起。
adjudications = Table(
    'review_adjudications', metadata,
    Column('code', String(24), primary_key=True),
    Column('measurement_code', String(24), ForeignKey('card_measurements.code'), nullable=False),
    Column('round', Integer, nullable=False, default=1),
    Column('state', String(12), nullable=False, default='open'),
    Column('final_category', String(24)),
    Column('finalized_by', String(100)),
    Column('finalized_at', DateTime),
    Column('opened_by', String(100), nullable=False),
    Column('revoked_by', String(100)),
    Column('revoked_at', DateTime),
    Column('revoke_reason', String(200)),
    UniqueConstraint('measurement_code', 'round'),
    CheckConstraint("state IN ('open','disputed','finalized','revoked')"),
    CheckConstraint("final_category IS NULL OR final_category IN ('clean','soft_focus','color_shift','flicker')"),
    # 定案与撤销互斥；未撤销的定案必须已经得出类别
    CheckConstraint("(state='revoked') = (revoked_at IS NOT NULL)"),
    CheckConstraint("state IN ('open','disputed','revoked') OR (final_category IS NOT NULL AND finalized_at IS NOT NULL)"),
)

# 每个复核账号在一轮定案中只能给出一次意见，提交后本人之外、定案之前互不可见。
verdicts = Table(
    'review_verdicts', metadata,
    Column('code', String(28), primary_key=True),
    Column('adjudication_code', String(24), ForeignKey('review_adjudications.code'), nullable=False),
    Column('reviewer', String(100), nullable=False),
    Column('category', String(24), nullable=False),
    Column('submitted_at', DateTime, nullable=False),
    UniqueConstraint('adjudication_code', 'reviewer'),
    CheckConstraint("category IN ('clean','soft_focus','color_shift','flicker')"),
)

# 漏判成绩快照：发布即定格；撤销相关定案会把活跃快照撤下，但快照内容与当时定案永久留痕。
scoreboards = Table(
    'review_scoreboards', metadata,
    Column('code', String(24), primary_key=True),
    Column('version', Integer, nullable=False, unique=True),
    Column('state', String(12), nullable=False, default='active'),
    Column('categories', JSON, nullable=False),
    Column('summary', JSON, nullable=False),
    Column('basis', JSON, nullable=False),
    Column('published_by', String(100), nullable=False),
    Column('published_at', DateTime, nullable=False),
    Column('withdrawn_by', String(100)),
    Column('withdrawn_at', DateTime),
    CheckConstraint("state IN ('active','withdrawn')"),
    CheckConstraint('version >= 1'),
)
