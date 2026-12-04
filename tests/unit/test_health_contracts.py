import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from dataops_ai.health.contracts import HealthBatch, canonical_json, payload_sha256
from dataops_ai.health.security import (
    device_token,
    matches,
    parse_device_token,
    verifier,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "health" / "quantity_v1.json"


def fixture() -> dict[str, object]:
    with FIXTURE.open(encoding="utf-8") as source:
        value: dict[str, object] = json.load(source)
    return value


def test_quantity_fixture_has_stable_canonical_encoding() -> None:
    batch = HealthBatch.model_validate(fixture())

    encoded = canonical_json(batch)

    assert b" " not in encoded
    assert json.loads(encoded) == fixture()
    assert payload_sha256(batch) == (
        "8eaa4fd7d558a83b3001d7d2d3488503ee4131704d24934e1ec072a45bca8d4c"
    )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("records", 0, "unit"), "bpm"),
        (("records", 0, "start_time"), "2026-12-02T12:00:00-03:00"),
        (("records", 0, "device_id"), "different-device"),
        (("records", 0, "source_application"), "real-source.health"),
        (("records", 0, "start_time"), 1796212800),
        (("records", 0, "metadata"), {"unapproved": "value"}),
        (("synthetic",), False),
    ],
)
def test_contract_rejects_noncanonical_input(
    path: tuple[str | int, ...], value: object
) -> None:
    payload = fixture()
    target: object = payload
    for item in path[:-1]:
        target = target[item]  # type: ignore[index]
    target[path[-1]] = value  # type: ignore[index]

    with pytest.raises(ValidationError):
        HealthBatch.model_validate(payload)


def test_device_token_verifier_round_trip() -> None:
    device_id = uuid4()
    token = device_token(device_id)
    digest = verifier(token, "correct horse battery staple pepper")

    assert parse_device_token(token) is not None
    assert parse_device_token(token).device_id == device_id  # type: ignore[union-attr]
    assert matches(token, digest, "correct horse battery staple pepper")
    assert not matches(token + "x", digest, "correct horse battery staple pepper")


def test_batch_rejects_duplicate_record_identity() -> None:
    payload = fixture()
    records = payload["records"]
    assert isinstance(records, list)
    records.append(dict(records[0]))

    with pytest.raises(ValidationError, match="unique"):
        HealthBatch.model_validate(payload)


def test_batch_timestamps_are_utc() -> None:
    batch = HealthBatch.model_validate(fixture())
    assert batch.created_at == datetime(2026, 12, 2, 12, tzinfo=UTC)
