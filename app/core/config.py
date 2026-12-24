"""应用配置，从环境变量 / .env 读取。"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "StudyAI"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/studyai"

    # JWT 配置。secret 不写死：必须通过环境变量 JWT_SECRET / .env 提供；
    # 为空时只有认证功能（签发/校验 token）会报错，其余功能不受影响。
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    # 本地上传目录（相对项目根或绝对路径）。文件二进制存这里，DB 只存元数据。
    upload_dir: str = "uploads"

    # 前端开发跨域白名单，逗号分隔的完整 origin（例如
    # "http://127.0.0.1:5173,http://localhost:5173"）。为空时不启用 CORS，
    # 因此生产环境默认不会因为前端开发需要而放开跨域。
    cors_allow_origins: str = ""

    # Embedding 配置。后端可选 remote（OpenAI 兼容 /embeddings 接口）或
    # local（sentence-transformers 本地模型）。模型名、维度和归一化策略
    # 由 embedding service 统一解析，写入和查询使用同一套配置。
    embedding_backend: str = "remote"
    embedding_api_key: str = ""
    embedding_model: str = "text-embedding-ada-002"
    embedding_api_base: str = "https://api.openai.com/v1"
    embedding_timeout_seconds: float = 30.0
    # 预期向量维度：remote 必须为 1536（旧列），local 必须为 1024
    # （BGE-M3 列）。配置不匹配时在调用模型/写库前明确失败。
    embedding_dim: int = Field(default=1536, ge=1)
    # 仅本地后端使用：auto 优先 CUDA，不可用时回退 CPU；显式 cuda 则要求可用。
    embedding_device: str = "auto"
    embedding_batch_size: int = Field(default=8, ge=1)
    # 本地模型的归一化策略。BGE-M3 做 cosine 检索时建议保持 True。
    embedding_normalize: bool = True
    # 仅从本地 Hugging Face 缓存加载，禁止联网下载。模型尚未缓存时置 False。
    embedding_local_files_only: bool = False

    # LLM 配置（OpenAI 兼容 chat/completions 接口）。与 embedding 相互独立。
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_api_base: str = "https://api.openai.com/v1"
    llm_timeout_seconds: float = 60.0

    # 资料来源权重（§5.3）：SourceType 的值 -> 权重，供知识点重要度的 SourceScore 使用。
    # 规格里写明"具体权重暂定为可配置参数"，所以放配置而不写死在枚举或 service 里。
    # 可用环境变量覆盖，值为 JSON 对象，例如：
    #   SOURCE_TYPE_WEIGHTS={"teacher_ppt": 1.0, "textbook": 0.5}
    source_type_weights: dict[str, float] = {
        "teacher_ppt": 1.0,  # 教师PPT（§5.3 高权重）
        "teacher_review": 1.0,  # 教师复习资料（§5.3 高权重）
        "textbook": 0.7,  # 教材（§5.3 中等权重）
        "supplement": 0.4,  # 普通补充资料（§5.3 较低权重）
        "other": 0.3,  # 未分类资料，权重最低
        # 历年试题：本阶段只作为"来源权重"占位，§5.4 的试题分析另行实现，不由这里决定。
        "past_exam": 1.0,
    }

    # 知识点掌握度（§8）的调参项。放配置是为了将来能按真实学习数据调整，而不是改业务代码。
    # λ 遗忘速度（每天）：R_adjusted = R × e^(-λt)，t 为距最近一次答题的天数。
    mastery_decay_lambda: float = 0.05
    # 最近正确率 R 取最近多少次有效答题（不足则用实际存在的全部）。
    mastery_recent_window: int = 10


settings = Settings()
