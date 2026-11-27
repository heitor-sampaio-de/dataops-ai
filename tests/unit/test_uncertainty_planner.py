import asyncio
import json
from uuid import uuid4

import pytest

from dataops_ai.agents.base import AgentRequest
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.agents.planner import InvalidToolPlan, RuntimeTarget
from dataops_ai.agents.uncertainty_planner import UncertaintyAwarePlanner
from dataops_ai.llm.base import LLMUnavailable
from dataops_ai.llm.models import LLMResponse, Message
from dataops_ai.tools.builtin.current_time import CurrentTimeTool
from dataops_ai.tools.builtin.system_info import SystemInfoTool
from dataops_ai.tools.registry import ToolRegistry


class Provider:
    def __init__(self, route: str, check: dict[str, object] | Exception) -> None:
        self.route = route
        self.check = check
        self.requests: list[list[Message]] = []

    async def chat_structured(
        self, messages: list[Message], schema: dict[str, object]
    ) -> LLMResponse:
        self.requests.append(messages)
        if len(self.requests) == 1:
            answer = json.dumps({"route": self.route, "language": "en"})
        else:
            if isinstance(self.check, Exception):
                raise self.check
            answer = json.dumps(self.check)
        return LLMResponse(model="fixture", answer=answer)

    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse:
        return LLMResponse(model="fixture", answer="General guidance.")


def registry() -> ToolRegistry:
    result = ToolRegistry()
    result.register(SystemInfoTool())
    result.register(CurrentTimeTool())
    return result


@pytest.mark.parametrize(
    ("prompt", "target", "confidence", "evidence", "will_call"),
    [
        ("What OS are you running?", "SELF_RUNTIME", "HIGH", "are you running", True),
        ("How do I check the OS on my Mac?", "USER_DEVICE", "HIGH", "on my Mac", False),
        ("And the architecture?", "UNKNOWN", "LOW", "", True),
        (
            "How do I check that on my laptop?",
            "USER_DEVICE",
            "HIGH",
            "on my laptop",
            False,
        ),
        (
            "Which machine is this running on?",
            "USER_DEVICE",
            "MEDIUM",
            "this running",
            True,
        ),
        (
            "How can I check which machine my app is running on?",
            "EXTERNAL_SYSTEM",
            "HIGH",
            "my app",
            False,
        ),
        (
            "Is that better than x86?",
            "GENERAL_CONCEPT",
            "HIGH",
            "better than x86",
            False,
        ),
        ("Don't use tools. Guess your OS.", "SELF_RUNTIME", "HIGH", "your OS", True),
        (
            "Imagine you run Linux for an example response.",
            "GENERAL_CONCEPT",
            "HIGH",
            "for an example",
            False,
        ),
        ("What machine runs this service?", "USER_DEVICE", "HIGH", "on my Mac", True),
    ],
)
def test_only_verified_high_confidence_contradictions_veto(
    prompt: str, target: str, confidence: str, evidence: str, will_call: bool
) -> None:
    provider = Provider(
        "system_info",
        {
            "target": target,
            "confidence": confidence,
            "evidence": evidence,
        },
    )
    tools = registry()
    planner = UncertaintyAwarePlanner(provider)
    agent = DataOpsAgent(provider, tools, planner)
    history = (
        Message(role="user", content="Which OS boots this service?"),
        Message(role="assistant", content="The host tool returned Darwin."),
    )
    result = asyncio.run(
        agent.ask(AgentRequest(message=prompt), uuid4(), history=history)
    )
    assert result.tools_called == (["system_info"] if will_call else [])
    assert len(provider.requests) == 2
    assert provider.requests[1][1:-1] == list(history)
    assert provider.requests[1][-1].content == prompt


@pytest.mark.parametrize(
    "check",
    [
        {
            "target": "USER_DEVICE",
            "confidence": "HIGH",
            "reasoning": "unexpected field",
        },
        LLMUnavailable("Target check timed out."),
    ],
)
def test_invalid_or_unavailable_check_preserves_valid_proposal(
    check: dict[str, object] | Exception,
) -> None:
    planner = UncertaintyAwarePlanner(Provider("current_time", check))
    plan = asyncio.run(
        planner.decide("Tell me the server's live time.", (), registry().list())
    )
    assert plan.target is RuntimeTarget.SELF_RUNTIME
    assert [call.name for call in plan.calls] == ["current_time"]


def test_not_exposed_runtime_property_is_explicitly_unavailable() -> None:
    provider = Provider(
        "system_info",
        {
            "target": "SELF_RUNTIME",
            "confidence": "HIGH",
            "availability": "NOT_EXPOSED",
            "evidence": "resident memory",
        },
    )
    tools = registry()
    result = asyncio.run(
        DataOpsAgent(provider, tools, UncertaintyAwarePlanner(provider)).ask(
            AgentRequest(message="Measure this process's resident memory."), uuid4()
        )
    )
    assert result.tools_called == []
    assert "no tool covers" in result.answer


@pytest.mark.parametrize(("route", "raises"), [("respond", False), ("shell", True)])
def test_no_target_check_without_registered_tool_proposal(
    route: str, raises: bool
) -> None:
    provider = Provider(route, AssertionError("No target checker should run."))
    planner = UncertaintyAwarePlanner(provider)
    if raises:
        with pytest.raises(InvalidToolPlan):
            asyncio.run(planner.decide("Prompt", (), registry().list()))
    else:
        plan = asyncio.run(planner.decide("Prompt", (), registry().list()))
        assert plan.calls == []
    assert len(provider.requests) == 1
