"""The gemini provider with a fake SDK client: request shape, token accounting, fallbacks. No network."""

from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from pilot.llm.client import LLMClient, LLMError


class Pick(BaseModel):
    index: int


class FakeModels:
    def __init__(self, replies):
        self.replies, self.configs = list(replies), []

    def generate_content(self, model, contents, config):
        self.configs.append(config)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(text=r, usage_metadata=SimpleNamespace(
            prompt_token_count=1000, candidates_token_count=100, thoughts_token_count=50))


def client(monkeypatch, replies):
    monkeypatch.setenv("GEMINI_API_KEY", "placeholder")
    monkeypatch.setenv("GEMINI_RPM", "100000")
    c = LLMClient("gemini", "gemini-3.5-flash-lite")
    c._sdk = SimpleNamespace(models=FakeModels(replies))
    return c


def test_structured_output_cost_includes_thinking_tokens(monkeypatch):
    c = client(monkeypatch, ['{"index": 3}'])
    r = c.structured("t", "sys", "prompt", Pick, hints={})
    assert r.value.index == 3
    cfg = c._sdk.models.configs[0]
    assert cfg.response_mime_type == "application/json" and cfg.thinking_config.thinking_level.lower() == "minimal"
    assert cfg.temperature is None  # Gemini 3 runs at its default temperature
    # 1000 in at $0.30/M + (100 + 50) out at $2.50/M
    assert r.cost_usd == pytest.approx(1000 / 1e6 * 0.30 + 150 / 1e6 * 2.50)


def test_invalid_json_is_retried(monkeypatch):
    c = client(monkeypatch, ['not json', '{"index": 1}'])
    assert c.structured("t", "s", "p", Pick, hints={}).value.index == 1


def test_thinking_level_refused_falls_back(monkeypatch):
    c = client(monkeypatch, [RuntimeError("thinking_level MINIMAL is not supported"), '{"index": 2}'])
    assert c.structured("t", "s", "p", Pick, hints={}).value.index == 2
    assert c._sdk.models.configs[1].thinking_config is None and c._thinking_ok is False


def test_api_errors_become_llm_errors(monkeypatch):
    c = client(monkeypatch, [RuntimeError("API key not valid")] * 5)
    with pytest.raises(LLMError):
        c.structured("t", "s", "p", Pick, hints={})
