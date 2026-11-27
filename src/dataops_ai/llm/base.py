from typing import Protocol

from dataops_ai.llm.models import LLMResponse, Message


class LLMError(Exception):
    """A provider failure safe to present to API callers."""


class LLMConfigurationError(LLMError):
    pass


class LLMUnavailable(LLMError):
    pass


class LLMProvider(Protocol):
    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse: ...


class StructuredProvider(Protocol):
    async def chat_structured(
        self, messages: list[Message], schema: dict[str, object]
    ) -> LLMResponse: ...
