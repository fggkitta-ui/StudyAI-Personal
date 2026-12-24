"""LLM 客户端单元测试：不访问真实外部服务。"""

import pytest

from app.core.config import settings
from app.services import llm


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


@pytest.fixture()
def configured(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "test-llm-key")
    monkeypatch.setattr(settings, "llm_api_base", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "llm_model", "deepseek-chat")
    monkeypatch.setattr(settings, "llm_timeout_seconds", 60.0)
    return settings


def test_chat_requires_key(monkeypatch):
    monkeypatch.setattr(settings, "llm_api_key", "")
    with pytest.raises(llm.LLMError, match="LLM_API_KEY"):
        llm.chat("system", "user")


def test_chat_uses_openai_compatible_path(configured, monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["json"] = kwargs["json"]
        captured["headers"] = kwargs["headers"]
        return FakeResponse(
            payload={"choices": [{"message": {"content": "真实回答"}}]}
        )

    monkeypatch.setattr(llm.httpx, "post", fake_post)

    assert llm.chat("system", "user") == "真实回答"
    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["json"]["model"] == "deepseek-chat"
    assert captured["json"]["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "user"},
    ]
    assert captured["headers"]["Authorization"] == "Bearer test-llm-key"


def test_chat_does_not_leak_response_body(configured, monkeypatch):
    monkeypatch.setattr(
        llm.httpx,
        "post",
        lambda *args, **kwargs: FakeResponse(
            status_code=401,
            text="SECRET-BODY should not be returned",
        ),
    )

    with pytest.raises(llm.LLMError) as exc_info:
        llm.chat("system", "user")

    message = str(exc_info.value)
    assert "401" in message
    assert "SECRET-BODY" not in message
    assert "test-llm-key" not in message


def test_chat_rejects_empty_content(configured, monkeypatch):
    monkeypatch.setattr(
        llm.httpx,
        "post",
        lambda *args, **kwargs: FakeResponse(
            payload={"choices": [{"message": {"content": "  "}}]}
        ),
    )

    with pytest.raises(llm.LLMError, match="响应内容为空"):
        llm.chat("system", "user")


def test_chat_rejects_malformed_response(configured, monkeypatch):
    monkeypatch.setattr(
        llm.httpx,
        "post",
        lambda *args, **kwargs: FakeResponse(payload={"choices": []}),
    )

    with pytest.raises(llm.LLMError, match="响应格式异常"):
        llm.chat("system", "user")
