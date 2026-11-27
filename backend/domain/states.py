from enum import StrEnum


class BoothState(StrEnum):
    SURVEY = 'survey'
    POWERED = 'powered'
    RETEST = 'retest'
    CLEARED = 'cleared'


class LensState(StrEnum):
    STORED = 'stored'
    ON_LOAN = 'on_loan'


class LoanState(StrEnum):
    ACTIVE = 'active'
    RETURNED = 'returned'


class Artifact(StrEnum):
    CLEAN = 'clean'
    SOFT = 'soft_focus'
    SHIFT = 'color_shift'
    FLICKER = 'flicker'


class AdjudicationState(StrEnum):
    OPEN = 'open'
    DISPUTED = 'disputed'
    FINALIZED = 'finalized'
    REVOKED = 'revoked'


class ScoreboardState(StrEnum):
    ACTIVE = 'active'
    WITHDRAWN = 'withdrawn'


# 三类可被漏判成干净的异常类别（clean 本身不参与漏判率）
ANOMALIES = (Artifact.SOFT, Artifact.SHIFT, Artifact.FLICKER)
