"""Isolated backup publication under the dedicated S3 writer role."""

import asyncio
import fcntl
import json
import os
import re
import subprocess
from base64 import b64decode, b64encode
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Connection

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import HealthBatchRecord
from dataops_ai.db.session import create_engine as async_engine
from dataops_ai.investigations.store import InvestigationStore
from dataops_ai.lake.aws_primary import DATABASE
from dataops_ai.lake.aws_primary import configured_store as aws_store
from dataops_ai.lake.catalog import manifests
from dataops_ai.lake.encryption import FORMAT, HEADER, Envelope, dataset_key
from dataops_ai.lake.mobile_worker import _store
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import R2ObjectStore, configured_store
from dataops_ai.lake.rca import report
from dataops_ai.lake.recovery_keys import RecoveryKeys
from dataops_ai.lake.storage import ObjectStore
from dataops_ai.lake.tools import LakeEvidence
from dataops_ai.resilience import read_state, transition, validate_owner

BUCKET = "dataops-ai-dr-053598201002-us-east-1"
KEY = "arn:aws:kms:us-east-1:053598201002:key/d3858849-7d37-499e-875d-7f06e1686fc4"
REGION = "us-east-1"
ROLE = "arn:aws:sts::053598201002:assumed-role/dataops-ai-disaster-recovery-writer/"
CHUNK = 4 * 1024 * 1024
BYTE_LIMIT = 256 * 1024 * 1024
OBJECT_LIMIT = 1024
MAX_SINGLE_PUT = 64 * 1024 * 1024
DAG: Final = "dataops_independent_backup"
ARTIFACT_KEY = 2**32 - 1


