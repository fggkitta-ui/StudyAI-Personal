"""答案判分（Stage 5.8.1）单元测试。

判分器是纯函数：不碰数据库、不碰 HTTP、不调 LLM，所以整个文件没有任何 fixture，
也不依赖本地 PostgreSQL ——「判分规则本身」必须能在零外部依赖下被验证。
这是本阶段最重要的一条防线：只要判分逻辑需要起数据库才能测，它早晚会因为
「跑起来太麻烦」而失去测试覆盖。

三条贯穿全文件的边界：

1. **「无法识别」不等于「答错」。** 判断题答案认不出来时抛
   `AnswerValidationError`，绝不返回 False。返回 False 等于凭空给学生扣分，
   还会把这份伪造的「答错」写进掌握度的正确率里。
2. **简答题永不自动判分。** 恒为 None（`Attempt.is_correct` 落成 NULL），
   同样不能被当成 False。
3. **不做语义判断。** 填空题只 strip，不做大小写折叠 / 全角半角 / 同义词；
   这些都需要回答「什么算等价」，属于语义问题，一旦引入就说不清判分依据。
"""

import pytest

from app.db.enums import QuestionType
from app.services.answer_grading import (
    FALSE_SYNONYMS,
    MULTIPLE_ANSWER_SEPARATOR,
    TRUE_SYNONYMS,
    AnswerValidationError,
    grade_answer,
)


class TestSingleChoice:
    """单选：双方 strip + upper 后比较。"""

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("A", "A"),
            ("A", "a"),  # 大小写不敏感
            ("A", " A "),  # 首尾空白不影响
            ("A", "\ta\n"),
            ("a", "A"),  # 题目答案写小写也一样
        ],
    )
    def test_equivalent_answers_are_correct(self, correct, user):
        assert grade_answer(QuestionType.SINGLE_CHOICE, correct, user) is True

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("A", "B"),
            ("A", "b"),
            ("A", "AA"),  # 不是「前缀匹配」，是完整相等
            ("A", "A,B"),  # 单选里塞多选答案 → 不相等
            ("A", ""),  # 空答案（schema 已挡，此处兜底不抛异常）
        ],
    )
    def test_different_answers_are_wrong(self, correct, user):
        assert grade_answer(QuestionType.SINGLE_CHOICE, correct, user) is False


class TestMultipleChoice:
    """多选：按共享分隔符拆分 → strip → upper → 排序 → 比较列表。"""

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("A,C", "A,C"),
            ("A,C", "C,A"),  # 顺序无关：一组正确选项本身无序
            ("A,C", "c,a"),  # 大小写不敏感
            ("A,C", " A , C "),  # 每项 strip
            ("A,C", "C ,A"),
            ("A,C", "A,C,"),  # 尾部多余分隔符产生的空段落被忽略，不影响判分
            ("A,B,C", "C,B,A"),
        ],
    )
    def test_equivalent_answers_are_correct(self, correct, user):
        assert grade_answer(QuestionType.MULTIPLE_CHOICE, correct, user) is True

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("A,C", "A,B"),
            ("A,C", "A"),  # 漏选
            ("A,C", "A,B,C"),  # 多选
            ("A,C", "A,C,C"),  # 重复选项 —— 见下面专门的测试
            ("A,C", "C,A,C"),
            ("A,C", ""),  # 空白
            ("A,C", "   "),
            ("A,C", ",,"),
            ("A,C", "B,D"),
        ],
    )
    def test_different_answers_are_wrong(self, correct, user):
        assert grade_answer(QuestionType.MULTIPLE_CHOICE, correct, user) is False

    def test_duplicate_option_is_not_collapsed(self):
        """`A,C` 与 `A,C,C` 必须判为不同答案：不去重。

        规格要求二者不得相等。满足它的最简单方式就是**根本不去重**：
        一旦去重，`["A","C","C"]` 会坍缩成 `["A","C"]`，反而把
        「多选了重复项」悄悄判成正确 —— 去重看起来更"稳健"，实则制造误判。
        """
        assert grade_answer(QuestionType.MULTIPLE_CHOICE, "A,C", "A,C,C") is False
        assert grade_answer(QuestionType.MULTIPLE_CHOICE, "A,C,C", "A,C") is False

    def test_uses_the_same_separator_as_persistence(self):
        """判分与落库必须共用同一个分隔符常量。

        两边各写各的（例如落库用 ","、判分按 "、" 拆），`"A,C"` 会被当成
        一个整体，结果是**所有多选题静默判错** —— 不报错，分数却永远上不去。
        这里用常量本身拼出答案，确保判分器真的消费了这个常量。
        """
        separator = MULTIPLE_ANSWER_SEPARATOR
        assert (
            grade_answer(
                QuestionType.MULTIPLE_CHOICE,
                f"A{separator}C",
                f"C{separator}A",
            )
            is True
        )


