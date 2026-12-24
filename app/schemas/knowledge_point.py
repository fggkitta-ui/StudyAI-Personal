"""知识点相关的请求/响应模型。"""

from uuid import UUID

from pydantic import BaseModel, Field


class KnowledgePointCandidate(BaseModel):
    """LLM 提取出的一个知识点候选（尚未落库）。"""

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    chapter: str | None = None


class ChunkExtractionResult(BaseModel):
    chunk_id: UUID
    candidates: list[KnowledgePointCandidate]


class ExtractRequest(BaseModel):
    # None 或不传 = 处理课程下所有已切分的 chunk；否则只处理这些 chunk。
    chunk_ids: list[UUID] | None = None


class ExtractResponse(BaseModel):
    course_id: UUID
    total_chunks: int
    results: list[ChunkExtractionResult]


class PersistRequest(BaseModel):
    """把 5.1 的提取结果落库（不重新调用 LLM）。"""

    results: list[ChunkExtractionResult]


class PersistResponse(BaseModel):
    course_id: UUID
    knowledge_points_created: int
    knowledge_points_reused: int
    relations_created: int
    relations_reused: int


class KnowledgePointListItem(BaseModel):
    """课程知识点列表中的一项。"""

    id: UUID
    name: str
    description: str | None
    chapter: str | None
    source_count: int
    # 重要度：未经重算时为 null（5.4-A 起由 recalculate 接口写入）。
    importance_score: float | None


class KnowledgePointListResponse(BaseModel):
    course_id: UUID
    total: int
    knowledge_points: list[KnowledgePointListItem]


class KnowledgePointSource(BaseModel):
    """知识点的来源 chunk（所属文档 + 截断后的内容）。"""

    chunk_id: UUID
    document_id: UUID
    document_filename: str
    chunk_index: int
    content: str


class KnowledgePointDetailResponse(BaseModel):
    id: UUID
    course_id: UUID
    name: str
    description: str | None
    chapter: str | None
    # 未经重算时为 null。
    importance_score: float | None
    sources: list[KnowledgePointSource]


class KnowledgePointImportanceItem(BaseModel):
    """单个知识点的重要度计算结果（含分项，便于解释分数从哪来）。"""

    id: UUID
    name: str
    frequency: int
    weighted_frequency: float
    frequency_score: float
    source_score: float
    importance_score: float


class ImportanceRecalculateResponse(BaseModel):
    course_id: UUID
    total_knowledge_points: int
    updated: int
    # 归一化基准，用于解释「为什么这个是 100 分」。
    max_frequency: int
    max_weighted_frequency: float
    knowledge_points: list[KnowledgePointImportanceItem]
