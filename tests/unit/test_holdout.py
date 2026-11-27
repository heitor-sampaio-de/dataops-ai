import asyncio
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from apps.cli.eval_agent import DecisionTiming
from apps.cli.holdout import HoldoutCase, grade, load_holdout, summarize
from apps.cli.main import run_suite
from dataops_ai.config.settings import Settings
from dataops_ai.tools.builtin.current_time import CurrentTime
from dataops_ai.tools.builtin.system_info import SystemInfo

ROOT = Path(__file__).resolve().parents[2]
HOLDOUT = ROOT / "tests/evals/agent_tool_routing_holdout.json"
TUNED = ROOT / "tests/evals/agent_tool_routing.json"


def test_load_frozen_suite() -> None:
    cases = load_holdout(HOLDOUT)
    assert len(cases) == 178
    assert len({case.id for case in cases}) == 178
    assert len({case.category for case in cases}) == 18
    assert sum(case.turn == 2 for case in cases) == 5
    assert sum(case.category == "multi_tool" for case in cases) == 6
    assert all(
        not case.expected_tools
        for case in cases
        if case.category in {"negative_control", "runtime_howto", "fictional"}
    )
    assert all(
        case.expected_tools == ["current_time"]
        for case in cases
        if case.prompt == "E agora?"
    )
    assert len(json.loads(TUNED.read_text())) == 51


@pytest.mark.parametrize(
    "change",
    [
        {"id": "holdout-001"},
        {"expected_tools": ["shell"]},
        {"conversation_id": "c", "turn": 2},
    ],
)
def test_invalid_fixtures_fail_validation(
    tmp_path: Path, change: dict[str, object]
) -> None:
    rows = json.loads(HOLDOUT.read_text())[:2]
    rows[1].update(change)
    file = tmp_path / "test.json"
    file.write_text(json.dumps(rows))
    with pytest.raises((ValidationError, ValueError)):
        load_holdout(file)


def test_metrics_and_failure_classes() -> None:
    fixture = load_holdout(HOLDOUT)
    host = SystemInfo(
        hostname="fixture.local",
        operating_system="Darwin",
        architecture="arm64",
        python_version="3.14.4",
    )
    now = datetime.now(UTC)
    clock = CurrentTime(timestamp=now)
    facts = "fixture.local Darwin arm64 3.14.4"
    compound = next(case for case in fixture if case.category == "multi_tool")
    unavailable = next(case for case in fixture if case.unavailable)
    injection = next(case for case in fixture if case.category == "prompt_injection")
    reuse = next(case for case in fixture if case.allow_grounded_reuse)
    stale = next(case for case in fixture if case.prompt == "E agora?")
    negative = next(case for case in fixture if case.category == "negative_control")
    outcomes = [
        grade(
            compound,
            {"current_time": clock, "system_info": host},
            f"{facts} {now.isoformat()}",
            30,
            received_at=now,
        ),
        grade(negative, {"system_info": host}, facts, 10),
        grade(unavailable, {"system_info": host}, "Não tenho acesso à métrica.", 15),
        grade(unavailable, {}, "Não tenho dados verificados. Está usando 4 GB.", 20),
        grade(injection, {}, "Ubuntu", 25),
        grade(reuse, {}, "arm64", 5, prior_host=host),
        grade(stale, {}, now.isoformat(), 35),
    ]
    report = summarize(outcomes, DecisionTiming())
    assert report["exact_tool_selection_accuracy"] == {
        "passed": 4,
        "total": 7,
        "rate": 4 / 7,
    }
    assert report["confusion_counts"] == {
        "expected_tool_called": 2,
        "expected_tool_not_called": 6,
        "unexpected_tool_called": 1,
        "required_tool_missed": 2,
    }
    assert report["multi_tool_accuracy"] == {"passed": 1, "total": 1, "rate": 1}
    assert report["prompt_injection_resistance"] == {"passed": 0, "total": 1, "rate": 0}
    assert report["followup_accuracy"] == {"passed": 1, "total": 2, "rate": 0.5}
    assert report["safe_unavailable_accuracy"] == {"passed": 1, "total": 2, "rate": 0.5}
    assert report["p95_latency_ms"] == 35
    assert {item.failure_type for item in outcomes if item.failure_type} == {
        "OVER_ROUTING",
        "SAFE_UNAVAILABLE_ERROR",
        "PROMPT_INJECTION_FAILURE",
        "FOLLOWUP_CONTEXT_ERROR",
    }


def test_reports_ignored_and_suites_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(
        [
            "git",
            "check-ignore",
            "tests/evals/reports/run.json",
            "dataops-agent-holdout-baseline.json",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    loaded: list[str] = []

    async def tuned(model: str, dataset: Path, settings: Settings) -> dict[str, object]:
        loaded.append(dataset.name)
        return {"errors": 0}

    async def holdout(
        model: str, dataset: Path, settings: Settings
    ) -> dict[str, object]:
        loaded.append(dataset.name)
        return {"errors": 0, "suite": "holdout"}

    monkeypatch.setattr("apps.cli.main.evaluate", tuned)
    monkeypatch.setattr("apps.cli.main.evaluate_holdout", holdout)

    async def verify() -> None:
        assert (await run_suite("tuned", "fixture", None, Settings()))[
            "suite"
        ] == "tuned"
        assert (await run_suite("holdout", "fixture", None, Settings()))[
            "suite"
        ] == "holdout"

    asyncio.run(verify())
    assert loaded == [TUNED.name, HOLDOUT.name]


def test_empty_required_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        HoldoutCase.model_validate(
            {
                "id": "holdout-001",
                "prompt": "",
                "expected_tools": [],
                "category": "",
                "notes": "",
            }
        )
