"""文本切分：把 raw_text 切成多个 chunk 的 content。

第一版采用简单、可解释的策略：段落/换行优先，再限制最大长度，相邻 chunk 之间用 overlap 重叠。
"""

DEFAULT_CHUNK_SIZE = 800
DEFAULT_OVERLAP = 150


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[str]:
    """把文本切分成多个 chunk。

    策略：
    - 段落（换行）是基本单元，不轻易切断，避免句子/段落破碎。
    - 每个 chunk 长度不超过 chunk_size。
    - 相邻 chunk 之间共享 overlap 个字符，避免边界信息丢失。
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size 必须为正数")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap 必须满足 0 <= overlap < chunk_size")

    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    if not paragraphs:
        return []

    chunks: list[str] = []
    current = paragraphs[0]
    for para in paragraphs[1:]:
        if len(current) + 1 + len(para) <= chunk_size:
            current += "\n" + para
        else:
            chunks.append(current)
            # overlap：新 chunk 以旧 chunk 末尾 overlap 字符开头，保留跨边界上下文。
            current = (current[-overlap:] + "\n" + para) if overlap else para
    chunks.append(current)

    # 单个段落本身超过 chunk_size（罕见）：按字符硬切，保证不超过 chunk_size。
    result: list[str] = []
    for chunk in chunks:
        if len(chunk) <= chunk_size:
            result.append(chunk)
        else:
            result.extend(
                chunk[i : i + chunk_size] for i in range(0, len(chunk), chunk_size)
            )
    return result
