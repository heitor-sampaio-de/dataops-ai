"""KMS-backed bootstrap for authenticated synthetic recovery inventories."""

from base64 import b64decode, b64encode
from collections.abc import Mapping
from json import dumps, loads
from os import urandom
from typing import Any

from dataops_ai.lake.preflight import StorageUnavailable

_CONTEXT = {
    "Project": "DataOpsAI",
    "Workload": "DisasterRecovery",
    "Purpose": "ApplicationKeyWrapping",
    "Environment": "synthetic",
}
_MAX_INVENTORY = 4 * 1024 * 1024


class RecoveryKeys:
    def __init__(self, client: Any, key_arn: str):
        self.client = client
        self.key_arn = key_arn

    def wrap(self, material: bytes) -> bytes:
        from botocore.exceptions import BotoCoreError, ClientError

        if len(material) != 32:
            raise ValueError("Expected an AES-256 key.")
        try:
            response = self.client.encrypt(
                KeyId=self.key_arn, Plaintext=material, EncryptionContext=dict(_CONTEXT)
            )
        except (BotoCoreError, ClientError):
            raise StorageUnavailable("RECOVERY_KEY_WRAP_FAILED", "kms") from None
        return bytes(response["CiphertextBlob"])

    def recover(self, wrapped: bytes) -> bytes:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            response = self.client.decrypt(
                KeyId=self.key_arn,
                CiphertextBlob=wrapped,
                EncryptionContext=dict(_CONTEXT),
            )
        except (BotoCoreError, ClientError):
            raise StorageUnavailable("RECOVERY_KEY_UNAVAILABLE", "kms") from None
        key = bytes(response["Plaintext"])
        if len(key) != 32:
            raise StorageUnavailable("RECOVERY_KEY_UNAVAILABLE", "kms")
        return key

    def seal_inventory(
        self,
        object_key: str,
        inventory: Mapping[str, object],
        versions: Mapping[int, bytes],
    ) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if any(not 0 < version < 2**32 for version in versions):
            raise ValueError("Invalid application key version.")
        wrapped_versions = {
            str(version): b64encode(self.wrap(key)).decode("ascii")
            for version, key in sorted(versions.items())
        }
        plaintext = dumps(
            {"inventory": dict(inventory), "keys": wrapped_versions},
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        ).encode()
        if len(plaintext) > _MAX_INVENTORY:
            raise ValueError("Recovery inventory exceeds the size limit.")
        root = AESGCM.generate_key(bit_length=256)
        bootstrap = self.wrap(root)
        nonce = urandom(12)
        ciphertext = AESGCM(root).encrypt(
            nonce, plaintext, self._aad(object_key, bootstrap)
        )
        return dumps(
            {
                "format": "dataops-recovery-v1",
                "bootstrap": b64encode(bootstrap).decode("ascii"),
                "nonce": b64encode(nonce).decode("ascii"),
                "ciphertext": b64encode(ciphertext).decode("ascii"),
            },
            separators=(",", ":"),
        ).encode()

    def open_inventory(
        self, object_key: str, encoded: bytes
    ) -> tuple[dict[str, Any], dict[int, bytes]]:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(encoded) > 2 * _MAX_INVENTORY:
            raise StorageUnavailable("RECOVERY_INVENTORY_INVALID", "encryption")
        try:
            parts = loads(encoded)
            if parts["format"] != "dataops-recovery-v1":
                raise ValueError
            bootstrap = b64decode(parts["bootstrap"], validate=True)
            nonce = b64decode(parts["nonce"], validate=True)
            if len(nonce) != 12 or not 0 < len(bootstrap) <= 6144:
                raise ValueError
            root = self.recover(bootstrap)
            opened = loads(
                AESGCM(root).decrypt(
                    nonce,
                    b64decode(parts["ciphertext"], validate=True),
                    self._aad(object_key, bootstrap),
                )
            )
            inventory = opened["inventory"]
            if not isinstance(inventory, dict) or not isinstance(opened["keys"], dict):
                raise ValueError
            keys = {
                int(version): self.recover(b64decode(wrapped, validate=True))
                for version, wrapped in opened["keys"].items()
            }
        except (ValueError, KeyError, TypeError, InvalidTag):
            raise StorageUnavailable(
                "RECOVERY_INVENTORY_INVALID", "encryption"
            ) from None
        return inventory, keys

    def _aad(self, object_key: str, bootstrap: bytes) -> bytes:
        return (
            f"dataops-recovery-v1\0{self.key_arn}\0{object_key}\0".encode() + bootstrap
        )
