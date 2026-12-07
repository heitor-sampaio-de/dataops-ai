from uuid import uuid4

import pytest

from dataops_ai.lake.rca import report
from dataops_ai.lake.synthetic import KINDS, samples
from dataops_ai.lake.tools import LakeEvidence
from dataops_ai.memory.signature import fingerprints


def test_synthetic_adapter_is_incremental_and_reproducible() -> None:
    batch = list(samples(0, 100))
    assert batch == list(samples(0, 47)) + list(samples(47, 100))
    assert len({record["record_id"] for record in batch}) == 100
    assert {record["kind"] for record in batch} == set(KINDS)
    with pytest.raises(ValueError):
        list(samples(0, 1_000_001))


def test_storage_failure_memory_fingerprints_run_without_sensitive_payload() -> None:
    run = str(uuid4())
    observed = LakeEvidence(
        storage="ok",
        status="blocked",
        run_id=run,
        failure_code="volume_unavailable",
    )
    result = report("personal_health_ingestion", uuid4(), observed)
    assert result.root_cause == "STORAGE_VOLUME_MISSING"
    grouped = fingerprints(result, "synthetic")
    assert len(grouped) == 1
    assert grouped[0].category == "STORAGE_VOLUME_MISSING"
    retried = report("personal_health_ingestion", uuid4(), observed)
    assert fingerprints(retried, "synthetic") == grouped
    observed.status = "published"
    healthy = report("personal_health_ingestion", uuid4(), observed)
    assert healthy.root_cause is None
    assert fingerprints(healthy, "synthetic") == []
