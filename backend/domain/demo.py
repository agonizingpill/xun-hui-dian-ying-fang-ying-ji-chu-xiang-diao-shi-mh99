from datetime import datetime, timezone

from domain.booth_tables import booths, measurements, receipts
from domain.lens_tables import lenses
from domain.review_tables import adjudications, scoreboards, verdicts
from domain.states import AdjudicationState, ScoreboardState

REVIEWER_A = 'reviewer@demo.test'
REVIEWER_B = 'reviewer2@demo.test'
CHIEF = 'chief@demo.test'


def stamp(hour, minute=0):
    return datetime(2026, 11, 24, hour, minute, tzinfo=timezone.utc)


def measurement(code, booth, artifact, probability, card='GRID-41', revision=1, epoch=0,
                source=None, edge=.12, color=.12, flicker=.10, frame=.09):
    return {'code': code, 'booth_code': booth, 'source_measurement': source, 'card': card,
            'receipt_revision': revision, 'optical_epoch': epoch,
            'edge_loss': edge, 'color_error': color, 'flicker_index': flicker, 'frame_var': frame,
            'artifact': artifact, 'probability': probability,
            'votes': {'clean': round(1 - probability, 3), artifact: probability},
            'model_version': 'ext-20261124-demo',
            'compute_token': (code.lower().replace('-', '') + '0' * 32)[:32],
            'measured_by': 'operator@demo.test'}


def verdict(code, adjudication, reviewer, category, hour, minute):
    return {'code': code, 'adjudication_code': adjudication, 'reviewer': reviewer,
            'category': category, 'submitted_at': stamp(hour, minute)}


