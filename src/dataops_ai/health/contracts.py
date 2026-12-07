"""Versioned, strict canonical contracts shared with the iOS collector."""

import json
import math
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
QUANTITY_UNITS = {
    "heart_rate": {"count/min"},
    "heart_rate_variability": {"ms"},
    "resting_heart_rate": {"count/min"},
    "steps": {"count"},
    "active_energy": {"kcal"},
    "oxygen_saturation": {"percent"},
    "body_temperature": {"degC"},
    "hrv_rmssd": {"ms"},
}


def parse_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|\+00:00)",
        value,
    ):
        raise ValueError("timestamp must be ISO 8601 UTC")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("timestamp must be ISO 8601") from exc


class CanonicalModel(BaseModel):
    model_config = {"extra": "forbid", "strict": True}


class RecordBase(CanonicalModel):
    schema_version: Literal["1.0", "1.1"] = "1.0"
    record_id: str = Field(min_length=1, max_length=128)
    device_id: str = Field(min_length=1, max_length=128)
    source: Literal["apple_health"] = "apple_health"
    source_application: str = Field(min_length=1, max_length=128)
    start_time: datetime
    end_time: datetime
    operation: Literal["upsert"] = "upsert"
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("record_id", "device_id", "source_application")
    @classmethod
    def safe_identifier(cls, value: str) -> str:
        if not IDENTIFIER.fullmatch(value):
            raise ValueError("identifier contains unsupported characters")
        return value

    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def parse_time(cls, value: str | datetime) -> datetime:
        return parse_timestamp(value)

    @field_validator("start_time", "end_time")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        offset = value.utcoffset()
        if value.tzinfo is None or offset is None:
            raise ValueError("timestamp must include a UTC offset")
        if offset.total_seconds() != 0:
            raise ValueError("timestamp must be normalized to UTC")
        return value.astimezone(UTC)

    @field_validator("metadata")
    @classmethod
    def bounded_metadata(
        cls, value: dict[str, str | int | float | bool]
    ) -> dict[str, str | int | float | bool]:
        if len(value) > 16 or len(canonical_json(value)) > 2048:
            raise ValueError("metadata exceeds the bounded contract")
        for key, item in value.items():
            if not IDENTIFIER.fullmatch(key) or (
                isinstance(item, float) and not math.isfinite(item)
            ):
                raise ValueError("metadata contains an invalid value")
        return value

    @model_validator(mode="after")
    def ordered_interval(self) -> "RecordBase":
        if self.end_time < self.start_time:
            raise ValueError("end_time must not precede start_time")
        return self


class QuantityRecord(RecordBase):
    record_type: Literal["quantity"] = "quantity"
    metric_type: Literal[
        "heart_rate",
        "heart_rate_variability",
        "resting_heart_rate",
        "steps",
        "active_energy",
        "oxygen_saturation",
        "body_temperature",
        "hrv_rmssd",
    ]
    value: float
    unit: str = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def supported_quantity(self) -> "QuantityRecord":
        if not math.isfinite(self.value) or self.value < 0:
            raise ValueError("quantity value must be finite and non-negative")
        if self.unit not in QUANTITY_UNITS[self.metric_type]:
            raise ValueError("unit is not supported for metric_type")
        if self.metric_type == "oxygen_saturation" and self.value > 100:
            raise ValueError("oxygen saturation must be on the 0–100 scale")
        return self


class SleepSessionRecord(RecordBase):
    record_type: Literal["sleep_session"] = "sleep_session"
    metric_type: Literal["sleep"] = "sleep"


class SleepStageRecord(RecordBase):
    record_type: Literal["sleep_stage"] = "sleep_stage"
    metric_type: Literal["sleep"] = "sleep"
    stage: Literal["awake", "core", "deep", "rem", "unspecified"]


class WorkoutRecord(RecordBase):
    record_type: Literal["workout"] = "workout"
    metric_type: Literal["workout"] = "workout"
    activity_type: str = Field(min_length=1, max_length=64, pattern=r"^[a-z0-9_]+$")
    duration_seconds: float = Field(ge=0, le=604800)
    total_energy_kcal: float | None = Field(default=None, ge=0)