class TestTrueFalse:
    """判断题：先归一化到布尔，再比较；认不出来就抛异常，不猜。"""

    @pytest.mark.parametrize("user", TRUE_SYNONYMS)
    def test_true_synonyms_are_recognized(self, user):
        assert grade_answer(QuestionType.TRUE_FALSE, "正确", user) is True

    @pytest.mark.parametrize("user", TRUE_SYNONYMS)
    def test_true_synonyms_are_wrong_against_a_false_answer(self, user):
        assert grade_answer(QuestionType.TRUE_FALSE, "错误", user) is False

    @pytest.mark.parametrize("user", FALSE_SYNONYMS)
    def test_false_synonyms_are_recognized(self, user):
        """题目答案是「错」时，用户答「错」的各种写法都判对。"""
        assert grade_answer(QuestionType.TRUE_FALSE, "错误", user) is True

    @pytest.mark.parametrize("user", FALSE_SYNONYMS)
    def test_false_synonyms_are_wrong_against_a_true_answer(self, user):
        """题目答案是「对」时，用户答「错」的各种写法都判错。"""
        assert grade_answer(QuestionType.TRUE_FALSE, "正确", user) is False

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("True", "tRuE"),  # ASCII 同义词需要大小写折叠
            ("TRUE", " y "),  # 首尾空白 + 小写字母
            ("正确", " 对 "),
            ("是", "\t是\n"),  # 中文不受 lower 影响，但 strip 必须生效
            ("False", "NO"),
            ("错误", " × "),
            ("no", "No"),  # 两边都转小写后再匹配，大小写组合不影响结果
        ],
    )
    def test_case_and_whitespace_are_normalized(self, correct, user):
        """两边归一化到同一个布尔后判对 —— 同义词与大小写都不该改变结论。"""
        assert grade_answer(QuestionType.TRUE_FALSE, correct, user) is True

    def test_normalization_does_not_erase_the_difference(self):
        """归一化只统一写法，不能把「对」和「错」抹平成一个值。"""
        assert grade_answer(QuestionType.TRUE_FALSE, "true", "false") is False
        assert grade_answer(QuestionType.TRUE_FALSE, "是", "否") is False
        assert grade_answer(QuestionType.TRUE_FALSE, "√", "×") is False

    @pytest.mark.parametrize(
        "user",
        ["maybe", "不知道", "abc", "", "  ", "1", "0", "真", "假", "T/F"],
    )
    def test_unrecognized_answer_raises(self, user):
        """认不出来 ≠ 答错：抛异常交给 API 返回 422，而不是静默判 False。

        判 False 会把「程序看不懂」记成「学生答错」，直接污染掌握度 ——
        这是本阶段明确要避免的一类伪证。
        """
        with pytest.raises(AnswerValidationError):
            grade_answer(QuestionType.TRUE_FALSE, "正确", user)

    @pytest.mark.parametrize("correct", ["也许", "不知道", "", "1"])
    def test_illegal_question_answer_raises(self, correct):
        """题目自身的答案非法时同样要报错，不能静默猜测。

        这类错误来自题库数据（生成或人工录入出错），静默猜一个结果会把
        数据问题伪装成学生的答题表现。
        """
        with pytest.raises(AnswerValidationError):
            grade_answer(QuestionType.TRUE_FALSE, correct, "正确")


