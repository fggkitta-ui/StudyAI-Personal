"""题目相关的请求/响应模型。

`QuestionCandidate` 同时是 **LLM 输出契约** 和 **persist 请求体契约** —— 一份定义、
两处强制，因此「LLM 返回的非法题目」和「客户端提交的非法题目」走的是同一套校验。

## options / answer 契约（本阶段固定）

| question_type | options | answer |
|---|---|---|
| `single_choice` | `[{"key": "A", "text": "..."}]`，2~8 个 | 单个 key，如 `"A"` |
| `multiple_choice` | 同上 | key 数组，如 `["A", "C"]`，至少 2 个 |
| `true_false` / `fill_blank` / `short_answer` | 必须为 `null` | 答案文本 |

选项 key 经过去空白 + 转大写后存储，因此 `"a"` 与 `"A"` 是同一个 key，
answer 与 options 的匹配也在同一套规范化之后进行。

这些约束由 Pydantic 强制：违反任何一条，该题就会被拒绝（LLM 输出）或整个请求 422（客户端）。
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from app.db.enums import Difficulty, QuestionSource, QuestionType

# 只有这两种题型有 options / key 形式的 answer。
CHOICE_TYPES = frozenset(
    {QuestionType.SINGLE_CHOICE, QuestionType.MULTIPLE_CHOICE}
)

MIN_OPTION_COUNT = 2
MAX_OPTION_COUNT = 8
KEY_MAX_LENGTH = 8
OPTION_TEXT_MAX_LENGTH = 500

STEM_MAX_LENGTH = 2000
ANSWER_TEXT_MAX_LENGTH = 1000
EXPLANATION_MAX_LENGTH = 2000

# 多选题至少要有几个正确答案：只有一个正确答案的多选题等价于单选题。
MIN_MULTIPLE_ANSWERS = 2

# 单次生成的题目数量：默认值与上限。上限同时是防滥用边界。
DEFAULT_GENERATE_COUNT = 3
MAX_GENERATE_COUNT = 10
# 单次 persist 的题目数量上限（允许用户累积几次生成结果后一起保存）。
MAX_PERSIST_QUESTIONS = 100


class QuestionOption(BaseModel):
    """选择题的一个选项。"""

    key: str
    text: str

    @field_validator("key")
    @classmethod
    def _normalize_key(cls, value: str) -> str:
        key = value.strip().upper()
        if not key:
            raise ValueError("选项 key 不能为空")
        if len(key) > KEY_MAX_LENGTH:
            raise ValueError(f"选项 key 不能超过 {KEY_MAX_LENGTH} 个字符")
        return key

    @field_validator("text")
    @classmethod
    def _check_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("选项内容不能为空")
        if len(text) > OPTION_TEXT_MAX_LENGTH:
            raise ValueError(f"选项内容不能超过 {OPTION_TEXT_MAX_LENGTH} 个字符")
        return text


class QuestionCandidate(BaseModel):
    """一道候选题（尚未落库）。

    LLM 必须按这个结构返回；persist 也必须按这个结构提交。
    """

    question_type: QuestionType
    stem: str
    # 选择题：选项数组；判断题/填空题/简答题：必须为 null。
    options: list[QuestionOption] | None = None
    # 单选题：单个 key；多选题：key 数组；其他题型：答案文本。
    answer: str | list[str]
    explanation: str | None = None
    # 难度必须由 LLM 显式给出：不设默认值，缺失即判为非法输出。
    # 否则所有题都会退化成 ORM 默认的 medium，让掌握度的难度加权分量形同虚设。
    difficulty: Difficulty

    @field_validator("stem")
    @classmethod
    def _check_stem(cls, value: str) -> str:
        stem = value.strip()
        if not stem:
            raise ValueError("题干不能为空")
        if len(stem) > STEM_MAX_LENGTH:
            raise ValueError(f"题干不能超过 {STEM_MAX_LENGTH} 个字符")
        return stem

    @field_validator("explanation")
    @classmethod
    def _check_explanation(cls, value: str | None) -> str | None:
        if value is None:
            return None
        explanation = value.strip()
        if not explanation:
            return None
        if len(explanation) > EXPLANATION_MAX_LENGTH:
            raise ValueError(f"解析不能超过 {EXPLANATION_MAX_LENGTH} 个字符")
        return explanation

    @field_validator("answer")
    @classmethod
    def _strip_answer(cls, value: str | list[str]) -> str | list[str]:
        """这里只去空白。

        转大写仅对**选择题的 key** 有意义，放在契约校验里按题型处理：
        非选择题的 answer 是答案文本，整体转大写会改变它的含义
        （"list is mutable" 变成 "LIST IS MUTABLE" 已经不是同一句话）。
        """
        if isinstance(value, list):
            # 空串直接丢掉，剩下的交给契约校验判断数量是否达标。
            return [item.strip() for item in value if item.strip()]
        return value.strip()

    @model_validator(mode="after")
    def _check_contract(self) -> "QuestionCandidate":
        if self.question_type in CHOICE_TYPES:
            self._check_choice_contract()
        else:
            self._check_non_choice_contract()
        return self

    def _check_choice_contract(self) -> None:
        options = self.options
        if not options:
            raise ValueError("选择题必须提供 options")
        if not MIN_OPTION_COUNT <= len(options) <= MAX_OPTION_COUNT:
            raise ValueError(
                f"选择题的选项数必须在 {MIN_OPTION_COUNT}~{MAX_OPTION_COUNT} 之间"
            )

        keys = [option.key for option in options]
        if len(set(keys)) != len(keys):
            raise ValueError("选项 key 必须互不相同")
        key_set = set(keys)

        if self.question_type is QuestionType.SINGLE_CHOICE:
            if not isinstance(self.answer, str):
                raise ValueError("单选题的 answer 必须是单个选项 key（字符串）")
            # 选项 key 已规范成大写，answer 用同一套规范化再比对：
            # 否则 LLM 写 key="A"、answer="a" 会被误判成不匹配。
            self.answer = self.answer.upper()
            if self.answer not in key_set:
                raise ValueError("单选题的 answer 必须是 options 中存在的 key")
            return

        if not isinstance(self.answer, list):
            raise ValueError("多选题的 answer 必须是 key 数组")
        # 去重并转大写后再数个数：["A", "a"] 是一个正确答案，不是两个。
        self.answer = list(dict.fromkeys(key.upper() for key in self.answer))
        if len(self.answer) < MIN_MULTIPLE_ANSWERS:
            raise ValueError(f"多选题至少要有 {MIN_MULTIPLE_ANSWERS} 个正确答案")
        if not set(self.answer) <= key_set:
            raise ValueError("多选题的 answer 必须都是 options 中存在的 key")

    def _check_non_choice_contract(self) -> None:
        if self.options is not None:
            raise ValueError("判断题/填空题/简答题的 options 必须为 null")
        if not isinstance(self.answer, str) or not self.answer:
            raise ValueError("判断题/填空题/简答题的 answer 必须是非空文本")
        if len(self.answer) > ANSWER_TEXT_MAX_LENGTH:
            raise ValueError(f"答案不能超过 {ANSWER_TEXT_MAX_LENGTH} 个字符")


class GenerateRequest(BaseModel):
    # 必须是本课程下的知识点：route 会校验，不信任请求体里的这个 id。
    knowledge_point_id: UUID
    count: int = Field(default=DEFAULT_GENERATE_COUNT, ge=1, le=MAX_GENERATE_COUNT)


class GenerateResponse(BaseModel):
    course_id: UUID
    knowledge_point_id: UUID
    # 本次生成实际使用的模型与 prompt 版本；persist 时会写入 ai_contents。
    model: str
    prompt_version: str
    questions: list[QuestionCandidate]
    # 被程序校验拒绝的候选题及原因（LLM 输出不合法时不为空）。
    rejected: list[str]


class PersistRequest(BaseModel):
    """把 generate 返回的候选题落库（不重新调用 LLM）。"""

    knowledge_point_id: UUID
    questions: list[QuestionCandidate] = Field(
        min_length=1, max_length=MAX_PERSIST_QUESTIONS
    )


class PersistResponse(BaseModel):
    course_id: UUID
    knowledge_point_id: UUID
    questions_created: int
    relations_created: int
    ai_contents_created: int


# ================================================================ 读取（Stage 5.9）


class QuestionListItem(BaseModel):
    """一道题的读取视图（列表项）。

    这是**读取专用的独立模型**，刻意不复用 `QuestionCandidate`。后者是
    「LLM 输出 / 落库」契约，直接拿来读会立刻出问题：`answer` 必填、
    `difficulty` 必填、并且会校验「answer 必须落在 options 的 key 里」——
    读取时既无 answer 可校验，这些约束也纯属开销。更麻烦的是它把两条独立的
    变更理由绑在一起：调生成契约会连带改动读取 API 的返回结构。

    **这里没有 answer / explanation，而且不是靠 exclude 隐藏的**：
    字段在结构上就不存在，所以不存在「某天有人填上值」的路径。
    """

    id: UUID
    question_type: QuestionType
    stem: str
    # 选择题是选项数组；判断题/填空题/简答题是 null（不是 []）。
    options: list[QuestionOption] | None
    difficulty: Difficulty
    source: QuestionSource
    # 关联知识点 id；一题可关联多个，没有关联时为 []。
    knowledge_point_ids: list[UUID]


class QuestionListResponse(BaseModel):
    course_id: UUID
    page: int
    page_size: int
    total: int
    total_pages: int
    questions: list[QuestionListItem]


class QuestionDetailResponse(QuestionListItem):
    """单道题的详情。

    目前只比列表项多出 course_id 与 created_at。答案与解析的披露落在**独立的
    接口**上（准入条件是「是否已答过」，需要查 Attempt），见
    `QuestionAnswerResponse`，而不是往这个模型里加字段。
    """

    course_id: UUID
    created_at: datetime


# ================================================================ 答案披露（Stage 5.10）


class QuestionAnswerResponse(BaseModel):
    """答案与解析的披露视图。

    **这是全项目唯一带 `answer` / `explanation` 的响应模型。** 它刻意与
    `QuestionListItem` 分开，而不是给后者加字段：

    两者的准入条件完全不同 —— 列表 / 详情只需「题目在我课程里」这个静态归属，
    本模型还额外要求「我答过这道题」这个动态条件。共用模型就只能靠参数开关
    在两条准入线之间切换，等于把泄露开关交给客户端。

    字段说明：
    - `answer`：`Question.answer` 的原始值，不做转换（多选题即 `"A,C"`）。
    - `explanation`：保留原值；没有解析时为 JSON null，不是空字符串。
    - `user_answer`：当前用户**最近一次**提交的答案（模型上可空，故类型可空）。
    - `is_correct`：最近一次作答的判分结果；简答题未批改时为 null。
    - `answered_at`：最近一次作答的时间。
    """

    question_id: UUID
    question_type: QuestionType
    answer: str
    explanation: str | None
    user_answer: str | None
    is_correct: bool | None
    answered_at: datetime
