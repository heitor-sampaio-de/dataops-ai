"""Synthetic-only Phase 6.6 mobile health API."""

import asyncio
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from apps.api.dependencies.limits import Window
from apps.api.dependencies.runtime import RuntimeDependency
from dataops_ai.health.contracts import HealthBatch
from dataops_ai.health.service import (
    AcceptedBatch,
    AuthenticationRejected,
    BatchConflict,
    BatchRejected,
    DeviceContext,
    EnrollmentRejected,
    HealthService,
)
from dataops_ai.lake.catalog import datasets as catalog_datasets
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.preflight import StorageUnavailable

router = APIRouter(prefix="/api/v1/health", tags=["health-ingestion"])
enrollment_attempts = Window(8, 60)
batch_attempts = Window(120, 60)


class StrictModel(BaseModel):
    model_config = {"extra": "forbid", "strict": True}


class EnrollmentCodeResponse(StrictModel):
    challenge_id: UUID
    enrollment_code: str
    expires_at: datetime


class EnrollmentRequest(StrictModel):
    enrollment_code: str = Field(min_length=24, max_length=128)
    display_name: str = Field(min_length=1, max_length=80)
    synthetic: Literal[True] = True


class EnrollmentResponse(StrictModel):
    device_id: UUID
    device_token: str
    credential_expires_at: datetime
    datasets: list[str]
    synthetic_only: Literal[True] = True


class RevokeRequest(StrictModel):
    device_id: UUID

    @field_validator("device_id", mode="before")
    @classmethod
    def parse_device_id(cls, value: object) -> UUID:
        if isinstance(value, UUID):
            return value
        if not isinstance(value, str):
            raise ValueError("Expected a UUID string.")
        return UUID(value)


class BatchResponse(StrictModel):
    batch_id: str
    status: Literal["accepted", "bronze", "silver", "gold", "rejected", "quarantined"]
    record_count: int
    accepted_at: datetime
    correlation_id: UUID
    duplicate: bool


class RotationResponse(StrictModel):
    device_token: str
    credential_expires_at: datetime


def service(runtime: RuntimeDependency) -> HealthService:
    return HealthService(runtime.database, runtime.settings)