FIXTURES = (
    (booths, [
        {'code':'LM-SOUTH','venue':'藤川南场 · 礼堂','projector':'RIG-C12','mount':'PL',
         'title_card':'GRID-41','show_slot':'11-24 19:30 / 第一场'},
        {'code':'LM-RIVER','venue':'河台操场 · 周末影棚','projector':'RIG-C08','mount':'EF',
         'title_card':'GRID-62','show_slot':'11-24 20:00 / 主放','state':'powered','receipt_revision':1},
        {'code':'LM-YARD','venue':'岭背工友院 · 露天','projector':'RIG-C17','mount':'PL',
         'title_card':'GRID-79','show_slot':'11-24 19:00 / 提前场','state':'powered','receipt_revision':1},
    ]),
    (receipts, [
        {'code':'LM-RIVER-1','booth_code':'LM-RIVER','revision':1,'circuit':'BOX-06','voltage':218,
         'earth':True,'breakers':0,'valid':True,'signed_by':'operator@demo.test'},
        {'code':'LM-YARD-1','booth_code':'LM-YARD','revision':1,'circuit':'BOX-18','voltage':221,
         'earth':True,'breakers':0,'valid':True,'signed_by':'operator@demo.test'},
    ]),
    (lenses, [
        {'code':'LEN-PL-35','mount':'PL','focal_mm':35,'case_tag':'CASE-P35'},
        {'code':'LEN-PL-50','mount':'PL','focal_mm':50,'case_tag':'CASE-P50'},
        {'code':'LEN-EF-40','mount':'EF','focal_mm':40,'case_tag':'CASE-E40'},
    ]),
    # 收场复核样本：模型判别与人工定案刻意制造差异，用于展示漏判成绩
    (measurements, [
        measurement('RD-2401-M1', 'LM-YARD', 'clean', .62, card='GRID-79',
                    edge=.71, color=.14, flicker=.11, frame=.16),
        measurement('RD-2401-M2', 'LM-YARD', 'soft_focus', .83, card='GRID-79',
                    edge=.74, color=.13, flicker=.12, frame=.18),
        measurement('RD-2401-M3', 'LM-RIVER', 'clean', .71, card='GRID-62',
                    edge=.11, color=.72, flicker=.16, frame=.19),
        measurement('RD-2401-M4', 'LM-RIVER', 'color_shift', .86, card='GRID-62',
                    edge=.12, color=.78, flicker=.17, frame=.2),
        measurement('RD-2401-M5', 'LM-RIVER', 'flicker', .79, card='GRID-62',
                    edge=.17, color=.14, flicker=.8, frame=.68),
        measurement('RD-2401-M6', 'LM-YARD', 'soft_focus', .58, card='GRID-79',
                    edge=.7, color=.15, flicker=.1, frame=.17),
    ]),
    (adjudications, [
        # 一致自动定案；模型漏判软焦
        {'code':'ADJ-M1-A01','measurement_code':'RD-2401-M1','round':1,
         'state':AdjudicationState.FINALIZED,'final_category':'soft_focus',
         'finalized_by':'review-consensus','finalized_at':stamp(22,5),'opened_by':CHIEF},
        # 一致自动定案；模型与定案同为软焦
        {'code':'ADJ-M2-A01','measurement_code':'RD-2401-M2','round':1,
         'state':AdjudicationState.FINALIZED,'final_category':'soft_focus',
         'finalized_by':'review-consensus','finalized_at':stamp(22,7),'opened_by':CHIEF},
        # 第三人定案色偏；模型漏判
        {'code':'ADJ-M3-A01','measurement_code':'RD-2401-M3','round':1,
         'state':AdjudicationState.FINALIZED,'final_category':'color_shift',
         'finalized_by':CHIEF,'finalized_at':stamp(22,12),'opened_by':CHIEF},
        # 一致定案色偏
        {'code':'ADJ-M4-A01','measurement_code':'RD-2401-M4','round':1,
         'state':AdjudicationState.FINALIZED,'final_category':'color_shift',
         'finalized_by':'review-consensus','finalized_at':stamp(22,10),'opened_by':CHIEF},
        # 撤销后重新定案：第一轮被撤销并撤下旧成绩，第二轮已定案闪变
        {'code':'ADJ-M5-A01','measurement_code':'RD-2401-M5','round':1,
         'state':AdjudicationState.REVOKED,'revoked_by':CHIEF,'revoked_at':stamp(22,20),
         'revoke_reason':'复核依据校准卡批次错误，重新定案','opened_by':CHIEF},
        {'code':'ADJ-M5-A01-R2','measurement_code':'RD-2401-M5','round':2,
         'state':AdjudicationState.FINALIZED,'final_category':'flicker',
         'finalized_by':CHIEF,'finalized_at':stamp(22,26),'opened_by':CHIEF},
        # 双盲进行中：只收到一份意见，复核员看不到模型判别和彼此答案
        {'code':'ADJ-M6-A01','measurement_code':'RD-2401-M6','round':1,
         'state':AdjudicationState.OPEN,'opened_by':CHIEF},
    ]),
    (verdicts, [
        verdict('ADJ-M1-A01-V1','ADJ-M1-A01',REVIEWER_A,'soft_focus',22,1),
        verdict('ADJ-M1-A01-V2','ADJ-M1-A01',REVIEWER_B,'soft_focus',22,3),
        verdict('ADJ-M2-A01-V1','ADJ-M2-A01',REVIEWER_A,'soft_focus',22,2),
        verdict('ADJ-M2-A01-V2','ADJ-M2-A01',REVIEWER_B,'soft_focus',22,4),
        # M3 意见不合 → 第三人
        verdict('ADJ-M3-A01-V1','ADJ-M3-A01',REVIEWER_A,'clean',22,6),
        verdict('ADJ-M3-A01-V2','ADJ-M3-A01',REVIEWER_B,'color_shift',22,8),
        verdict('ADJ-M4-A01-V1','ADJ-M4-A01',REVIEWER_A,'color_shift',22,5),
        verdict('ADJ-M4-A01-V2','ADJ-M4-A01',REVIEWER_B,'color_shift',22,9),
        # 被撤销的第一轮：两名复核当时都误判成干净
        verdict('ADJ-M5-A01-V1','ADJ-M5-A01',REVIEWER_A,'clean',22,11),
        verdict('ADJ-M5-A01-V2','ADJ-M5-A01',REVIEWER_B,'clean',22,13),
        # 重新定案的第二轮
        verdict('ADJ-M5-A01-R2-V1','ADJ-M5-A01-R2',REVIEWER_A,'flicker',22,22),
        verdict('ADJ-M5-A01-R2-V2','ADJ-M5-A01-R2',REVIEWER_B,'flicker',22,24),
        # 进行中的双盲：仅 A 提交
        verdict('ADJ-M6-A01-V1','ADJ-M6-A01',REVIEWER_A,'soft_focus',22,18),
    ]),
    # 已撤下的历史快照（撤销 M5 第一轮时撤下），内容与当时定案永久保留
    (scoreboards, [
        {'code':'SCORE-V1','version':1,'state':ScoreboardState.WITHDRAWN,
         'categories':{
             'soft_focus':{'finalized':2,'model_clean':1,'missed':1,'miss_rate':.5},
             'color_shift':{'finalized':1,'model_clean':1,'missed':1,'miss_rate':1.0},
             'flicker':{'finalized':0,'model_clean':0,'missed':0,'miss_rate':0.0}},
         'summary':{'finalized_total':4,'anomaly_total':4,'missed_total':2,
                    'overall_miss_rate':.5,'model_clean_total':2},
         'basis':[
             {'adjudication_code':'ADJ-M1-A01','measurement_code':'RD-2401-M1',
              'final_category':'soft_focus','model_artifact':'clean','model_probability':.62},
             {'adjudication_code':'ADJ-M2-A01','measurement_code':'RD-2401-M2',
              'final_category':'soft_focus','model_artifact':'soft_focus','model_probability':.83},
             {'adjudication_code':'ADJ-M3-A01','measurement_code':'RD-2401-M3',
              'final_category':'color_shift','model_artifact':'clean','model_probability':.71},
             {'adjudication_code':'ADJ-M4-A01','measurement_code':'RD-2401-M4',
              'final_category':'color_shift','model_artifact':'color_shift','model_probability':.86}],
         'published_by':CHIEF,'published_at':stamp(22,15),
         'withdrawn_by':CHIEF,'withdrawn_at':stamp(22,20)},
    ]),
)
