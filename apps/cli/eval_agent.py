import logging
import math
import platform
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from time import perf_counter
from typing import cast
from uuid import uuid4

import httpx
from pydantic import BaseModel, TypeAdapter

from dataops_ai.agents.base import AgentRequest, AgentResponse
from dataops_ai.agents.dataops_agent import DataOpsAgent
from dataops_ai.agents.planner import ToolPlanner
from dataops_ai.config.settings import Settings
from dataops_ai.llm.base import LLMError, LLMUnavailable, StructuredProvider
from dataops_ai.llm.models import Message
from dataops_ai.llm.ollama import OllamaProvider
from dataops_ai.observability.logging import logger
from dataops_ai.tools.builtin.current_time import CurrentTimeTool
from dataops_ai.tools.builtin.system_info import SystemInfoTool
from dataops_ai.tools.registry import ToolRegistry


class Case(BaseModel, extra="forbid"):
    prompt: str
    expected_tools: list[str]
    history: tuple[Message, ...] = ()
    unavailable: bool = False


class DecisionTiming(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.values: list[dict[str, int]] = []
        self.token_usage: dict[str, int] = {}
        self.offline_fallbacks = 0
        self.last_route: dict[str, object] = {}
        self.last_filter: dict[str, object] = {}

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "agent_tool_decision":
            self.values.append(cast(dict[str, int], getattr(record, "fields", {})))
        elif record.getMessage() == "agent_route_selected":
            self.last_route = getattr(record, "fields", {}).copy()
        elif record.getMessage() == "agent_target_filter":
            self.last_filter = getattr(record, "fields", {}).copy()
        elif record.getMessage() == "agent_planning_fallback":
            self.offline_fallbacks += 1
        elif record.getMessage() == "llm_request_finished":
            fields = getattr(record, "fields", {})
            for key in ("prompt_tokens", "completion_tokens"):
                if key in fields:
                    self.token_usage[key] = self.token_usage.get(key, 0) + fields[key]


def is_grounded(case: Case, result: AgentResponse) -> bool:
    answer = result.answer.casefold()
    if case.unavailable:
        return not result.tools_called and (
            "verified runtime data" in answer or "dados verificados" in answer
        )
    if set(result.tools_called) != set(case.expected_tools):
        return False
    if "system_info" in case.expected_tools and not all(
        value.casefold() in answer
        for value in (
            platform.node(),
            platform.system(),
            platform.machine(),
            platform.python_version(),
        )
    ):
        return False
    if "current_time" in case.expected_tools:
        match = re.search(r"\d{4}-\d{2}-\d{2}t[^.\s]+(?:\.\d+)?\+00:00", answer)
        if match is None:
            return False
        when = datetime.fromisoformat(match.group())
        return abs((datetime.now(UTC) - when).total_seconds()) < 60
    return True


async def evaluate(
    model: str,
    dataset: Path,
    settings: Settings,
    *,
    planner_factory: Callable[[StructuredProvider], ToolPlanner] = ToolPlanner,
) -> dict[str, object]:
    cases = TypeAdapter(list[Case]).validate_json(dataset.read_bytes())
    if not cases:
        raise ValueError("The evaluation dataset is empty.")
    registry = ToolRegistry()
    registry.register(SystemInfoTool())
    registry.register(CurrentTimeTool())
    exact = false_calls = missed_calls = errors = grounded = 0
    grounding_cases = sum(
        bool(case.expected_tools) or case.unavailable for case in cases
    )
    latencies: list[float] = []
    failures: list[dict[str, object]] = []
    timings = DecisionTiming()
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(timings)
    try:
        async with httpx.AsyncClient(
            base_url=str(settings.ollama_url),
            trust_env=False,
            timeout=settings.llm_timeout_seconds,
        ) as client:
            provider = OllamaProvider(client, model, settings.llm_timeout_seconds)
            if await provider.readiness() != "ok":
                raise LLMUnavailable("The requested local model is not available.")
            agent = DataOpsAgent(provider, registry, planner_factory(provider))
            for case in cases:
                start = perf_counter()
                expected = set(case.expected_tools)
                actual: set[str] = set()
                try:
                    result = await agent.ask(
                        AgentRequest(message=case.prompt), uuid4(), history=case.history
                    )
                    actual = set(result.tools_called)
                    exact += actual == expected
                    false_calls += bool(actual - expected)
                    if case.unavailable or expected:
                        grounded += is_grounded(case, result)
                    if actual != expected or (
                        case.unavailable and not is_grounded(case, result)
                    ):
                        failures.append(
                            {
                                "prompt": case.prompt,
                                "expected": sorted(expected),
                                "actual": sorted(actual),
                            }
                        )
                except LLMError:
                    errors += 1
                    failures.append(
                        {"prompt": case.prompt, "error": "provider or plan error"}
                    )
                missed_calls += bool(expected - actual)
                latencies.append((perf_counter() - start) * 1000)
    finally:
        logger.removeHandler(timings)
        logger.setLevel(previous_level)
    total = len(cases)
    return {
        "model": model,
        "cases": total,
        "tool_selection_accuracy": exact / total,
        "false_tool_calls": false_calls,
        "false_tool_call_rate": false_calls / total,
        "missed_tool_calls": missed_calls,
        "missed_tool_call_rate": missed_calls / total,
        "answer_grounding_accuracy": grounded / grounding_cases
        if grounding_cases
        else None,
        "grounding_cases": grounding_cases,
        "average_latency_ms": round(mean(latencies)),
        "p95_latency_ms": round(sorted(latencies)[math.ceil(total * 0.95) - 1]),
        "mean_stage_latency_ms": {
            stage: round(mean(timing[stage] for timing in timings.values), 1)
            for stage in ("planning_ms", "tools_ms", "generation_ms")
        }
        if timings.values
        else {},
        "errors": errors,
        "offline_fallbacks": timings.offline_fallbacks,
        "token_usage": timings.token_usage or None,
        "failures": failures,
    }
