"""Transactional enrollment, device authentication, and batch acceptance."""

import asyncio
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import (
    HealthAuditEvent,
    HealthBatchRecord,
    HealthDevice,
    HealthEnrollmentChallenge,
)
from dataops_ai.health.contracts import HealthBatch, canonical_json, payload_sha256
from dataops_ai.health.payload import protect_batch
from dataops_ai.health.security import (
    device_token,
    enrollment_code,
    matches,
    parse_device_token,
    verifier,
)
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.preflight import StorageUnavailable


class EnrollmentRejected(ValueError):
    pass


class AuthenticationRejected(ValueError):
    pass


class BatchConflict(ValueError):
    pass


class BatchRejected(ValueError):
    pass


@dataclass(frozen=True)
class DeviceContext:
    id: UUID
    datasets: frozenset[str]
    credential_expires_at: datetime
    credential_verifier: str = field(repr=False)


@dataclass(frozen=True)
class AcceptedBatch:
    batch_id: str
    status: str
    record_count: int
    accepted_at: datetime
    correlation_id: UUID
    duplicate: bool


async def _audit(
    connection: AsyncConnection,
    event_type: str,
    outcome: str,
    *,
    device_id: UUID | None = None,
    correlation_id: UUID | None = None,
) -> None:
    await connection.execute(
        insert(HealthAuditEvent).values(
            id=uuid4(),
            device_id=device_id,
            event_type=event_type,
            outcome=outcome,
            correlation_id=correlation_id,
        )
    )


