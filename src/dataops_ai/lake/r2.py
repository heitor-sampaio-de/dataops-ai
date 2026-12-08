"""Explicit Cloudflare R2 transport for sandbox synthetic Parquet."""

import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Any

from pydantic import BaseModel, SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Engine

from dataops_ai.config.settings import Settings
from dataops_ai.lake.encryption import keychain_password
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.storage import S3ObjectStore
from dataops_ai.resilience import StateUnavailable, read_state, transition

LAYERS = frozenset({"bronze", "silver", "gold", "quarantine"})


class R2Config(BaseModel):
    endpoint: str
    bucket: str
    region: str
    access: SecretStr
    secret: SecretStr

    @classmethod
    def load(cls, path: Path = Path(".env.r2")) -> "R2Config":
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor) as file:
                info = os.fstat(file.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_uid != os.getuid()
                    or info.st_size > 4096
                ):
                    raise ValueError("R2 credentials require an owner-only file.")
                values: dict[str, str] = {}
                for line in file:
                    key, separator, value = line.rstrip("\n").partition("=")
                    if not separator or key in values:
                        raise ValueError("Invalid R2 configuration file.")
                    values[key] = value
        except OSError as exc:
            raise ValueError("R2 configuration is unreadable.") from exc
        return cls.from_values(values)

    @classmethod
    def load_keychain(cls, account: str) -> "R2Config":
        import json

        try:
            values = json.loads(keychain_password("DataOps AI R2", account))
            if not isinstance(values, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in values.items()
            ):
                raise ValueError
            return cls.from_values(values)
        except ValueError:
            raise StorageUnavailable("R2_CONFIGURATION_INVALID", "r2") from None

    @classmethod
    def from_values(cls, values: dict[str, str]) -> "R2Config":
        endpoint = values.get("R2_ENDPOINT_URL") or ""
        bucket = values.get("R2_BUCKET") or ""
        region = values.get("R2_REGION") or ""
        access = values.get("R2_ACCESS_KEY_ID") or ""
        secret = values.get("R2_SECRET_ACCESS_KEY") or ""
        if (
            not re.fullmatch(
                r"https://[a-f0-9]{32}\.r2\.cloudflarestorage\.com", endpoint
            )
            or bucket != "dataops-ai-sandbox"
            or region != "auto"
            or not all(
                re.fullmatch(r"[A-Za-z0-9_-]{16,128}", v) for v in (access, secret)
            )
        ):
            raise ValueError("Missing credentials or invalid R2 sandbox configuration.")
        return cls(
            endpoint=endpoint,
            bucket=bucket,
            region=region,
            access=SecretStr(access),
            secret=SecretStr(secret),
        )

    def client(self, *, anonymous: bool = False) -> Any:
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config

        return boto3.session.Session().client(
            "s3",
            endpoint_url=self.endpoint,
            region_name=self.region,
            verify=True,
            aws_access_key_id=self.access.get_secret_value(),
            aws_secret_access_key=self.secret.get_secret_value(),
            config=Config(
                signature_version=UNSIGNED if anonymous else "s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=4,
                read_timeout=10,
                max_pool_connections=4,
                retries={"total_max_attempts": 1},
                proxies={},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )


class R2ObjectStore(S3ObjectStore):
    provider = "r2"
    code_prefix = "R2"

    def __init__(self, config: R2Config, client: Any, namespace: str, state: Path):
        super().__init__(client)
        if not re.fullmatch(r"qualification/[a-z0-9-]{8,64}", namespace):
            raise ValueError("An isolated R2 qualification namespace is required.")
        self.config = config
        self.bucket = config.bucket
        self.namespace = namespace
        self.state = state

    def location(self, layer: str, key: str) -> dict[str, str]:
        if (
            layer not in LAYERS
            or not re.fullmatch(r"[a-zA-Z0-9/_-]+\.parquet", key)
            or any(part in ("", ".", "..") for part in key.split("/"))
        ):
            raise ValueError("Invalid synthetic object location.")
        return {"Bucket": self.config.bucket, "Key": f"{self.namespace}/{layer}/{key}"}

    @contextmanager
    def operation(self) -> Iterator[None]:
        from botocore.exceptions import ClientError, ConnectionError, HTTPClientError

        try:
            state = read_state(self.state)
        except (StateUnavailable, OSError):
            raise StorageUnavailable(
                f"{self.code_prefix}_CIRCUIT_OPEN", self.provider
            ) from None
        if state.maintenance or state.circuit not in ("HEALTHY", "SUSPECT"):
            raise StorageUnavailable(f"{self.code_prefix}_CIRCUIT_OPEN", self.provider)
        try:
            yield
        except (ConnectionError, HTTPClientError):
            transition(
                "fault",
                "storage_incident",
                self.state,
                f"{self.code_prefix}_UNAVAILABLE",
            )
            raise StorageUnavailable(
                f"{self.code_prefix}_UNAVAILABLE", self.provider
            ) from None
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            if status == 429 or status >= 500:
                transition(
                    "fault",
                    "storage_incident",
                    self.state,
                    f"{self.code_prefix}_UNAVAILABLE",
                )
                raise StorageUnavailable(
                    f"{self.code_prefix}_UNAVAILABLE", self.provider
                ) from None
            # Authorization, bucket and configuration failures are not transient.
            if status in (401, 403) or (
                status == 404 and exc.operation_name == "HeadBucket"
            ):
                transition(
                    "fault",
                    "storage_incident",
                    self.state,
                    f"{self.code_prefix}_ACCESS_DENIED",
                )
                raise StorageUnavailable(
                    f"{self.code_prefix}_ACCESS_DENIED", self.provider
                ) from None
            raise StorageUnavailable(
                f"{self.code_prefix}_OBJECT_UNAVAILABLE", self.provider
            ) from None

    def probe(self) -> None:
        self.client.head_bucket(Bucket=self.bucket)

    def guard(self) -> None:
        with self.operation():
            before = read_state(self.state)
            self.probe()
        if before.circuit == "SUSPECT" and before.history:
            transition(
                "probe_ok",
                "storage_incident",
                self.state,
                f"{self.code_prefix}_UNAVAILABLE",
                observed_at=before.history[-1].timestamp,
            )
        with self.operation():
            pass

    def recover(self) -> None:
        attempt = transition("recovering", "recovery_validation", self.state)
        try:
            self.probe()
        except Exception:
            transition(
                "fault",
                "recovery_validation",
                self.state,
                f"{self.code_prefix}_UNAVAILABLE",
            )
            raise StorageUnavailable(
                f"{self.code_prefix}_UNAVAILABLE", self.provider
            ) from None
        transition(
            "reopen",
            "recovery_validation",
            self.state,
            observed_at=attempt.history[-1].timestamp,
        )

    def put(self, bucket: str, key: str, data: bytes) -> None:
        digest = sha256(data).hexdigest()
        if not key.endswith(f"/{digest}.parquet"):
            raise ValueError("Object key does not match the payload digest.")
        with self.operation():
            self.client.put_object(
                **self.location(bucket, key),
                Body=data,
                StorageClass="STANDARD",
                ContentType="application/vnd.apache.parquet",
                Metadata={"sha256": digest},
            )

    def get(self, bucket: str, key: str) -> bytes:
        location = self.location(bucket, key)
        with self.operation():
            return self._download(location["Bucket"], location["Key"])


def qualification_state(settings: Settings) -> Path:
    try:
        maintenance = read_state().maintenance
    except StateUnavailable:
        raise StorageUnavailable("MAINTENANCE_ACTIVE", "r2") from None
    if maintenance:
        raise StorageUnavailable("MAINTENANCE_ACTIVE", "r2")
    if (
        not settings.lake_enabled
        or (settings.health_ingestion_enabled and not settings.health_synthetic_only)
        or settings.db_host != "127.0.0.1"
        or settings.db_port == 5432
        or settings.db_name != "dataops_r2_qualification"
    ):
        raise StorageUnavailable("R2_QUALIFICATION_ONLY", "r2")
    state = Path(os.environ.get("DATAOPS_R2_STATE_DIR", ""))
    if (
        not state.is_absolute()
        or state.resolve() != state
        or not state.parent.is_dir()
        or state.parent.stat().st_dev != Path.home().stat().st_dev
    ):
        raise StorageUnavailable("R2_CONFIGURATION_INVALID", "r2")
    return state


def bind_catalog(
    engine: Engine, namespace: str, *, database: str = "dataops_r2_qualification"
) -> None:
    """Prevent an existing disposable catalog from switching provider or prefix."""
    with engine.begin() as conn:
        if conn.scalar(text("SELECT current_database()")) != database:
            raise ValueError(
                "Cloud storage requires its designated disposable catalog."
            )
        conn.execute(text("SELECT pg_advisory_xact_lock(66006001)"))
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS r2_qualification_binding ("
                "id integer PRIMARY KEY CHECK (id = 1), namespace text NOT NULL)"
            )
        )
        existing = conn.scalar(
            text("SELECT namespace FROM r2_qualification_binding WHERE id=1")
        )
        if existing is None:
            if conn.scalar(text("SELECT EXISTS (SELECT 1 FROM lake_datasets)")):
                raise ValueError("Cannot attach R2 to a populated unbound catalog.")
            conn.execute(
                text("INSERT INTO r2_qualification_binding VALUES (1,:namespace)"),
                {"namespace": namespace},
            )
        elif existing != namespace:
            raise ValueError(
                "The disposable catalog is bound to a different namespace."
            )


def configured_store(settings: Settings) -> R2ObjectStore:
    state = qualification_state(settings)
    try:
        account = os.environ.get("DATAOPS_R2_KEYCHAIN_ACCOUNT")
        config = R2Config.load_keychain(account) if account else R2Config.load()
        if (
            os.environ.get("DATAOPS_LAKE_ENCRYPTION_KEY_VERSION") is not None
            and not account
        ):
            raise ValueError(
                "Encrypted R2 qualification requires Keychain credentials."
            )
        return R2ObjectStore(
            config, config.client(), os.environ.get("DATAOPS_R2_NAMESPACE", ""), state
        )
    except ValueError:
        raise StorageUnavailable("R2_CONFIGURATION_INVALID", "r2") from None
