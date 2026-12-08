"""Bounded AES-256-GCM envelopes for lake objects and backup manifests."""

import os
import struct
import subprocess
from base64 import b64decode
from collections.abc import Callable

from dataops_ai.lake.preflight import StorageUnavailable

FORMAT = b"DOPS1"
HEADER = struct.Struct(">5sI")
NONCE_SIZE = 12
TAG_SIZE = 16
KEY_SIZE = 32
WRAPPED_SIZE = KEY_SIZE + TAG_SIZE
MAX_OBJECT = 63 * 1024 * 1024


def keychain_password(service: str, account: str) -> bytes:
    try:
        return subprocess.run(
            [
                "/usr/bin/security",
                "find-generic-password",
                "-s",
                service,
                "-a",
                account,
                "-w",
            ],
            capture_output=True,
            check=True,
            timeout=3,
        ).stdout.rstrip(b"\r\n")
    except (OSError, subprocess.SubprocessError):
        raise StorageUnavailable("ENCRYPTION_KEY_UNAVAILABLE", "encryption") from None


def dataset_key(version: int) -> bytes:
    try:
        return b64decode(
            keychain_password("DataOps AI Lake Encryption", f"v{version}"),
            validate=True,
        )
    except ValueError:
        raise StorageUnavailable("ENCRYPTION_KEY_UNAVAILABLE", "encryption") from None


class Envelope:
    def __init__(self, active_version: int, resolve_key: Callable[[int], bytes]):
        if not 0 < active_version <= 2**32 - 1:
            raise ValueError("Invalid encryption key version.")
        self.active_version = active_version
        self.resolve_key = resolve_key

    def _key(self, version: int) -> bytes:
        try:
            key = self.resolve_key(version)
        except KeyError:
            raise StorageUnavailable(
                "ENCRYPTION_KEY_UNAVAILABLE", "encryption"
            ) from None
        if len(key) != KEY_SIZE:
            raise StorageUnavailable("ENCRYPTION_KEY_UNAVAILABLE", "encryption")
        return key

    def seal(self, data: bytes, context: bytes) -> bytes:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        if len(data) > MAX_OBJECT:
            raise ValueError("Encryption object budget exceeded.")
        header = HEADER.pack(FORMAT, self.active_version)
        wrapped_nonce = os.urandom(NONCE_SIZE)
        data_nonce = os.urandom(NONCE_SIZE)
        data_key = AESGCM.generate_key(bit_length=256)
        aad = header + context
        wrapped = AESGCM(self._key(self.active_version)).encrypt(
            wrapped_nonce, data_key, b"key" + aad
        )
        ciphertext = AESGCM(data_key).encrypt(data_nonce, data, b"data" + aad)
        return header + wrapped_nonce + wrapped + data_nonce + ciphertext

    def open(self, encoded: bytes, context: bytes) -> bytes:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        header_end = HEADER.size
        wrap_nonce_end = header_end + NONCE_SIZE
        wrapped_end = wrap_nonce_end + WRAPPED_SIZE
        data_nonce_end = wrapped_end + NONCE_SIZE
        if (
            not data_nonce_end + TAG_SIZE
            <= len(encoded)
            <= MAX_OBJECT + data_nonce_end + TAG_SIZE
        ):
            raise StorageUnavailable("CIPHERTEXT_INVALID", "encryption")
        header = encoded[:header_end]
        magic, version = HEADER.unpack(header)
        if magic != FORMAT or version == 0:
            raise StorageUnavailable("CIPHERTEXT_INVALID", "encryption")
        aad = header + context
        try:
            data_key = AESGCM(self._key(version)).decrypt(
                encoded[header_end:wrap_nonce_end],
                encoded[wrap_nonce_end:wrapped_end],
                b"key" + aad,
            )
            return AESGCM(data_key).decrypt(
                encoded[wrapped_end:data_nonce_end],
                encoded[data_nonce_end:],
                b"data" + aad,
            )
        except InvalidTag:
            raise StorageUnavailable("CIPHERTEXT_INVALID", "encryption") from None


def configured_envelope() -> Envelope | None:
    version = os.environ.get("DATAOPS_LAKE_ENCRYPTION_KEY_VERSION")
    if version is None:
        return None
    try:
        return Envelope(int(version), dataset_key)
    except ValueError:
        raise StorageUnavailable("ENCRYPTION_KEY_UNAVAILABLE", "encryption") from None