@contextmanager
def local_lease(root: Path) -> Iterator[None]:
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise ValueError("An existing private internal backup directory is required.")
    if root.stat().st_dev != Path.home().stat().st_dev:
        raise ValueError("Backup control state must reside on internal storage.")
    validate_owner(root.lstat(), directory=True)
    descriptor = os.open(
        root / "backup.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "rb") as file:
        validate_owner(os.fstat(file.fileno()))
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StorageUnavailable("BACKUP_CONCURRENT_RUN", "backup") from None
        yield


def _journal(root: Path, name: str) -> dict[str, Any] | None:
    try:
        descriptor = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as file:
        validate_owner(os.fstat(file.fileno()))
        value = json.loads(file.read(8 * 1024 * 1024))
    if not isinstance(value, dict):
        raise ValueError("Invalid backup receipt.")
    return value


def _commit_receipt(root: Path, name: str, value: dict[str, Any]) -> None:
    partial = root / (uuid4().hex + ".partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        partial.replace(root / name)
    finally:
        partial.unlink(missing_ok=True)


def database_dump(settings: Settings, exported: str) -> Iterator[bytes]:
    argv = [
        os.environ.get("DATAOPS_BACKUP_PG_DUMP", "pg_dump"),
        "--format=custom",
        "--compress=3",
        "--no-owner",
        "--no-acl",
        "--snapshot",
        exported,
        "--host",
        settings.db_host,
        "--port",
        str(settings.db_port),
        "--username",
        settings.db_user,
        "--dbname",
        settings.db_name,
    ]
    env = {**os.environ, "PGPASSWORD": settings.db_password.get_secret_value()}
    with subprocess.Popen(
        argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as proc:
        try:
            assert proc.stdout is not None
            while data := proc.stdout.read(CHUNK):
                yield data
            if proc.wait(timeout=10):
                raise StorageUnavailable("BACKUP_DATABASE_DUMP_FAILED", "backup")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)


class Destination:
    def __init__(
        self,
        s3: Any,
        keys: RecoveryKeys,
        state: Path,
        *,
        reconcile: Callable[[str, str], dict[str, Any]] | None = None,
    ):
        self.s3 = s3
        self.keys = keys
        self.state = state
        self.reconcile = reconcile
        self.bytes_written = 0
        self.object_count = 0

    def put(self, path: str, content: bytes) -> dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError

        state = read_state(self.state)
        if state.maintenance or state.circuit not in ("HEALTHY", "SUSPECT"):
            raise StorageUnavailable("BACKUP_DESTINATION_CIRCUIT_OPEN", "backup")
        if (
            len(content) > MAX_SINGLE_PUT
            or self.bytes_written + len(content) > BYTE_LIMIT
            or self.object_count >= OBJECT_LIMIT
        ):
            raise StorageUnavailable("BACKUP_RESOURCE_LIMIT", "backup")
        digest = sha256(content)
        retained_floor = datetime.now(UTC) + timedelta(days=30)
        try:
            result = self.s3.put_object(
                Bucket=BUCKET,
                Key=path,
                Body=content,
                IfNoneMatch="*",
                ChecksumAlgorithm="SHA256",
                ChecksumSHA256=b64encode(digest.digest()).decode(),
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=KEY,
            )
        except (ClientError, BotoCoreError) as exc:
            response = getattr(exc, "response", None) or {}
            status = response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            error_code = response.get("Error", {}).get("Code")
            if status == 412:
                if self.reconcile is None:
                    raise StorageUnavailable(
                        "BACKUP_RECEIPT_REQUIRED", "backup"
                    ) from None
                original = self.reconcile(path, digest.hexdigest())
                if (
                    original.get("key") != path
                    or not original.get("version")
                    or original.get("sha256") != digest.hexdigest()
                    or original.get("bytes") != len(content)
                ):
                    raise StorageUnavailable(
                        "BACKUP_RECEIPT_INVALID", "backup"
                    ) from None
                return original
            code = (
                "BACKUP_DESTINATION_DENIED"
                if status in (401, 403)
                or error_code in {"ExpiredToken", "InvalidToken", "InvalidAccessKeyId"}
                else "BACKUP_DESTINATION_UNAVAILABLE"
            )
            transition("fault", "storage_incident", self.state, code)
            raise StorageUnavailable(code, "backup") from None
        if state.circuit == "SUSPECT" and state.history:
            transition(
                "probe_ok",
                "storage_incident",
                self.state,
                "BACKUP_DESTINATION_UNAVAILABLE",
                observed_at=state.history[-1].timestamp,
            )
        version = result.get("VersionId")
        if (
            not version
            or result.get("ChecksumSHA256") != b64encode(digest.digest()).decode()
        ):
            raise StorageUnavailable("BACKUP_RECEIPT_INVALID", "backup")
        self.bytes_written += len(content)
        self.object_count += 1
        return {
            "key": path,
            "version": version,
            "sha256": digest.hexdigest(),
            "bytes": len(content),
            "retention_floor": retained_floor.isoformat(),
        }


def _connection_metadata(conn: Connection) -> tuple[str, str, list[dict[str, Any]]]:
    conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    exported: str = conn.execute(text("SELECT pg_export_snapshot()")).scalar_one()
    version: str = conn.execute(
        text("SELECT version_num FROM alembic_version")
    ).scalar_one()
    result = []
    for row in conn.execute(
        select(manifests).order_by(manifests.c.dataset, manifests.c.cursor)
    ).mappings():
        result.extend(row["objects"])
    return exported, version, result


def backup(
    settings: Settings, run_id: str, mode: str, root: Path, dest: Destination
) -> dict[str, Any]:
    if (
        settings.db_host != "127.0.0.1"
        or settings.db_port < 1024
        or settings.db_port == 5432
        or settings.db_name
        not in {"dataops_backup_qualification", "dataops_r2_qualification", DATABASE}
        or not settings.lake_enabled
        or not settings.health_synthetic_only
    ):
        raise ValueError("Backup requires a designated disposable loopback database.")
    provider = os.environ.get("DATAOPS_LAKE_BACKEND")
    if provider not in {"rustfs", "r2", "aws"} or mode not in {"full", "incremental"}:
        raise ValueError("Choose an explicit provider and backup mode.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", run_id):
        raise ValueError("Invalid synthetic run identifier.")
    namespace = os.environ.get("DATAOPS_BACKUP_NAMESPACE", "")
    if not re.fullmatch(r"[0-9a-f]{32}", namespace):
        raise ValueError("A unique synthetic backup namespace is required.")
    identifier = sha256(f"{namespace}/{provider}/{run_id}".encode()).hexdigest()
    root_key = f"snapshots/backup/{identifier}"
    source = f"{namespace}/{provider}/{settings.db_name}"
    with local_lease(root):
        if latest := _journal(root, f"{identifier}.json"):
            if latest["source"] != source or latest["mode"] != mode:
                raise ValueError("Run identifier already bound to different settings.")
            return dict(latest["receipt"])
        previous = _journal(root, "latest.json") if mode == "incremental" else None
        if mode == "incremental" and (not previous or previous["source"] != source):
            raise ValueError("A verified local full-backup receipt is required.")
        history = previous["objects"] if previous else {}
        if provider == "aws":
            primary = aws_store(settings, "backupsource")
            store: ObjectStore = primary
            source_guard = primary.guard
        else:
            store = configured_store(settings) if provider == "r2" else _store("backup")

            def source_guard() -> None:
                require_storage(settings)

        source_guard()
        engine = create_engine(settings.database_url, hide_parameters=True)
        active_key = os.urandom(32)
        artifact_cipher = Envelope(1, lambda _: active_key)
        versions: dict[int, bytes] = {}

        def register_key(payload: bytes) -> None:
            if payload.startswith(FORMAT):
                version = HEADER.unpack_from(payload)[1]
                if version == ARTIFACT_KEY:
                    raise StorageUnavailable("BACKUP_SOURCE_INVALID", "backup")
                if version not in versions:
                    versions[version] = dataset_key(version)

        objects: dict[str, Any] = {}
        try:
            with engine.begin() as conn:
                exported, schema, committed = _connection_metadata(conn)
                with conn.execution_options(yield_per=32).execute(
                    select(HealthBatchRecord.payload)
                ) as batches:
                    for body in batches.scalars():
                        encrypted = body.get("encrypted")
                        if isinstance(encrypted, str):
                            register_key(b64decode(encrypted, validate=True))
                        elif "encrypted" in body:
                            raise StorageUnavailable("BACKUP_SOURCE_INVALID", "backup")
                for obj in committed:
                    layer, key = obj["bucket"], obj["key"]
                    if (
                        layer not in {"bronze", "silver", "gold", "quarantine"}
                        or obj.get("storage_provider", "rustfs") != provider
                        or (
                            isinstance(store, R2ObjectStore)
                            and obj.get("storage_namespace") != store.namespace
                        )
                    ):
                        raise StorageUnavailable("BACKUP_SOURCE_INVALID", "backup")
                    ident = sha256(f"{layer}/{key}".encode()).hexdigest()
                    if ident in objects:
                        continue
                    source_guard()
                    payload = store.get(layer, key)
                    if sha256(payload).hexdigest() != obj["sha256"]:
                        raise StorageUnavailable(
                            "BACKUP_SOURCE_CHECKSUM_INVALID", "backup"
                        )
                    register_key(payload)
                    retained = (
                        history.get(ident, {}).get("receipt", {}).get("retention_floor")
                    )
                    if retained and datetime.fromisoformat(retained) > datetime.now(
                        UTC
                    ) + timedelta(days=1):
                        objects[ident] = history[ident]
                    else:
                        path = f"{root_key}/objects/{ident}"
                        receipt = dest.put(
                            path, artifact_cipher.seal(payload, path.encode())
                        )
                        objects[ident] = {
                            "receipt": receipt,
                            "layer": layer,
                            "original_key": key,
                            "source_sha256": obj["sha256"],
                            "artifact_key_owner": identifier,
                        }
                parts: list[dict[str, Any]] = []
                for data in database_dump(settings, exported):
                    path = f"{root_key}/database/{len(parts):06d}"
                    parts.append(
                        dest.put(path, artifact_cipher.seal(data, path.encode()))
                    )
                if not parts:
                    raise StorageUnavailable("BACKUP_DATABASE_DUMP_FAILED", "backup")
        finally:
            engine.dispose()
        path = root_key + "/inventory.json"
        inventory = {
            "format_version": 1,
            "snapshot_id": identifier,
            "mode": mode,
            "provider": provider,
            "state": "complete",
            "transaction_snapshot": exported,
            "alembic_version": schema,
            "database": parts,
            "objects": objects,
            "complete_at": datetime.now(UTC).isoformat(),
            "dependencies": [previous["receipt"]] if previous else [],
            "cipher": "AES-256-GCM",
            "kms_key": KEY,
        }
        wrapped_inventory = dest.keys.seal_inventory(
            path, inventory, {**versions, ARTIFACT_KEY: active_key}
        )
        receipt = dest.put(path, wrapped_inventory)
        state = {"source": source, "receipt": receipt, "objects": objects, "mode": mode}
        _commit_receipt(root, f"{identifier}.json", state)
        _commit_receipt(root, "latest.json", state)
        return receipt


async def _record_failure(settings: Settings, failure: StorageUnavailable) -> None:
    engine = async_engine(settings)
    try:
        evidence = report(
            DAG,
            uuid4(),
            LakeEvidence(
                storage="ok",
                status="blocked",
                run_id=str(uuid4()),
                failure_code=failure.code,
            ),
        )
        await InvestigationStore(engine).save(evidence, None, settings)
    finally:
        await engine.dispose()


def main() -> None:
    import boto3
    from botocore.config import Config

    settings = Settings()
    root = Path(os.environ["DATAOPS_BACKUP_STATE_DIR"])
    runtime = boto3.Session(region_name=REGION)
    config = Config(
        connect_timeout=4,
        read_timeout=15,
        retries={"mode": "standard", "total_max_attempts": 4},
    )
    caller = runtime.client("sts", config=config).get_caller_identity()["Arn"]
    if not caller.startswith(ROLE):
        raise ValueError("Use the dedicated short-lived backup writer session.")
    dest = Destination(
        runtime.client("s3", config=config),
        RecoveryKeys(runtime.client("kms", config=config), KEY),
        root / "aws",
    )
    try:
        result = backup(
            settings,
            os.environ["DATAOPS_BACKUP_RUN"],
            os.environ["DATAOPS_BACKUP_MODE"],
            root,
            dest,
        )
    except StorageUnavailable as exc:
        if (
            settings.db_host == "127.0.0.1"
            and settings.db_port != 5432
            and settings.db_name
            in {"dataops_backup_qualification", "dataops_r2_qualification", DATABASE}
        ):
            asyncio.run(_record_failure(settings, exc))
        raise
    print(
        json.dumps(
            {
                "receipt": result,
                "bytes_written": dest.bytes_written,
                "objects_written": dest.object_count,
            }
        )
    )


if __name__ == "__main__":
    main()
