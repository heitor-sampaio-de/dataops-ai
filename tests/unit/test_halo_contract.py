from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from dataops_ai.health.contracts import HealthBatch
from dataops_ai.lake.mobile import aggregate_mobile, rows
from dataops_ai.lake.mobile_metrics import report_time

DEVICE = "00000000-0000-4000-8000-000000000001"
START = "2026-11-01T05:30:00Z"
END = "2026-11-01T06:30:00Z"


def fixture() -> dict[str, object]:
    base = {
        "schema_version": "1.1",
        "device_id": DEVICE,
        "source_application": "synthetic.health",
        "start_time": START,
        "end_time": END,
    }
    data = [
        {
            **base,
            "record_type": "quantity",
            "record_id": f"synthetic-{metric}",
            "metric_type": metric,
            "unit": unit,
            "value": value,
        }
        for metric, unit, value in (
            ("heart_rate", "count/min", 72),
            ("oxygen_saturation", "percent", 98),
            ("body_temperature", "degC", 36.5),
            ("steps", "count", 120),
            ("hrv_rmssd", "ms", 32),
        )
    ]
    data.extend(
        {
            **base,
            "record_type": "sleep_stage",
            "record_id": f"synthetic-{stage}",
            "metric_type": "sleep",
            "stage": stage,
            "start_time": start,
            "end_time": end,
        }
        for stage, start, end in (
            ("core", START, END),
            ("rem", "2026-11-01T06:00:00Z", END),
            ("deep", END, "2026-11-01T07:00:00Z"),
            ("awake", "2026-11-01T07:00:00Z", "2026-11-01T07:15:00Z"),
        )
    )
    return {
        "schema_version": "1.1",
        "batch_id": "halo-synthetic-001",
        "device_id": DEVICE,
        "created_at": END,
        "records": data,
    }


def test_synthetic_halo_metrics_and_overlapping_intervals() -> None:
    raw = rows(HealthBatch.model_validate(fixture()))
    step = next(row for row in raw if row["metric_type"] == "steps")
    raw.append(dict(step, logical_id="duplicated-interval"))
    result = aggregate_mobile(raw)
    assert {r["metric_type"] for r in result} == {
        "heart_rate",
        "oxygen_saturation",
        "body_temperature",
        "steps",
        "hrv_rmssd",
        "sleep",
    }
    assert sum(r["value_sum"] for r in result if r["metric_type"] == "steps") == 120
    assert [
        (r["stage"], r["value_sum"]) for r in result if r["metric_type"] == "sleep"
    ] == [("core", 1800), ("conflict", 1800), ("deep", 1800), ("awake", 900)]


def test_utc_contract_and_dst_reporting() -> None:
    batch = HealthBatch.model_validate(fixture())
    assert batch.created_at == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    assert report_time(START, "America/New_York").endswith("-04:00")
    assert report_time(END, "America/New_York").endswith("-05:00")
    with pytest.raises(ValidationError):
        HealthBatch.model_validate({**fixture(), "created_at": "2026-11-01T06:30:00"})
    with pytest.raises(ValidationError):
        HealthBatch.model_validate({**fixture(), "schema_version": "1.0"})