def bearer(request: Request) -> str:
    values = request.headers.getlist("authorization")
    if len(values) != 1:
        raise HTTPException(
            status_code=401,
            detail="Device authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    scheme, separator, value = values[0].partition(" ")
    if separator != " " or scheme.lower() != "bearer" or not value:
        raise HTTPException(
            status_code=401,
            detail="Device authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return value


async def current_device(request: Request, runtime: RuntimeDependency) -> DeviceContext:
    try:
        return await service(runtime).authenticate(bearer(request))
    except AuthenticationRejected as exc:
        raise HTTPException(
            status_code=401,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


DeviceDependency = Annotated[DeviceContext, Depends(current_device)]


def batch_response(batch: AcceptedBatch) -> BatchResponse:
    return BatchResponse(
        batch_id=batch.batch_id,
        status=batch.status,  # type: ignore[arg-type]
        record_count=batch.record_count,
        accepted_at=batch.accepted_at,
        correlation_id=batch.correlation_id,
        duplicate=batch.duplicate,
    )


@router.get("/probe", status_code=204, include_in_schema=False)
async def probe() -> Response:
    """No database, authentication state, data, or deployment metadata."""
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/enrollment-codes", response_model=EnrollmentCodeResponse)
async def create_enrollment_code(
    runtime: RuntimeDependency,
) -> EnrollmentCodeResponse:
    challenge_id, code, expires_at = await service(runtime).create_enrollment()
    return EnrollmentCodeResponse(
        challenge_id=challenge_id, enrollment_code=code, expires_at=expires_at
    )


@router.post("/devices/enroll", response_model=EnrollmentResponse, status_code=201)
async def enroll_device(
    body: EnrollmentRequest, runtime: RuntimeDependency
) -> EnrollmentResponse:
    if not enrollment_attempts.allow():
        raise HTTPException(
            status_code=429,
            detail="Too many enrollment attempts.",
            headers={"Retry-After": "60"},
        )
    try:
        device_id, token, expires_at = await service(runtime).enroll(
            body.enrollment_code, body.display_name
        )
    except EnrollmentRejected as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return EnrollmentResponse(
        device_id=device_id,
        device_token=token,
        credential_expires_at=expires_at,
        datasets=["personal_health"],
    )


@router.post("/devices/revoke", status_code=204)
async def revoke_device(body: RevokeRequest, runtime: RuntimeDependency) -> Response:
    if not await service(runtime).revoke(body.device_id):
        raise HTTPException(status_code=404, detail="Device not found.")
    return Response(status_code=204)


@router.post("/devices/rotate", response_model=RotationResponse)
async def rotate_device(
    body: RevokeRequest, runtime: RuntimeDependency
) -> RotationResponse:
    result = await service(runtime).rotate(body.device_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Device not found.")
    token, expires_at = result
    return RotationResponse(device_token=token, credential_expires_at=expires_at)


@router.post("/batches", response_model=BatchResponse, status_code=201)
async def submit_batch(
    body: HealthBatch,
    request: Request,
    response: Response,
    runtime: RuntimeDependency,
    device: DeviceDependency,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    payload_checksum: Annotated[str, Header(alias="X-Payload-SHA256")],
) -> BatchResponse:
    if not batch_attempts.allow():
        raise HTTPException(
            status_code=429,
            detail="Too many batch requests.",
            headers={"Retry-After": "60"},
        )
    if idempotency_key != body.batch_id:
        raise HTTPException(status_code=422, detail="Idempotency key mismatch.")
    try:
        accepted = await service(runtime).accept_batch(
            device,
            body,
            payload_checksum,
            UUID(request.state.request_id),
        )
    except BatchConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AuthenticationRejected as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except StorageUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": exc.code, "stage": "acceptance"}
        ) from exc
    except BatchRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if accepted.duplicate:
        response.status_code = 200
    return batch_response(accepted)


@router.get("/batches/{batch_id}", response_model=BatchResponse)
async def get_batch(
    batch_id: str, runtime: RuntimeDependency, device: DeviceDependency
) -> BatchResponse:
    batch = await service(runtime).batch_status(device, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found.")
    return batch_response(batch)


@router.get("/sync/status")
async def get_sync_status(
    runtime: RuntimeDependency, device: DeviceDependency
) -> dict[str, object]:
    return await service(runtime).sync_status(device)


@router.get("/datasets")
async def datasets(
    device: DeviceDependency, runtime: RuntimeDependency
) -> dict[str, object]:
    state = "lake_disabled"
    freshness: dict[str, datetime] = {}
    if runtime.settings.lake_enabled and "personal_health" in device.datasets:
        try:
            await asyncio.to_thread(require_storage, runtime.settings)
        except StorageUnavailable as exc:
            state = exc.code
        else:
            state = "ok"
        async with runtime.database.connect() as conn:
            published = await conn.execute(
                select(catalog_datasets.c.name, catalog_datasets.c.fresh_at).where(
                    catalog_datasets.c.name.in_(
                        [
                            "mobile_health_bronze",
                            "mobile_health_silver",
                            "mobile_health_gold",
                        ]
                    )
                )
            )
            freshness = {
                name: fresh_at
                for name, fresh_at in published
                if isinstance(name, str) and isinstance(fresh_at, datetime)
            }
    return {
        "datasets": sorted(device.datasets),
        "synthetic_only": True,
        "storage": state,
        "freshness": freshness,
    }


@router.get("/capabilities")
async def capabilities(
    device: DeviceDependency, runtime: RuntimeDependency
) -> dict[str, object]:
    return {
        "schema_versions": ["1.0", "1.1"],
        "max_batch_records": runtime.settings.health_batch_max_records,
        "synthetic_only": True,
        "real_healthkit_enabled": False,
        "credential_expires_at": device.credential_expires_at.isoformat(),
        "operations": ["upsert", "delete"],
    }
