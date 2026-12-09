from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

INTERNAL_SYNTHETIC_DB = "dataops_internal_qualification"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAOPS_",
        env_file=(".env", ".env.playground"),
        extra="ignore",
        hide_input_in_errors=True,
    )

    llm_provider: str = "ollama"
    ollama_url: HttpUrl = HttpUrl("http://localhost:11434")
    ollama_model: str = ""
    llm_timeout_seconds: Annotated[float, Field(gt=0, le=600)] = 60
    db_host: str = "localhost"
    db_port: Annotated[int, Field(ge=1, le=65535)] = 5432
    db_name: str = "dataops"
    db_user: str = "dataops"
    db_password: SecretStr = SecretStr("dataops-local")
    api_host: str = "127.0.0.1"
    api_port: Annotated[int, Field(ge=1, le=65535)] = 8000
    api_auth_enabled: bool = False
    api_token: SecretStr = SecretStr("")
    api_public_health: bool = False
    allowed_origins: str = ""
    api_url: HttpUrl = HttpUrl("http://127.0.0.1:8000")
    investigation_max_steps: int = Field(default=8, ge=1, le=12)
    investigation_max_evidence: int = Field(default=12, ge=1, le=24)
    investigation_max_evidence_bytes: int = Field(default=8192, ge=512, le=16384)
    investigation_max_log_bytes: int = Field(default=16384, ge=512, le=16384)
    memory_enabled: bool = True
    memory_environment: str = Field(default="playground", pattern=r"^[a-z0-9_-]{1,48}$")
    memory_limit: int = Field(default=5, ge=1, le=10)
    memory_retention_days: int = Field(default=180, ge=7, le=3650)
    playground_enabled: bool = False
    playground_airflow_url: HttpUrl = HttpUrl("http://127.0.0.1:8081")
    playground_airflow_password: SecretStr = SecretStr("")
    playground_db_password: SecretStr = SecretStr("")
    store_agent_runs: bool = False
    lake_enabled: bool = False
    lake_volume_uuid: UUID | None = None
    lake_storage_profile: Literal["external", "internal-synthetic"] = "external"
    lake_mount: Path = Path("/Volumes/DataOpsLake")
    health_ingestion_enabled: bool = False
    health_synthetic_only: bool = True
    health_credential_pepper: SecretStr = SecretStr("")
    health_batch_max_records: int = Field(default=250, ge=1, le=1000)
    health_batch_max_bytes: int = Field(default=512 * 1024, ge=1024, le=2 * 1024 * 1024)
    health_enrollment_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    health_device_credential_days: int = Field(default=90, ge=1, le=365)

    @model_validator(mode="after")
    def validate_api_security(self) -> Self:
        try:
            loopback = ip_address(self.api_host).is_loopback
        except ValueError:
            if self.api_host != "localhost":
                raise ValueError(
                    "DATAOPS_API_HOST must be an IP address or localhost."
                ) from None
            loopback = True
        if not loopback and not self.api_auth_enabled:
            raise ValueError(
                "Non-loopback API binding requires DATAOPS_API_AUTH_ENABLED=true."
            )
        if self.api_auth_enabled:
            token = self.api_token.get_secret_value()
            if (
                len(token) < 32
                or len(token) > 128
                or len(set(token)) < 12
                or not token.isascii()
                or not token.isprintable()
                or " " in token
            ):
                raise ValueError(
                    "Set a high-entropy token with 32–128 printable ASCII characters."
                )
        if self.health_ingestion_enabled:
            if not self.api_auth_enabled:
                raise ValueError("Health ingestion requires operator authentication.")
            pepper = self.health_credential_pepper.get_secret_value()
            if len(pepper) < 32 or len(set(pepper)) < 12:
                raise ValueError(
                    "Health ingestion requires a high-entropy credential pepper."
                )
            if not self.health_synthetic_only:
                raise ValueError(
                    "Phase 6.6 health ingestion must remain synthetic-only."
                )
        if self.lake_storage_profile == "internal-synthetic" and (
            self.db_name != INTERNAL_SYNTHETIC_DB
            or self.db_host != "127.0.0.1"
            or not 1024 < self.db_port <= 65535
            or self.db_port == 5432
            or self.api_host != "127.0.0.1"
            or self.api_port <= 1024
            or self.api_port == 8000
            or self.api_public_health
            or not self.api_auth_enabled
            or not self.lake_enabled
            or not self.health_ingestion_enabled
            or not self.health_synthetic_only
            or self.playground_enabled
            or self.lake_volume_uuid is None
        ):
            raise ValueError(
                "Internal synthetic storage requires an isolated authenticated runtime."
            )
        for value in self.cors_origins:
            origin = urlsplit(value)
            if (
                origin.scheme not in {"https", "http"}
                or not origin.hostname
                or origin.username is not None
                or "*" in value
                or value != f"{origin.scheme}://{origin.netloc}"
            ):
                raise ValueError(
                    "Configure exact HTTP(S) CORS origins without paths or wildcards."
                )
            if origin.scheme == "http":
                try:
                    origin_loopback = ip_address(origin.hostname).is_loopback
                except ValueError:
                    origin_loopback = origin.hostname == "localhost"
                if not origin_loopback:
                    raise ValueError("Non-loopback CORS origins must use HTTPS.")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [
            value.strip() for value in self.allowed_origins.split(",") if value.strip()
        ]

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