class DeletedRecord(CanonicalModel):
    record_type: Literal["deleted"] = "deleted"
    schema_version: Literal["1.0", "1.1"] = "1.0"
    record_id: str = Field(min_length=1, max_length=128)
    device_id: str = Field(min_length=1, max_length=128)
    source: Literal["apple_health"] = "apple_health"
    source_application: str = Field(min_length=1, max_length=128)
    deleted_record_id: str = Field(min_length=1, max_length=128)
    deletion_time: datetime
    operation: Literal["delete"] = "delete"
    metadata: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator(
        "record_id", "device_id", "source_application", "deleted_record_id"
    )
    @classmethod
    def safe_identifier(cls, value: str) -> str:
        if not IDENTIFIER.fullmatch(value):
            raise ValueError("identifier contains unsupported characters")
        return value

    @field_validator("deletion_time", mode="before")
    @classmethod
    def parse_time(cls, value: str | datetime) -> datetime:
        return parse_timestamp(value)

    @field_validator("deletion_time")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        offset = value.utcoffset()
        if value.tzinfo is None or offset is None:
            raise ValueError("timestamp must include a UTC offset")
        if offset.total_seconds() != 0:
            raise ValueError("timestamp must be normalized to UTC")
        return value.astimezone(UTC)


HealthRecord = Annotated[
    QuantityRecord
    | SleepSessionRecord
    | SleepStageRecord
    | WorkoutRecord
    | DeletedRecord,
    Field(discriminator="record_type"),
]


class HealthBatch(CanonicalModel):
    schema_version: Literal["1.0", "1.1"] = "1.0"
    batch_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._:-]+$")
    device_id: str = Field(min_length=1, max_length=128)
    dataset: Literal["personal_health"] = "personal_health"
    synthetic: Literal[True] = True
    created_at: datetime
    records: list[HealthRecord] = Field(min_length=1, max_length=1000)

    @field_validator("created_at", mode="before")
    @classmethod
    def parse_time(cls, value: str | datetime) -> datetime:
        return parse_timestamp(value)

    @field_validator("created_at")
    @classmethod
    def utc_timestamp(cls, value: datetime) -> datetime:
        offset = value.utcoffset()
        if value.tzinfo is None or offset is None:
            raise ValueError("timestamp must include a UTC offset")
        if offset.total_seconds() != 0:
            raise ValueError("timestamp must be normalized to UTC")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def consistent_device(self) -> "HealthBatch":
        if any(record.device_id != self.device_id for record in self.records):
            raise ValueError("record device_id must match batch device_id")
        if any(record.schema_version != self.schema_version for record in self.records):
            raise ValueError("record version must match batch version")
        if self.schema_version == "1.0" and any(
            isinstance(record, QuantityRecord)
            and record.metric_type
            in {"oxygen_saturation", "body_temperature", "hrv_rmssd"}
            for record in self.records
        ):
            raise ValueError("HALO quantity metrics require schema 1.1")
        if self.schema_version == "1.1" and any(
            (
                isinstance(record, (SleepSessionRecord, SleepStageRecord))
                or isinstance(record, QuantityRecord)
                and record.metric_type == "steps"
            )
            and record.end_time <= record.start_time
            for record in self.records
        ):
            raise ValueError("interval metrics require a positive duration")
        identities = [record.record_id for record in self.records]
        if len(identities) != len(set(identities)):
            raise ValueError("record identifiers must be unique within a batch")
        if any(
            record.source_application != "synthetic.health"
            or not record.record_id.startswith("synthetic-")
            or record.metadata
            or (
                isinstance(record, DeletedRecord)
                and not record.deleted_record_id.startswith("synthetic-")
            )
            for record in self.records
        ):
            raise ValueError("only synthetic fixture records are accepted")
        return self


def canonical_json(value: object) -> bytes:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json", exclude_none=True)
    return json.dumps(
        normalize_numbers(value),
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def normalize_numbers(value: object) -> object:
    """Use the same shortest integral representation as Foundation JSONEncoder."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {str(key): normalize_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_numbers(item) for item in value]
    return value


def payload_sha256(batch: HealthBatch) -> str:
    return sha256(canonical_json(batch)).hexdigest()
