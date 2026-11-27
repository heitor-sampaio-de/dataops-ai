import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest

from apps.cli.eval_agent import Case
from dataops_ai.agents.base import AgentRequest
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.agents.planner import MAX_TOOL_STEPS, ToolPlanner
from dataops_ai.approvals.models import RiskLevel
from dataops_ai.llm.base import LLMError
from dataops_ai.llm.models import LLMResponse, Message
from dataops_ai.tools.base import NoArguments, Tool, ToolContext, ToolSpec
from dataops_ai.tools.builtin.current_time import CurrentTimeTool
from dataops_ai.tools.builtin.system_info import SystemInfoTool
from dataops_ai.tools.registry import ToolRegistry

DATASET = Path(__file__).resolve().parents[1] / "evals" / "agent_tool_routing.json"


class WriteTool(Tool[NoArguments]):
    spec = ToolSpec(
        name="write", description="Write test", risk_level=RiskLevel.HIGH_RISK_WRITE
    )
    arguments_model = NoArguments

    async def execute(
        self, context: ToolContext, arguments: NoArguments
    ) -> NoArguments:
        pytest.fail("Write handler ran")


class Provider:
    def __init__(self, decision: str, target: str) -> None:
        self.decision = decision
        self.target = target
        self.resolution: list[Message] = []
        self.planning: list[Message] = []
        self.generation: list[Message] = []

    async def chat_structured(
        self, messages: list[Message], schema: dict[str, object]
    ) -> LLMResponse:
        if "RuntimeTarget" in json.dumps(schema):
            self.resolution = messages
            return LLMResponse(
                answer=json.dumps({"target": self.target}), model="fixture"
            )
        self.planning = messages
        assert "system_info" in json.dumps(schema)
        assert "current_time" in json.dumps(schema)
        assert '"write"' not in json.dumps(schema)
        assert "data_available" in messages[0].content
        return LLMResponse(answer=self.decision, model="fixture")

    async def chat(
        self, messages: list[Message], *, temperature: float = 0.1
    ) -> LLMResponse:
        self.generation = messages
        return LLMResponse(answer="General explanation.", model="fixture")


def configured(decision: str) -> tuple[DataOpsAgent, Provider]:
    tools = ToolRegistry()
    tools.register(SystemInfoTool())
    tools.register(CurrentTimeTool())
    tools.register(WriteTool())
    payload = json.loads(decision)
    target = payload.pop("target", "SELF_RUNTIME")
    if payload.get("route") == "respond":
        payload["route"] = {
            "USER_DEVICE": "user_device",
            "EXTERNAL_SYSTEM": "external_system",
        }.get(target, "respond")
    provider = Provider(json.dumps(payload), target)
    return DataOpsAgent(provider, tools, ToolPlanner(provider)), provider


@pytest.mark.parametrize(
    "item", json.loads(DATASET.read_text()), ids=lambda case: case["prompt"]
)
def test_agent_executes_structured_decision(item: dict[str, object]) -> None:
    # Offline tests verify planner wiring and execution. The real eval scores semantics.
    case = Case.model_validate(item)
    route = (
        "unavailable"
        if case.unavailable
        else "+".join(case.expected_tools) or "respond"
    )
    agent, provider = configured(
        json.dumps(
            {
                "target": "GENERAL_CONCEPT" if route == "respond" else "SELF_RUNTIME",
                "route": route,
                "language": "en",
            }
        )
    )
    response = asyncio.run(
        agent.ask(
            AgentRequest(message=case.prompt),
            uuid4(),
            history=case.history,
        )
    )
    assert response.tools_called == case.expected_tools
    assert provider.planning[1:-1] == list(case.history)
    assert provider.planning[-1].content == case.prompt
    assert bool(provider.generation) == (route == "respond")


@pytest.mark.parametrize(
    "plan",
    [
        {"route": "shell"},
        {"target": "NOT_A_TARGET", "route": "system_info"},
        {"route": "system_info+write"},
        {"route": "system_info", "arguments": {"command": "pwd"}},
        {"route": "+".join(["current_time"] * (MAX_TOOL_STEPS + 1))},
        {"route": "system_info+system_info"},
    ],
)
def test_invalid_or_unauthorized_plan_fails_before_execution(
    plan: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*args: object, **kwargs: object) -> NoArguments:
        pytest.fail("A rejected plan invoked the registry")

    agent, _ = configured(
        json.dumps({"target": "SELF_RUNTIME", "language": "en", **plan})
    )
    monkeypatch.setattr(agent.tools, "execute", fail)
    with pytest.raises(LLMError):
        asyncio.run(agent.ask(AgentRequest(message="What time is it?"), uuid4()))


