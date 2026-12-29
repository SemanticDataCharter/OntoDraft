"""How the language model is called, and what happens when it refuses."""

from __future__ import annotations

import json

import httpx
import pytest

from app.services import llm_service


@pytest.mark.parametrize(
    ("base", "called"),
    [
        ("https://api.openai.com", "https://api.openai.com/v1/chat/completions"),
        ("https://api.openai.com/v1/", "https://api.openai.com/v1/chat/completions"),
        ("https://api.anthropic.com", "https://api.anthropic.com/v1/chat/completions"),
        (
            "https://generativelanguage.googleapis.com/v1beta/openai/",
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        ),
    ],
)
async def test_the_address_called(monkeypatch, base, called):
    settings = llm_service.get_settings().model_copy(
        update={"LLM_PROVIDER": "openai", "LLM_API_BASE": base, "LLM_API_KEY": "x"}
    )
    monkeypatch.setattr(llm_service, "get_settings", lambda: settings)
    client = llm_service.LLMClient()
    request = client._client.build_request("POST", client._resolve_endpoint())
    await client.close()
    assert str(request.url) == called


GOOGLE_LIMIT = [{"error": {"code": 429, "message": "You exceeded your quota.\nPlease retry in 11h23m6.9s."}}]


@pytest.fixture()
async def client_with(monkeypatch):
    """Build a client whose provider gives the listed answers in turn."""
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(llm_service.asyncio, "sleep", sleep)
    clients = []

    def build(*answers):
        left = list(answers)
        client = llm_service.LLMClient()
        client._client = httpx.AsyncClient(
            base_url="https://model.test",
            transport=httpx.MockTransport(lambda _: left.pop(0) if len(left) > 1 else left[0]),
        )
        clients.append(client)
        return client, waits

    yield build
    for client in clients:
        await client.close()


def answer(content="{}"):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


async def test_a_short_rate_limit_is_waited_out(client_with):
    limited = httpx.Response(429, headers={"retry-after": "20"}, json={})
    client, waits = client_with(limited, limited, limited, limited, answer('{"ok": 1}'))
    assert await client.complete("s", "u", {}) == {"ok": 1}
    assert waits == [20.5] * 4


async def test_a_long_rate_limit_ends_the_run_with_the_reason(client_with):
    client, waits = client_with(httpx.Response(429, json=GOOGLE_LIMIT))
    with pytest.raises(llm_service.LLMError, match="You exceeded your quota"):
        await client.complete("s", "u", {})
    assert waits == []


async def test_a_rate_limit_without_a_time_gives_up_in_the_end(client_with):
    client, waits = client_with(httpx.Response(429, text="slow down"))
    with pytest.raises(llm_service.LLMError, match="slow down"):
        await client.complete("s", "u", {})
    assert waits == [5.5, 10.5, 20.5, 40.5, 60.5, 60.5]


async def test_a_refused_key_gives_the_reason_at_once(client_with):
    client, waits = client_with(httpx.Response(401, json={"error": {"message": "Bad key"}}))
    with pytest.raises(llm_service.LLMError, match=r"\(401\): Bad key"):
        await client.complete("s", "u", {})
    assert waits == []


@pytest.mark.parametrize("provider", ["openai", "google", "anthropic"])
async def test_the_fields_sent_to_each_provider(client_with, provider):
    client, _ = client_with(answer())
    client._provider = provider
    sent = []
    client._client.event_hooks["request"] = [lambda r: _keep(sent, r)]
    await client.complete("s", "u", {"type": "object"})
    if provider == "anthropic":
        assert set(sent[0]) == {"model", "messages", "max_tokens"}
        assert "JSON object only" in sent[0]["messages"][0]["content"]
    else:
        assert sent[0]["temperature"] == 0.1
        assert sent[0]["response_format"] == {"type": "json_object"}


async def _keep(sent, request):
    sent.append(json.loads(request.content))


async def test_an_empty_answer_says_why(client_with):
    empty = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    client, _ = client_with(httpx.Response(200, json=empty))
    with pytest.raises(llm_service.LLMError, match="MAX_TOKENS"):
        await client.complete("s", "u", {})