class TestFillBlank:
    """填空题：MVP 只做 strip 后字符串比较。"""

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("数据库管理系统", "数据库管理系统"),
            ("数据库管理系统", "  数据库管理系统  "),  # 首尾空白
            ("数据库管理系统", "\t数据库管理系统\n"),
            ("DBMS", "DBMS"),
        ],
    )
    def test_trimmed_equality_is_correct(self, correct, user):
        assert grade_answer(QuestionType.FILL_BLANK, correct, user) is True

    @pytest.mark.parametrize(
        ("correct", "user"),
        [
            ("数据库管理系统", "另一个答案"),
            ("数据库管理系统", "数据库管理"),  # 缺字不放过
            ("数据库管理系统", "数据库 管理系统"),  # 中间的空格会被保留 → 不相等
            ("答案", ""),
            ("答案", "   "),
        ],
    )
    def test_different_text_is_wrong(self, correct, user):
        assert grade_answer(QuestionType.FILL_BLANK, correct, user) is False

    def test_case_is_not_folded_in_mvp(self):
        """MVP 刻意不做大小写折叠：`abc` 与 `ABC` 判错。

        这是保留的已知边界，不是为了"以后补上"的 TODO：模糊匹配需要判断
        「什么算等价」，属于语义问题，项目铁律是这类判断不放进程序规则里。
        """
        assert grade_answer(QuestionType.FILL_BLANK, "abc", "ABC") is False


class TestShortAnswer:
    """简答题：MVP 不自动批改，恒为 None。"""

    @pytest.mark.parametrize(
        "user",
        [
            "",
            "   ",
            "随便写点什么",
            "列表可变，元组不可变。",  # 与参考答案逐字相同也不判对
            "完全不相干的回答",
        ],
    )
    def test_never_graded(self, user):
        """无论用户答什么都是 None —— 包括与参考答案一字不差的情况。

        简答题没有参考答案意义上的客观判定，逐字相同也不代表「会」，
        自动判对同样是伪造证据。
        """
        assert grade_answer(QuestionType.SHORT_ANSWER, "列表可变，元组不可变。", user) is None

    def test_none_is_not_false(self):
        """None 与 False 必须可区分：前者不参与正确率，后者是"答错了"。"""
        result = grade_answer(QuestionType.SHORT_ANSWER, "答案", "答案")
        assert result is None
        assert result is not False


class TestUnsupportedType:
    """未知题型要显式报错，而不是落到某个分支里当成"不匹配"。"""

    @pytest.mark.parametrize("question_type", ["essay", "matching", "unknown", ""])
    def test_unsupported_type_raises(self, question_type):
        with pytest.raises(AnswerValidationError):
            grade_answer(question_type, "A", "A")


class TestReturnContract:
    """返回值契约：客观题必须是真正的 bool，而不是 truthy/falsy 的其它值。"""

    @pytest.mark.parametrize(
        ("question_type", "correct", "user"),
        [
            (QuestionType.SINGLE_CHOICE, "A", "A"),
            (QuestionType.SINGLE_CHOICE, "A", "B"),
            (QuestionType.MULTIPLE_CHOICE, "A,C", "C,A"),
            (QuestionType.MULTIPLE_CHOICE, "A,C", "A,B"),
            (QuestionType.TRUE_FALSE, "正确", "对"),
            (QuestionType.TRUE_FALSE, "正确", "错"),
            (QuestionType.FILL_BLANK, "答案", " 答案 "),
            (QuestionType.FILL_BLANK, "答案", "别的"),
        ],
    )
    def test_returns_real_bool(self, question_type, correct, user):
        """必须是 bool 字面量本身。

        返回 `"false"` 这类非空字符串会一路 truthy 到数据库，
        把错答存成答对 —— 类型上收紧比事后排查便宜得多。
        """
        result = grade_answer(question_type, correct, user)
        assert isinstance(result, bool)

    def test_pure_function_is_repeatable(self):
        """纯函数：同一输入重复调用结果完全一致（没有隐藏状态）。"""
        args = (QuestionType.MULTIPLE_CHOICE, "A,C", "C,A")
        assert grade_answer(*args) is grade_answer(*args)