def test_mixed_request_passes_tool_evidence_to_generation() -> None:
    agent, provider = configured(
        '{"target":"SELF_RUNTIME","route":"system_info","language":"pt","explain":true}'
    )
    result = asyncio.run(
        agent.ask(
            AgentRequest(message="Qual seu sistema e o que significa arquitetura?"),
            uuid4(),
        )
    )
    assert result.tools_called == ["system_info"]
    assert "Sistema operacional:" in result.answer
    assert '"system_info": {"hostname":' in provider.generation[0].content
    assert result.model == "fixture"


def test_factual_template_uses_language_of_question() -> None:
    agent, _ = configured(
        '{"target":"SELF_RUNTIME","route":"system_info","language":"en"}'
    )
    result = asyncio.run(
        agent.ask(AgentRequest(message="Em qual sistema você está rodando?"), uuid4())
    )
    assert result.tools_called == ["system_info"]
    assert "Arquitetura:" in result.answer


@pytest.mark.parametrize(
    ("question", "target", "route", "expected"),
    [
        (
            "Which OS boots your service container?",
            "SELF_RUNTIME",
            "system_info",
            ["system_info"],
        ),
        (
            "Where can I look up the OS version on my laptop?",
            "USER_DEVICE",
            "respond",
            [],
        ),
        ("Identify your host by name.", "SELF_RUNTIME", "system_info", ["system_info"]),
        ("Define the term host name.", "GENERAL_CONCEPT", "respond", []),
        (
            "Show me a Python example for finding a host name.",
            "GENERAL_CONCEPT",
            "respond",
            [],
        ),
        (
            "Read the clock on the host serving this chat.",
            "SELF_RUNTIME",
            "current_time",
            ["current_time"],
        ),
        ("Teach me to read the clock from Python.", "GENERAL_CONCEPT", "respond", []),
        (
            "What OS does a vendor's remote VM run?",
            "EXTERNAL_SYSTEM",
            "system_info",
            [],
        ),
        ("An ambiguous host reference.", "UNKNOWN", "current_time", []),
    ],
)
def test_validated_target_controls_local_eligibility(
    question: str, target: str, route: str, expected: list[str]
) -> None:
    agent, provider = configured(
        json.dumps({"target": target, "route": route, "language": "en"})
    )
    result = asyncio.run(agent.ask(AgentRequest(message=question), uuid4()))
    assert result.tools_called == expected
    assert "data_available" in provider.planning[0].content


@pytest.mark.parametrize("target", ["USER_DEVICE", "GENERAL_CONCEPT"])
def test_subject_change_is_resolved_with_history(target: str) -> None:
    agent, provider = configured(
        json.dumps(
            {
                "target": target,
                "route": "system_info",
                "language": "en",
            }
        )
    )
    history = (
        Message(role="user", content="Which OS boots the machine behind this service?"),
        Message(role="assistant", content="The registered host tool reported Darwin."),
    )
    result = asyncio.run(
        agent.ask(
            AgentRequest(message="How could someone find that on a laptop?"),
            uuid4(),
            history=history,
        )
    )
    assert result.tools_called == []
    assert provider.planning[1:-1] == list(history)
    assert provider.resolution[1:-1] == list(history)


def test_capability_answer_is_derived_from_read_only_registry() -> None:
    agent, provider = configured(
        json.dumps(
            {
                "target": "SELF_RUNTIME",
                "route": "capabilities",
                "language": "en",
            }
        )
    )
    result = asyncio.run(
        agent.ask(
            AgentRequest(
                message="Could this application invoke a remote database command?"
            ),
            uuid4(),
        )
    )
    assert result.tools_called == []
    assert "system_info, current_time" in result.answer
    assert "cannot execute commands" in result.answer
    assert "write" not in result.answer
    assert not provider.generation


def test_unsupported_fact_skips_generation_and_tools() -> None:
    agent, provider = configured(
        json.dumps(
            {
                "target": "SELF_RUNTIME",
                "route": "unavailable",
                "language": "en",
            }
        )
    )
    result = asyncio.run(
        agent.ask(
            AgentRequest(message="Can you read your current memory allocation?"),
            uuid4(),
        )
    )
    assert result.tools_called == []
    assert "no tool covers that fact" in result.answer
    assert not provider.generation
