"""双盲复核的成绩计算。

定案类别是"真值"，模型在检测单上的 artifact 判别只在定案后才参与统计。
漏判定义：定案为某类异常，但模型把它判成了 clean。
本模块全部为纯函数，不依赖数据库，便于直接用标准库测试。
"""

from domain.states import ANOMALIES, Artifact


def build(cases):
    """根据定案样本汇总漏判成绩。

    入参 cases：每项为 dict，至少包含 final_category（定案类别）与 model_artifact（模型判别）。
    只统计未撤销且已定案的样本；clean 定案不计入异常漏判率。
    """
    categories = {}
    total_finalized = 0
    total_missed = 0
    total_model_clean = 0
    for case in cases:
        final = case['final_category']
        model = case['model_artifact']
        total_finalized += 1
        if model == Artifact.CLEAN:
            total_model_clean += 1
        if final not in ANOMALIES:
            continue
        bucket = categories.setdefault(final, {'finalized': 0, 'model_clean': 0, 'missed': 0, 'miss_rate': 0.0})
        bucket['finalized'] += 1
        if model == Artifact.CLEAN:
            bucket['model_clean'] += 1
            bucket['missed'] += 1
            total_missed += 1
    for bucket in categories.values():
        bucket['miss_rate'] = bucket['missed'] / bucket['finalized'] if bucket['finalized'] else 0.0
    # 保持固定类别顺序，快照稳定可比对
    ordered = {str(label): categories.get(str(label),
                 {'finalized': 0, 'model_clean': 0, 'missed': 0, 'miss_rate': 0.0})
               for label in ANOMALIES}
    clean_finalized = sum(1 for case in cases if case['final_category'] == Artifact.CLEAN)
    summary = {
        'finalized_total': total_finalized,
        'anomaly_total': total_finalized - clean_finalized,
        'missed_total': total_missed,
        'overall_miss_rate': total_missed / (total_finalized - clean_finalized)
        if total_finalized - clean_finalized else 0.0,
        'model_clean_total': total_model_clean,
    }
    return {'categories': ordered, 'summary': summary}


def ready(cases):
    """存在已定案样本时成绩才有意义。"""
    return bool(cases)
