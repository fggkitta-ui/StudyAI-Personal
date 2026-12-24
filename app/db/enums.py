"""业务枚举。

统一以小写字符串存储（VARCHAR），不在数据库里建原生 ENUM 类型，也不加 CHECK 约束，
由 SQLAlchemy 在应用层用 Python 枚举做校验/转换。这样后续增删枚举值无需迁移。
"""

from enum import Enum

from sqlalchemy import Enum as SAEnum


def enum_type(enum_cls: type[Enum], length: int = 40):
    """把 Python 枚举映射为「存小写字符串」的 SQLAlchemy Enum 类型。

    native_enum=False 表示用 VARCHAR 而非 PostgreSQL 原生 ENUM 实现；
    不生成 CHECK 约束，应用层由 Python 枚举保证取值合法。
    """
    return SAEnum(
        enum_cls,
        native_enum=False,
        length=length,
        values_callable=lambda cls: [member.value for member in cls],
    )


class SourceType(str, Enum):
    """资料来源类型（§5.3 资料来源权重）。

    权重数值本身放配置里，不写死在枚举；此处只记录来源分类。
    """

    TEACHER_PPT = "teacher_ppt"
    TEACHER_REVIEW = "teacher_review"
    TEXTBOOK = "textbook"
    SUPPLEMENT = "supplement"
    PAST_EXAM = "past_exam"
    OTHER = "other"


class FileType(str, Enum):
    PDF = "pdf"
    PPTX = "pptx"
    DOCX = "docx"
    MARKDOWN = "markdown"
    TEXT = "text"
    OTHER = "other"


class DocumentStatus(str, Enum):
    UPLOADED = "uploaded"
    PARSING = "parsing"
    PARSED = "parsed"
    FAILED = "failed"


class QuestionType(str, Enum):
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    TRUE_FALSE = "true_false"
    FILL_BLANK = "fill_blank"
    SHORT_ANSWER = "short_answer"


class Difficulty(str, Enum):
    """题目难度，权重为 §8 的初始假设（0.6 / 0.8 / 1.0），后续可调。"""

    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"

    @property
    def weight(self) -> float:
        return {
            "easy": 0.6,
            "medium": 0.8,
            "hard": 1.0,
        }[self.value]


class QuestionSource(str, Enum):
    """题目来源（§6）：用户提供的真实题目 / AI 原创题目。"""

    USER = "user"
    AI = "ai"


class MasteryEventType(str, Enum):
    """掌握度历史事件类型：答题触发 / 复习触发 / 定期快照。"""

    ATTEMPT = "attempt"
    REVIEW = "review"
    SNAPSHOT = "snapshot"


class AIContentType(str, Enum):
    """AI 生成内容类型（§10）。"""

    SUMMARY = "summary"
    EXPLANATION = "explanation"
    QUESTION = "question"
    REVIEW_MATERIAL = "review_material"
    OTHER = "other"
