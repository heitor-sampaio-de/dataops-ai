from pathlib import Path
from uuid import uuid4

import pytest

from dataops_ai.health.contracts import HealthBatch
from dataops_ai.health.payload import protect_batch, read_batch
from dataops_ai.lake import encryption
from dataops_ai.lake.backup_integrity import seal_inventory, verify_inventory
from dataops_ai.lake.encryption import HEADER, Envelope
from dataops_ai.lake.pipeline import parquet
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.rca import report
from dataops_ai.lake.tools import LakeEvidence
from dataops_ai.memory.signature import fingerprints


def test_envelope_rotation_context_and_tamper() -> None:
    keys = {1: b"a" * 32, 2: b"b" * 32}
    v1 = Envelope(1, keys.__getitem__)
    v2 = Envelope(2, keys.__getitem__)
    old = v1.seal(b"synthetic", b"bronze")
    new = v2.seal(b"synthetic", b"bronze")
    assert HEADER.unpack_from(new)[1] == 2
    assert v2.open(old, b"bronze") == v2.open(new, b"bronze") == b"synthetic"
    assert v2.seal(b"synthetic", b"bronze") != new
    for payload, context in [
        (new[:-1] + bytes([new[-1] ^ 1]), b"bronze"),
        (new, b"silver"),
        (new[:20], b"bronze"),
    ]:
        with pytest.raises(StorageUnavailable, match="CIPHERTEXT_INVALID"):
            v2.open(payload, context)
    keys.pop(1)
    with pytest.raises(StorageUnavailable, match="ENCRYPTION_KEY_UNAVAILABLE"):
        v2.open(old, b"bronze")


def test_encrypted_batch_and_context(monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = Path("tests/fixtures/health/halo_v11.json")
    batch = HealthBatch.model_validate_json(fixture.read_bytes())
    monkeypatch.setenv("DATAOPS_LAKE_ENCRYPTION_KEY_VERSION", "1")
    monkeypatch.setattr(encryption, "dataset_key", lambda _: b"a" * 32)
    payload = batch.model_dump(mode="json", exclude_none=True)
    encrypted = protect_batch(batch, payload)
    assert set(encrypted) == {"encrypted"}
    assert read_batch(encrypted, batch.device_id, batch.batch_id) == batch
    with pytest.raises(StorageUnavailable, match="CIPHERTEXT_INVALID"):
        read_batch(encrypted, batch.device_id, "another-batch")
    with pytest.raises(StorageUnavailable, match="ENCRYPTION_MODE_MISMATCH"):
        read_batch(payload, batch.device_id, batch.batch_id)
    monkeypatch.delenv("DATAOPS_LAKE_ENCRYPTION_KEY_VERSION")
    with pytest.raises(StorageUnavailable, match="ENCRYPTION_KEY_UNAVAILABLE"):
        read_batch(encrypted, batch.device_id, batch.batch_id)


def test_authenticated_backup_inventory_and_memory_only_query(tmp_path: Path) -> None:
    duckdb = pytest.importorskip("duckdb")
    arrow = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    dataset = Envelope(1, lambda _: b"a" * 32)
    backup = Envelope(1, lambda _: b"b" * 32)
    raw = parquet([{"count": 17}, {"count": 25}], {"count": "int64"})
    ciphertext = dataset.seal(raw, b"gold/synthetic")
    restored = {"synthetic.parquet": ciphertext, "catalog.sql": b"synthetic fixture"}
    manifest = seal_inventory(backup, "demo", restored)
    assert b"synthetic.parquet" not in manifest and b"PAR1" not in ciphertext[:8]
    verify_inventory(backup, "demo", manifest, restored)
    with pytest.raises(StorageUnavailable, match="BACKUP_INTEGRITY_MISMATCH"):
        verify_inventory(backup, "demo", manifest, {"catalog.sql": b"changed"})
    with pytest.raises(StorageUnavailable, match="CIPHERTEXT_INVALID"):
        verify_inventory(dataset, "demo", manifest, restored)
    table = pq.read_table(
        arrow.BufferReader(dataset.open(ciphertext, b"gold/synthetic"))
    )
    with duckdb.connect(
        config={"enable_external_access": "false", "max_temp_directory_size": "0B"}
    ) as conn:
        conn.register("verified", table)
        assert conn.execute("SELECT sum(count) FROM verified").fetchone() == (42,)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "failure", ["CIPHERTEXT_INVALID", "ENCRYPTION_KEY_UNAVAILABLE"]
)
def test_crypto_failures_have_sanitized_rca_fingerprints(failure: str) -> None:
    def fingerprint() -> str:
        result = report(
            "mobile_health_gold",
            uuid4(),
            LakeEvidence(
                storage="ok",
                status="blocked",
                failure_code=failure,
                run_id=str(uuid4()),
            ),
        )
        assert result.root_cause == failure
        [key] = fingerprints(result, "isolated")
        return key.exact

    assert fingerprint() == fingerprint()
