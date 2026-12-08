"""Optional application-side protection for queued mobile batch bodies."""

from base64 import b64decode, b64encode

from dataops_ai.health.contracts import HealthBatch, canonical_json
from dataops_ai.lake.encryption import configured_envelope
from dataops_ai.lake.preflight import StorageUnavailable


def protect_batch(batch: HealthBatch, payload: dict[str, object]) -> dict[str, object]:
    envelope = configured_envelope()
    if envelope is None:
        return payload
    context = f"mobile-batch/{batch.device_id}/{batch.batch_id}".encode()
    ciphertext = envelope.seal(canonical_json(payload), context)
    return {"encrypted": b64encode(ciphertext).decode("ascii")}


def read_batch(
    payload: dict[str, object], device_id: str, batch_id: str
) -> HealthBatch:
    envelope = configured_envelope()
    encrypted = payload.get("encrypted")
    if envelope is None:
        if encrypted is not None:
            raise StorageUnavailable("ENCRYPTION_KEY_UNAVAILABLE", "encryption")
        return HealthBatch.model_validate(payload)
    if encrypted is None:
        raise StorageUnavailable("ENCRYPTION_MODE_MISMATCH", "encryption")
    if not isinstance(encrypted, str):
        raise StorageUnavailable("CIPHERTEXT_INVALID", "encryption")
    try:
        ciphertext = b64decode(encrypted, validate=True)
    except ValueError:
        raise StorageUnavailable("CIPHERTEXT_INVALID", "encryption") from None
    data = envelope.open(ciphertext, f"mobile-batch/{device_id}/{batch_id}".encode())
    return HealthBatch.model_validate_json(data)
