import asyncio
import json

import httpx
import pytest

from dataops_ai.llm.base import LLMConfigurationError, LLMUnavailable
from dataops_ai.llm.models import Message
from dataops_ai.llm.ollama import OllamaProvider


def test_chat_and_readiness() -> None:
    def mock(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "test:latest"}]})
        assert request.url.path == "/api/chat"
        assert json.loads(request.content) == {
            "model": "test",
            "messages": [{"role": "user", "content": "Hello"}],
            "stream": False,
            "options": {"temperature": 0.1},
        }
        return httpx.Response(200, json={"model": "test", "message": {"content": "Hi"}})

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="http://ollama", transport=httpx.MockTransport(mock)
        ) as client:
            provider = OllamaProvider(client, "test", 1)
            assert await provider.readiness() == "ok"
            assert (
                await OllamaProvider(client, "other", 1).readiness() == "model_missing"
            )
            result = await provider.chat([Message(role="user", content="Hello")])
            assert (result.answer, result.model) == ("Hi", "test")

    asyncio.run(run())


@pytest.mark.parametrize(
    ("model", "status", "error"),
    [
        ("", 200, LLMConfigurationError),
        ("test", 404, LLMConfigurationError),
        ("test", 200, LLMUnavailable),
        ("test", 500, LLMUnavailable),
    ],
)
def test_safe_provider_failures(
    model: str, status: int, error: type[Exception]
) -> None:
    def mock(request: httpx.Request) -> httpx.Response:
        assert model
        return httpx.Response(status, text="internal provider details")

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="http://ollama", transport=httpx.MockTransport(mock)
        ) as client:
            with pytest.raises(error) as exc:
                await OllamaProvider(client, model, 1).chat([])
            assert "internal provider details" not in str(exc.value)

    asyncio.run(run())


def test_timeout() -> None:
    async def mock(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        pytest.fail("The overall deadline was ignored")

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="http://ollama", transport=httpx.MockTransport(mock)
        ) as client:
            with pytest.raises(LLMUnavailable, match="timed out"):
                await OllamaProvider(client, "test", 0.01).chat([])

    asyncio.run(run())


def test_structured_chat_sends_json_schema() -> None:
    schema: dict[str, object] = {
        "type": "object",
        "properties": {"route": {"type": "string", "enum": ["respond", "system_info"]}},
    }

    def mock(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["format"] == schema
        assert payload["options"]["temperature"] == 0
        return httpx.Response(
            200,
            json={
                "model": "test",
                "message": {"content": '{"route":"system_info"}'},
                "prompt_eval_count": 25,
                "eval_count": 8,
            },
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            base_url="http://ollama", transport=httpx.MockTransport(mock)
        ) as client:
            answer = await OllamaProvider(client, "test", 1).chat_structured(
                [Message(role="user", content="Which OS are you on?")], schema
            )
            assert json.loads(answer.answer) == {"route": "system_info"}

    asyncio.run(run())
