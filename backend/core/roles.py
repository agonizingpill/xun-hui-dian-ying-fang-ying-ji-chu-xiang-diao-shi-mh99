from enum import StrEnum

class Role(StrEnum):
    OPERATOR = 'operator'
    REVIEWER = 'reviewer'
    REVIEWER2 = 'reviewer2'
    CHIEF = 'chief'
    VIEWER = 'viewer'

WRITE = (Role.OPERATOR, Role.REVIEWER, Role.REVIEWER2)
# 双盲复核：两个相互独立的复核账号
REVIEWERS = (Role.REVIEWER, Role.REVIEWER2)
# 第三人定案、撤销与成绩发布
ARBITER = (Role.CHIEF,)
REVIEW = REVIEWERS + ARBITER
READ = tuple(Role)
