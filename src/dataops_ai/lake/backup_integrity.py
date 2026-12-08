"""Authenticated inventories for bounded backup rehearsals."""

from hashlib import sha256
from hmac import compare_digest

from pydantic import BaseModel, Field

from dataops_ai.lake.encryption import Envelope
from dataops_ai.lake.preflight import StorageUnavailable


class BackupInventory(BaseModel, extra="forbid"):
    objects: dict[str, str] = Field(min_length=1, max_length=1024)


def seal_inventory(
    envelope: Envelope, snapshot: str, objects: dict[str, bytes]
) -> bytes:
    inventory = BackupInventory(
        objects={name: sha256(payload).hexdigest() for name, payload in objects.items()}
    )
    return envelope.seal(
        inventory.model_dump_json().encode(), f"backup/{snapshot}".encode()
    )


def verify_inventory(
    envelope: Envelope, snapshot: str, manifest: bytes, restored: dict[str, bytes]
) -> None:
    inventory = BackupInventory.model_validate_json(
        envelope.open(manifest, f"backup/{snapshot}".encode())
    )
    if set(inventory.objects) != set(restored) or any(
        not compare_digest(digest, sha256(restored[name]).hexdigest())
        for name, digest in inventory.objects.items()
    ):
        raise StorageUnavailable("BACKUP_INTEGRITY_MISMATCH", "backup")
