"""知识点提取 service：调用 LLM，从 chunk 内容中提取知识点候选。

本阶段只返回结构化候选（candidate），不落库；去重与写入 knowledge_points 放到 5.2/5.3。
"""

import json
import re

from app.schemas.knowledge_point import ChunkExtractionResult, KnowledgePointCandidate
from app.services.llm import LLMError, chat

EXTRACTION_SYSTEM_PROMPT = (
    "你是 StudyAI 的知识点提取助手，正在从大学课程资料中提取学习知识点。\n"
    "只根据提供的资料提取，不要添加资料之外的知识。\n"
    "知识点应该是有意义的概念、原理、定义、算法、机制、公式等，"
    "可独立学习、复习或考查；不要把普通句子直接当成知识点。\n"
    "避免重复或高度相似的知识点。\n"
    "description 必须简洁准确；如果资料明确提供章节信息，可以填入 chapter，否则留空。\n"
    "如果不确定，宁可不提取（返回空列表）。\n"
    "只返回合法 JSON，不要输出 Markdown，不要输出 JSON 之外的任何解释。\n"
    'JSON 格式：{"knowledge_points": [{"name": "知识点名称", '
    '"description": "简洁准确的描述", "chapter": "章节或空"}]}'
)


class KnowledgeExtractionError(Exception):
    """知识点提取失败（LLM 失败 / JSON 非法 / 结构不符）。"""


def extract_knowledge_points(chunks: list) -> list[ChunkExtractionResult]:
    """对多个 chunk 逐个提取知识点，返回每个 chunk 的候选列表。"""
    results: list[ChunkExtractionResult] = []
    for chunk in chunks:
        candidates = extract_chunk(chunk.content)
        results.append(
            ChunkExtractionResult(chunk_id=chunk.id, candidates=candidates)
        )
    return results


def extract_chunk(chunk_content: str) -> list[KnowledgePointCandidate]:
    """从一个 chunk 提取知识点候选列表。"""
    user_prompt = (
        "以下是课程资料中的一段内容：\n\n"
        f"{chunk_content}\n\n"
        "请从以上内容中提取知识点，返回合法 JSON。"
    )
    try:
        raw = chat(EXTRACTION_SYSTEM_PROMPT, user_prompt)
    except LLMError as exc:
        raise KnowledgeExtractionError(str(exc)) from exc

    return _parse_candidates(raw)


def _parse_candidates(raw: str) -> list[KnowledgePointCandidate]:
    data = _load_json(raw)
    if not isinstance(data, dict):
        raise KnowledgeExtractionError("LLM 返回结构不符合要求")

    items = data.get("knowledge_points", [])
    if not isinstance(items, list):
        raise KnowledgeExtractionError("LLM 返回结构不符合要求")

    try:
        return [KnowledgePointCandidate.model_validate(item) for item in items]
    except Exception as exc:
        raise KnowledgeExtractionError("LLM 返回的知识点结构不符合要求") from exc


def _load_json(raw: str) -> dict:
    """解析 LLM 返回的 JSON，容忍被 markdown 代码块包裹的情况。"""
    text = raw.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试提取第一个 {...} 块。
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    raise KnowledgeExtractionError("LLM 返回非法 JSON")
