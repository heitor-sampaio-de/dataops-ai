import asyncio
from uuid import uuid4

from dataops_ai.agents.base import AgentRequest
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.llm.models import LLMResponse, Message
from dataops_ai.tools.registry import ToolRegistry


class FakeProvider:
    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse:
        assert [message.role for message in messages] == ["system", "user"]
        assert messages[-1].content == "Hello"
        assert "Do not invent facts" in messages[0].content
        return LLMResponse(answer="Hi", model="fake")


def test_single_turn_response() -> None:
    request_id = uuid4()
    agent = DataOpsAgent(FakeProvider(), ToolRegistry())
    response = asyncio.run(agent.ask(AgentRequest(message="Hello"), request_id))
    assert response.request_id == request_id
    assert (response.answer, response.model, response.tools_called) == (
        "Hi",
        "fake",
        [],
    )
    assert response.latency_ms >= 0
    assert response.timestamp.utcoffset() is not None
