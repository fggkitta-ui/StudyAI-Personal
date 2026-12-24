"""LLM 调用 service：封装 OpenAI 兼容的 chat/completions 接口。

rag 通过它调用大模型，未来切换 provider（OpenAI/DeepSeek/Qwen/Ollama）只需改配置。
"""

import httpx

from app.core.config import settings


class LLMError(Exception):
    """LLM 调用失败（未配置 / 网络 / 状态码异常 / 响应格式异常）。"""


def chat(system_prompt: str, user_prompt: str) -> str:
    """调用 LLM chat completion，返回回答文本。"""
    if not settings.llm_api_key.strip():
        raise LLMError("未配置 LLM_API_KEY，无法调用 LLM")

    base = settings.llm_api_base.strip()
    if not base:
        raise LLMError("未配置 LLM_API_BASE，无法调用 LLM")

    model = settings.llm_model.strip()
    if not model:
        raise LLMError("未配置 LLM_MODEL，无法调用 LLM")

    url = f"{base.rstrip('/')}/chat/completions"
    try:
        response = httpx.post(
            url,
            json={
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
            timeout=settings.llm_timeout_seconds,
        )
    except Exception as exc:
        # 网络错误 / 超时等统一转 LLMError，不向调用方泄露内部细节。
        raise LLMError("LLM API 调用失败") from exc

    if response.status_code != 200:
        # 不回显上游响应体，避免把请求细节或凭证相关内容带给调用方。
        raise LLMError(
            f"LLM API 返回状态码 {response.status_code}，"
            "请检查 LLM_API_BASE、LLM_MODEL 和密钥配置"
        )

    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise LLMError("LLM 响应格式异常") from exc

    if not isinstance(content, str) or not content.strip():
        raise LLMError("LLM 响应内容为空")

    return content
