"""答案判分（Stage 5.8.1）：纯函数、确定性，不调用任何 AI。

核心原则（§10，项目铁律「程序负责数据、规则和最终决策」）：

1. **「无法识别」≠「答错」。** 判断题答案无法归一化时抛 `AnswerValidationError`，
   由 API 转成 422，而不是判成 False —— 判 False 等于凭空给学生扣分。
2. **简答题永不自动判分，返回 None。** `Attempt.is_correct` 落成 NULL，
   Mastery 的 `is_correct IS NOT NULL` 会正确排除它，不参与正确率。
3. **多选题统一使用 `MULTIPLE_ANSWER_SEPARATOR`。**
   写入和判分必须用同一个分隔符，否则会出现「存的是 A,C、判分时按别的符号拆」的静默错判。

## 五种题型规则

| 题型 | 规则 | 返回 |
|---|---|---|
| single_choice | 双方 strip + upper 后比较 | True / False |
| multiple_choice | 双方按 separator 拆分 → strip → upper → 排序 → 比较列表（**不去重**） | True / False |
| true_false | 双方经同义词表归一化到布尔后比较；无法识别抛异常 | True / False |
| fill_blank | 双方 strip 后字符串比较（MVP 不做大小写/全角/同义词） | True / False |
| short_answer | 不判分 | None |

多选题**刻意不去重**：`["A","C"]` 和 `["A","C","C"]` 是不同答案，排序后也不相等。
去重会让重复选项悄悄坍缩成正确集合，把「多选了重复项」误判成「选对了」。
"""

from app.db.enums import QuestionType

# 多选题答案分隔符（写入与判分共用，保持单一定义）。
MULTIPLE_ANSWER_SEPARATOR = ","

# 判断题归一化表（strip + lower 之后再匹配；lower 对中文是恒等操作）。
TRUE_SYNONYMS: tuple[str, ...] = ("正确", "对", "是", "true", "t", "√", "yes", "y")
FALSE_SYNONYMS: tuple[str, ...] = ("错误", "错", "否", "false", "f", "×", "no", "n")

_TRUE_SET = frozenset(TRUE_SYNONYMS)
_FALSE_SET = frozenset(FALSE_SYNONYMS)


class AnswerValidationError(ValueError):
    """答案无法识别 / 题型不支持。

    这不是「判错」，而是「无法判」：两者在掌握度里含义完全不同
    （前者是 is_correct=False，后者根本不该产生 is_correct）。
    API 层据此返回 422，且不创建 Attempt。
    """


def grade_answer(
    question_type: QuestionType,
    correct_answer: str,
    user_answer: str,
) -> bool | None:
    """确定性判分。返回 True / False，简答题返回 None（未批改）。"""
    if question_type == QuestionType.SINGLE_CHOICE:
        return correct_answer.strip().upper() == user_answer.strip().upper()

    if question_type == QuestionType.MULTIPLE_CHOICE:
        return _split_and_sort(correct_answer) == _split_and_sort(user_answer)

    if question_type == QuestionType.TRUE_FALSE:
        # 两边都要可识别：题目答案本身非法时也抛异常，不静默猜测。
        return _normalize_bool(correct_answer) == _normalize_bool(user_answer)

    if question_type == QuestionType.FILL_BLANK:
        # MVP 只做 strip，不做大小写折叠 / 全角半角 / 同义词：保持简单可解释。
        return correct_answer.strip() == user_answer.strip()

    if question_type == QuestionType.SHORT_ANSWER:
        return None

    raise AnswerValidationError(f"不支持的题型：{question_type}")


def _split_and_sort(value: str) -> list[str]:
    """把多选答案字符串拆成规范化的 key 列表（排序，但不去重）。"""
    return sorted(
        part.strip().upper()
        for part in value.split(MULTIPLE_ANSWER_SEPARATOR)
        if part.strip()
    )


def _normalize_bool(value: str) -> bool:
    """把判断题答案归一化成布尔；无法识别时抛 AnswerValidationError。"""
    normalized = value.strip().lower()
    if normalized in _TRUE_SET:
        return True
    if normalized in _FALSE_SET:
        return False
    raise AnswerValidationError(f"无法识别的判断题答案：{value!r}")