class HealthService:
    def __init__(self, engine: AsyncEngine, settings: Settings) -> None:
        self.engine = engine
        self.settings = settings
        self.pepper = settings.health_credential_pepper.get_secret_value()

    async def create_enrollment(self) -> tuple[UUID, str, datetime]:
        code = enrollment_code()
        challenge_id = uuid4()
        expires_at = datetime.now(UTC) + timedelta(
            seconds=self.settings.health_enrollment_ttl_seconds
        )
        async with self.engine.begin() as connection:
            await connection.execute(
                insert(HealthEnrollmentChallenge).values(
                    id=challenge_id,
                    code_verifier=verifier(code, self.pepper),
                    expires_at=expires_at,
                    failed_attempts=0,
                    datasets=["personal_health"],
                )
            )
            await _audit(connection, "enrollment_code_created", "success")
        return challenge_id, code, expires_at

    async def enroll(self, code: str, display_name: str) -> tuple[UUID, str, datetime]:
        code_hash = verifier(code, self.pepper)
        now = datetime.now(UTC)
        async with self.engine.begin() as connection:
            challenge = (
                (
                    await connection.execute(
                        select(HealthEnrollmentChallenge.__table__)
                        .where(HealthEnrollmentChallenge.code_verifier == code_hash)
                        .with_for_update()
                    )
                )
                .mappings()
                .one_or_none()
            )
            if (
                challenge is None
                or challenge["consumed_at"] is not None
                or challenge["expires_at"] <= now
                or challenge["failed_attempts"] >= 8
            ):
                await _audit(connection, "device_enrollment", "rejected")
                raise EnrollmentRejected("Enrollment code is invalid or expired.")
            device_id = uuid4()
            token = device_token(device_id)
            expires_at = now + timedelta(
                days=self.settings.health_device_credential_days
            )
            consumed = await connection.execute(
                update(HealthEnrollmentChallenge)
                .where(
                    HealthEnrollmentChallenge.id == challenge["id"],
                    HealthEnrollmentChallenge.consumed_at.is_(None),
                )
                .values(consumed_at=now)
            )
            if consumed.rowcount != 1:
                raise EnrollmentRejected("Enrollment code is invalid or expired.")
            await connection.execute(
                insert(HealthDevice).values(
                    id=device_id,
                    display_name=display_name,
                    credential_verifier=verifier(token, self.pepper),
                    credential_expires_at=expires_at,
                    datasets=challenge["datasets"],
                    synthetic_only=True,
                )
            )
            await _audit(
                connection, "device_enrollment", "success", device_id=device_id
            )
        return device_id, token, expires_at

    async def authenticate(self, offered: str) -> DeviceContext:
        parsed = parse_device_token(offered)
        if parsed is None:
            raise AuthenticationRejected("Device authentication required.")
        now = datetime.now(UTC)
        async with self.engine.begin() as connection:
            device = (
                (
                    await connection.execute(
                        select(HealthDevice.__table__).where(
                            HealthDevice.id == parsed.device_id
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if (
                device is None
                or device["revoked_at"] is not None
                or device["credential_expires_at"] <= now
                or not device["synthetic_only"]
                or not matches(parsed.token, device["credential_verifier"], self.pepper)
            ):
                await _audit(
                    connection,
                    "device_authentication",
                    "rejected",
                    device_id=parsed.device_id if device is not None else None,
                )
                raise AuthenticationRejected("Device authentication required.")
            await connection.execute(
                update(HealthDevice)
                .where(HealthDevice.id == parsed.device_id)
                .values(last_seen_at=now)
            )
        return DeviceContext(
            id=parsed.device_id,
            datasets=frozenset(device["datasets"]),
            credential_expires_at=device["credential_expires_at"],
            credential_verifier=device["credential_verifier"],
        )

    async def revoke(self, device_id: UUID) -> bool:
        async with self.engine.begin() as connection:
            result = await connection.execute(
                update(HealthDevice)
                .where(
                    HealthDevice.id == device_id,
                    HealthDevice.revoked_at.is_(None),
                )
                .values(revoked_at=datetime.now(UTC))
            )
            if result.rowcount:
                await _audit(
                    connection, "device_revocation", "success", device_id=device_id
                )
        return result.rowcount == 1

    async def rotate(self, device_id: UUID) -> tuple[str, datetime] | None:
        token = device_token(device_id)
        expires_at = datetime.now(UTC) + timedelta(
            days=self.settings.health_device_credential_days
        )
        async with self.engine.begin() as connection:
            rotated = await connection.execute(
                update(HealthDevice)
                .where(HealthDevice.id == device_id, HealthDevice.revoked_at.is_(None))
                .values(
                    credential_verifier=verifier(token, self.pepper),
                    credential_expires_at=expires_at,
                )
                .returning(HealthDevice.id)
            )
            if rotated.scalar_one_or_none() is None:
                return None
            await _audit(connection, "device_rotation", "success", device_id=device_id)
        return token, expires_at

    async def accept_batch(
        self,
        device: DeviceContext,
        batch: HealthBatch,
        offered_checksum: str,
        correlation_id: UUID,
    ) -> AcceptedBatch:
        if batch.dataset not in device.datasets or batch.device_id != str(device.id):
            raise BatchRejected("Dataset or device scope is not authorized.")
        if len(batch.records) > self.settings.health_batch_max_records:
            raise BatchRejected("Batch record limit exceeded.")
        payload = batch.model_dump(mode="json", exclude_none=True)
        if len(canonical_json(payload)) > self.settings.health_batch_max_bytes:
            raise BatchRejected("Batch byte limit exceeded.")
        digest = payload_sha256(batch)
        if not matches_checksum(digest, offered_checksum):
            raise BatchRejected("Payload checksum mismatch.")

        async def existing(connection: AsyncConnection) -> AcceptedBatch | None:
            row = (
                (
                    await connection.execute(
                        select(HealthBatchRecord.__table__).where(
                            HealthBatchRecord.device_id == device.id,
                            HealthBatchRecord.batch_id == batch.batch_id,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return None
            if row["payload_sha256"] != digest:
                raise BatchConflict("Batch identifier conflicts with accepted payload.")
            return AcceptedBatch(
                batch_id=row["batch_id"],
                status=row["status"],
                record_count=row["record_count"],
                accepted_at=row["accepted_at"],
                correlation_id=row["correlation_id"],
                duplicate=True,
            )

        async with self.engine.begin() as connection:
            active = (
                await connection.execute(
                    select(HealthDevice.id)
                    .where(
                        HealthDevice.id == device.id,
                        HealthDevice.revoked_at.is_(None),
                        HealthDevice.credential_expires_at > datetime.now(UTC),
                        HealthDevice.credential_verifier == device.credential_verifier,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if active is None:
                raise AuthenticationRejected("Device authentication required.")
            prior = await existing(connection)
            if prior is not None:
                await _audit(
                    connection,
                    "batch_replay",
                    "duplicate",
                    device_id=device.id,
                    correlation_id=prior.correlation_id,
                )
                return prior
            if not self.settings.lake_enabled:
                raise StorageUnavailable("lake_disabled", "external")
            if self.settings.lake_storage_profile == "internal-synthetic":
                await connection.execute(text("SELECT pg_advisory_xact_lock(66006002)"))
                count = await connection.scalar(
                    select(func.count()).select_from(HealthBatchRecord)
                )
                if count is None or count >= 32:
                    raise BatchRejected(
                        "Synthetic qualification batch budget exceeded."
                    )
            await asyncio.to_thread(require_storage, self.settings)
            payload = await asyncio.to_thread(protect_batch, batch, payload)
            accepted_at = datetime.now(UTC)
            try:
                await connection.execute(
                    insert(HealthBatchRecord).values(
                        id=uuid4(),
                        device_id=device.id,
                        batch_id=batch.batch_id,
                        dataset=batch.dataset,
                        payload_sha256=digest,
                        record_count=len(batch.records),
                        payload=payload,
                        status="accepted",
                        correlation_id=correlation_id,
                        accepted_at=accepted_at,
                    )
                )
            except IntegrityError as exc:
                raise BatchConflict("Batch identifier is already in use.") from exc
            await _audit(
                connection,
                "batch_acceptance",
                "success",
                device_id=device.id,
                correlation_id=correlation_id,
            )
        return AcceptedBatch(
            batch_id=batch.batch_id,
            status="accepted",
            record_count=len(batch.records),
            accepted_at=accepted_at,
            correlation_id=correlation_id,
            duplicate=False,
        )

    async def batch_status(
        self, device: DeviceContext, batch_id: str
    ) -> AcceptedBatch | None:
        async with self.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        select(HealthBatchRecord.__table__).where(
                            HealthBatchRecord.device_id == device.id,
                            HealthBatchRecord.batch_id == batch_id,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return AcceptedBatch(
            batch_id=row["batch_id"],
            status=row["status"],
            record_count=row["record_count"],
            accepted_at=row["accepted_at"],
            correlation_id=row["correlation_id"],
            duplicate=False,
        )

    async def sync_status(self, device: DeviceContext) -> dict[str, object]:
        async with self.engine.connect() as connection:
            rows = (
                await connection.execute(
                    select(HealthBatchRecord.status, HealthBatchRecord.accepted_at)
                    .where(HealthBatchRecord.device_id == device.id)
                    .order_by(HealthBatchRecord.accepted_at.desc())
                    .limit(1000)
                )
            ).all()
        return {
            "server_observed": True,
            "accepted_batches": len(rows),
            "pending_processing": sum(row.status == "accepted" for row in rows),
            "last_accepted_at": rows[0].accepted_at if rows else None,
        }


def matches_checksum(actual: str, offered: str) -> bool:
    from secrets import compare_digest

    return bool(re.fullmatch(r"[0-9a-fA-F]{64}", offered)) and compare_digest(
        actual, offered.lower()
    )
