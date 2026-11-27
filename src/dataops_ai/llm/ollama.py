import asyncio

import httpx
from pydantic import BaseModel, Field, ValidationError

from dataops_ai.llm.base import LLMConfigurationError, LLMUnavailable
from dataops_ai.llm.models import LLMResponse, Message
from dataops_ai.observability.logging import logger
from dataops_ai.observability.metrics import LLM_DURATION, LLM_REQUESTS


class OllamaMessage(BaseModel):
    content: str


class OllamaReply(BaseModel):
    model: str
    message: OllamaMessage
    prompt_eval_count: int | None = Field(default=None, ge=0)
    eval_count: int | None = Field(default=None, ge=0)


class OllamaModel(BaseModel):
    name: str


class OllamaTags(BaseModel):
    models: list[OllamaModel]


class OllamaProvider:
    def __init__(self, client: httpx.AsyncClient, model: str, timeout: float) -> None:
        self.client = client
        self.model = model.strip()
        self.timeout = timeout

    async def readiness(self) -> str:
        if not self.model:
            return "unconfigured"
        try:
            response = await self.client.get("/api/tags", timeout=2.0)
            response.raise_for_status()
            tags = OllamaTags.model_validate_json(response.content)
        except (httpx.HTTPError, ValidationError):
            return "unavailable"
        model = (
            self.model
            if ":" in self.model.rsplit("/", 1)[-1]
            else f"{self.model}:latest"
        )
        return (
            "ok" if any(item.name == model for item in tags.models) else "model_missing"
        )

    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse:
        return await self._chat(messages, temperature=temperature)

    async def chat_structured(
        self, messages: list[Message], schema: dict[str, object]
    ) -> LLMResponse:
        return await self._chat(messages, temperature=0, schema=schema)

    async def _chat(
        self,
        messages: list[Message],
        *,
        temperature: float,
        schema: dict[str, object] | None = None,
    ) -> LLMResponse:
        outcome = "error"
        usage: dict[str, int] = {}
        with LLM_DURATION.labels("ollama").time():
            try:
                if not self.model:
                    raise LLMConfigurationError(
                        "Set DATAOPS_OLLAMA_MODEL to an installed model."
                    )
                async with asyncio.timeout(self.timeout):
                    response = await self.client.post(
                        "/api/chat",
                        json={
                            "model": self.model,
                            "messages": [message.model_dump() for message in messages],
                            "stream": False,
                            "options": (
                                {"temperature": temperature, "num_predict": 192}
                                if schema is not None
                                else {"temperature": temperature}
                            ),
                            **({"format": schema} if schema is not None else {}),
                        },
                    )
                if response.status_code == 404:
                    raise LLMConfigurationError(
                        "Ollama model missing. Check the configured name and tag."
                    )
                response.raise_for_status()
                reply = OllamaReply.model_validate_json(response.content)
                if reply.prompt_eval_count is not None and reply.eval_count is not None:
                    usage = {
                        "prompt_tokens": reply.prompt_eval_count,
                        "completion_tokens": reply.eval_count,
                    }
                result = LLMResponse(
                    answer=reply.message.content.strip(), model=reply.model
                )
                outcome = "ok"
                return result
            except (httpx.TimeoutException, TimeoutError):
                raise LLMUnavailable(
                    "Ollama timed out generating a response."
                ) from None
            except (httpx.HTTPError, ValidationError):
                raise LLMUnavailable(
                    "Ollama is unavailable or returned an invalid response."
                ) from None
            finally:
                LLM_REQUESTS.labels("ollama", outcome).inc()
                logger.info(
                    "llm_request_finished",
                    extra={
                        "fields": {"provider": "ollama", "outcome": outcome, **usage}
                    },
                )
