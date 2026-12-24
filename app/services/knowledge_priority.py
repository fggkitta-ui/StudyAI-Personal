"""知识点复习优先级（Stage 5.6）：完全由程序规则计算，可解释、可重复。

回答的问题是「哪些知识点应该优先复习」，由三个已经存在的维度合成：

    重要度（Importance，§5.4）  这门课里它有多重要
    掌握度（Mastery，§5.5）      我目前掌握得怎么样
    紧迫度（Urgency，本阶段）    离考试还有多久

公式（结果 0~100）：

    Need     = 1 - Mastery / 100
    Base     = Importance × Need
    Urgency  = 1 / (1 + d / 14)          d = max(0, exam_date - today).days
    Factor   = 0.5 + 0.5 × Urgency
    Priority = Importance × Need × Factor

三条设计约定：

1. **没有 exam_date 时不做任何紧迫度惩罚**，Priority 直接等于 Base。
   没有考试日期是「不知道什么时候考」，不是「永远不考」。
2. **考试已过期（含当天）按 d = 0 处理**，Urgency = 1，Factor = 1，退化成 Base。
   过期不产生负数天数，也不产生大于 1 的因子。
3. **紧迫度只把权重压到一半，不归零**（Factor ∈ [0.5, 1]）。
   离考试还远的知识点依然值得复习，只是不如临近考试的紧急。

本模块是纯函数：不碰数据库、不碰 HTTP / JWT / 权限、不调用任何 AI 或外部 API。
输入相同则输出必然相同，`today` 可注入以便测试。
"""

from datetime import date

SCORE_MAX = 100.0
SCORE_PRECISION = 2  # 分数保留 2 位小数：结果可读，且重复计算不会因浮点误差漂移

# 紧迫度的衰减尺度：距考试 14 天时 Urgency 恰好是 0.5。
# 14 天对应 §8 两周的复习周期假设，作为 MVP 初始参数。
URGENCY_SCALE_DAYS = 14.0
# 紧迫度在最终权重中的下限：考试再远也只把 Base 压到 50%。
URGENCY_FLOOR = 0.5


def _clamp(score: float) -> float:
    """把分数限制在 0~100。"""
    return max(0.0, min(SCORE_MAX, score))


def need_from_mastery(mastery: float) -> float:
    """未掌握程度：Mastery = 0 -> 1，Mastery = 100 -> 0。"""
    return 1.0 - _clamp(mastery) / SCORE_MAX


def days_until(exam_date: date, today: date) -> int:
    """距考试还有几天；已过期（含当天）返回 0，不返回负数。"""
    return max(0, (exam_date - today).days)


def urgency_factor(exam_date: date | None, today: date) -> float:
    """考试紧迫度系数，落在 [URGENCY_FLOOR, 1]。

    没有考试日期时返回 1：缺少考试日期不能变成对知识点的惩罚。
    """
    if exam_date is None:
        return 1.0
    urgency = 1.0 / (1.0 + days_until(exam_date, today) / URGENCY_SCALE_DAYS)
    return URGENCY_FLOOR + (1.0 - URGENCY_FLOOR) * urgency


def compute_priority(
    importance: float | None,
    mastery: float,
    exam_date: date | None,
    today: date,
) -> float | None:
    """单个知识点的复习优先级。

    importance 为 None 表示「重要度尚未计算」，此时返回 None 而不是 0：
    0 表示确实不重要，None 表示还不知道，两者混同会让未计算的课程看起来「全都无所谓」。
    """
    if importance is None:
        return None

    priority = (
        _clamp(importance)
        * need_from_mastery(mastery)
        * urgency_factor(exam_date, today)
    )
    # 三个因子分别不超过 100 / 1 / 1，乘积天然落在 0~100，再 clamp 一次作为兜底。
    return round(_clamp(priority), SCORE_PRECISION)
