"""Deterministic Gold time series and interval reconciliation."""

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo


def report_time(utc: str, timezone: str) -> str:
    """Render an instant in an IANA zone while retaining its offset."""
    return datetime.fromisoformat(utc).astimezone(ZoneInfo(timezone)).isoformat()


def _utc(timestamp: datetime) -> str:
    return timestamp.astimezone(UTC).isoformat()


def _result(
    metric: str, start: str, end: str, value: float, unit: str, stage: str = ""
) -> dict[str, Any]:
    return {
        "metric_type": metric,
        "start_utc": start,
        "end_utc": end,
        "value_sum": value,
        "unit": unit,
        "stage": stage,
        "sample_count": 1,
    }


def _intervals(metric: str, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    starts: dict[datetime, list[tuple[datetime, str, float, str]]] = defaultdict(list)
    boundaries: set[datetime] = set()
    for row in records:
        start = datetime.fromisoformat(row["start_time"])
        end = datetime.fromisoformat(row["end_time"])
        if end <= start:
            continue
        duration = (end - start).total_seconds()
        rate = float(row["value"]) / duration if metric == "steps" else 0.0
        starts[start].append((end, row["stage"], rate, row["logical_id"]))
        boundaries.update((start, end))

    output = []
    active: list[tuple[datetime, str, float, str]] = []
    ordered = sorted(boundaries)
    for start, end in zip(ordered, ordered[1:], strict=False):
        active = [row for row in active if row[0] > start]
        active.extend(starts[start])
        if not active:
            continue
        seconds = (end - start).total_seconds()
        if metric == "steps":
            rates = {row[2] for row in active}
            stage = "conflict" if len(rates) > 1 else ""
            value = 0.0 if stage else seconds * next(iter(rates))
            unit = "count"
        else:
            stages = {row[1] for row in active if row[1] not in {"", "unspecified"}}
            stage = next(iter(stages)) if len(stages) == 1 else "unspecified"
            if len(stages) > 1:
                stage = "conflict"
            value = seconds
            unit = "s"
        output.append(_result(metric, _utc(start), _utc(end), value, unit, stage))
    return output


def domain_rows(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    intervals: dict[str, list[dict[str, Any]]] = defaultdict(list)
    result = []
    for row in records:
        metric = row["metric_type"]
        if metric in {"sleep", "steps"}:
            intervals[metric].append(row)
        else:
            result.append(
                _result(
                    metric,
                    row["start_time"],
                    row["end_time"],
                    float(row["value"] or 0),
                    row["unit"],
                )
            )
    for metric, group in intervals.items():
        result.extend(_intervals(metric, group))
    return sorted(result, key=lambda row: (row["metric_type"], row["start_utc"]))
