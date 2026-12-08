"""Native, encrypted AWS primary storage for disposable qualification."""

import os
import re
from hashlib import sha256
from pathlib import Path
from typing import Any

from dataops_ai.config.settings import Settings
from dataops_ai.lake.encryption import FORMAT
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import LAYERS, R2ObjectStore
from dataops_ai.lake.storage import S3ObjectStore
from dataops_ai.resilience import StateUnavailable, read_state, validate_owner

REGION = "us-east-1"
DATABASE = "dataops_aws_primary_qualification"
ROLE_LAYERS = {
    "bronze": "bronze",
    "silver": "silver",
    "gold": "gold",
    "analytics": "gold",
    "backupsource": "bronze",
}


class AWSPrimaryStore(R2ObjectStore):
    provider = "aws"
    code_prefix = "AWS_PRIMARY"

    def __init__(
        self, client: Any, bucket: str, namespace: str, state: Path, role: str
    ) -> None:
        S3ObjectStore.__init__(self, client)
        self.bucket = bucket
        self.namespace = namespace
        self.state = state
        self.role = role

    def location(self, layer: str, key: str) -> dict[str, str]:
        digest = key.rsplit("/", 1)[-1]
        if layer not in LAYERS or not re.fullmatch(r"[a-f0-9]{64}\.parquet", digest):
            raise ValueError("Invalid primary lake object location.")
        return {
            "Bucket": self.bucket,
            "Key": f"qualification/{layer}/{self.namespace}/{digest}",
        }

    def probe(self) -> None:
        self.client.list_objects_v2(
            Bucket=self.bucket,
            Prefix=f"qualification/{ROLE_LAYERS[self.role]}/{self.namespace}/",
            MaxKeys=1,
        )

    def get(self, bucket: str, key: str) -> bytes:
        data = super().get(bucket, key)
        if not data.startswith(FORMAT):
            raise StorageUnavailable("AWS_PRIMARY_ENCRYPTION_REQUIRED", self.provider)
        return data

    def put(self, bucket: str, key: str, data: bytes) -> None:
        if not data.startswith(FORMAT) or not key.endswith(
            f"/{sha256(data).hexdigest()}.parquet"
        ):
            raise StorageUnavailable("AWS_PRIMARY_ENCRYPTION_REQUIRED", self.provider)
        with self.operation():
            self.client.put_object(
                **self.location(bucket, key),
                Body=data,
                ServerSideEncryption="AES256",
                ContentType="application/octet-stream",
            )


def qualification_state(settings: Settings) -> Path:
    if (
        not settings.lake_enabled
        or not settings.health_synthetic_only
        or settings.db_host != "127.0.0.1"
        or not 1024 < settings.db_port <= 65535
        or settings.db_port == 5432
        or settings.db_name != DATABASE
        or not re.fullmatch(
            r"[1-9][0-9]*", os.getenv("DATAOPS_LAKE_ENCRYPTION_KEY_VERSION", "")
        )
    ):
        raise StorageUnavailable("AWS_PRIMARY_QUALIFICATION_ONLY", "aws")
    state = Path(os.environ.get("DATAOPS_AWS_PRIMARY_STATE_DIR", ""))
    try:
        if (
            not state.is_absolute()
            or state.resolve() != state
            or state.parent.stat().st_dev != Path.home().stat().st_dev
        ):
            raise ValueError
        validate_owner(state.parent.stat(), directory=True)
        if read_state().maintenance:
            raise StorageUnavailable("MAINTENANCE_ACTIVE", "aws")
    except (OSError, ValueError, StateUnavailable):
        raise StorageUnavailable("AWS_PRIMARY_CONFIGURATION_INVALID", "aws") from None
    return state


def configured_store(settings: Settings, role: str | None = None) -> AWSPrimaryStore:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    state = qualification_state(settings)
    namespace = os.getenv("DATAOPS_AWS_PRIMARY_NAMESPACE", "")
    account = os.getenv("DATAOPS_AWS_PRIMARY_ACCOUNT", "")
    if not re.fullmatch(r"[a-f0-9]{32}", namespace) or not re.fullmatch(
        r"[0-9]{12}", account
    ):
        raise StorageUnavailable("AWS_PRIMARY_CONFIGURATION_INVALID", "aws")
    profile = os.environ.get("DATAOPS_AWS_PRIMARY_PROFILE")
    config = Config(
        connect_timeout=4,
        read_timeout=10,
        retries={"total_max_attempts": 1},
        proxies={},
        ignore_configured_endpoint_urls=True,
    )
    try:
        session = boto3.Session(profile_name=profile, region_name=REGION)
        credentials = session.get_credentials()
        if credentials is None or not credentials.get_frozen_credentials().token:
            raise StorageUnavailable("AWS_PRIMARY_SESSION_REQUIRED", "aws")
        response = session.client("sts", config=config).get_caller_identity()
        arn = response["Arn"]
        match = re.fullmatch(
            rf"arn:aws:sts::{account}:assumed-role/dataops-ai-primary-([a-z]+)/[^/]+",
            arn,
        )
        if not match or match[1] not in ROLE_LAYERS or (role and match[1] != role):
            raise StorageUnavailable("AWS_PRIMARY_SESSION_REQUIRED", "aws")
        return AWSPrimaryStore(
            session.client(
                "s3",
                endpoint_url=f"https://s3.{REGION}.amazonaws.com",
                verify=True,
                config=config,
            ),
            f"dataops-ai-primary-{account}-{REGION}",
            namespace,
            state,
            match[1],
        )
    except (BotoCoreError, ClientError):
        raise StorageUnavailable("AWS_PRIMARY_SESSION_UNAVAILABLE", "aws") from None
