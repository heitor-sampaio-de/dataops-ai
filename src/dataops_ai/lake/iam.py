"""Policy templates for the private synthetic Data Lake buckets."""

from typing import Literal, TypedDict

Identity = Literal[
    "storage_admin", "bronze", "silver", "gold", "quarantine", "analytics", "backup"
]
Bucket = Literal["bronze", "silver", "gold", "quarantine"]

BUCKETS: tuple[Bucket, ...] = ("bronze", "silver", "gold", "quarantine")
READS: dict[Identity, tuple[Bucket, ...]] = {
    "storage_admin": (),
    "bronze": (),
    "silver": ("bronze",),
    "gold": ("silver",),
    "quarantine": ("quarantine",),
    "analytics": ("gold",),
    "backup": BUCKETS,
}
WRITES: dict[Identity, tuple[Bucket, ...]] = {
    "storage_admin": (),
    "bronze": ("bronze",),
    "silver": ("silver",),
    "gold": ("gold",),
    "quarantine": ("quarantine",),
    "analytics": (),
    "backup": (),
}


class Statement(TypedDict):
    Effect: Literal["Allow"]
    Action: list[str]
    Resource: list[str]


class Policy(TypedDict):
    Version: str
    Statement: list[Statement]


def policy_for(identity: Identity) -> Policy:
    statements: list[Statement] = []
    for bucket in READS[identity]:
        arn = f"arn:aws:s3:::{bucket}"
        statements.extend(
            [
                Statement(Effect="Allow", Action=["s3:ListBucket"], Resource=[arn]),
                Statement(
                    Effect="Allow", Action=["s3:GetObject"], Resource=[f"{arn}/*"]
                ),
            ]
        )
    for bucket in WRITES[identity]:
        statements.append(
            Statement(
                Effect="Allow",
                Action=[
                    "s3:PutObject",
                    "s3:AbortMultipartUpload",
                    "s3:ListMultipartUploadParts",
                ],
                Resource=[f"arn:aws:s3:::{bucket}/*"],
            )
        )
    if identity == "storage_admin":
        statements.append(
            Statement(
                Effect="Allow",
                Action=[
                    "s3:CreateBucket",
                    "s3:GetBucketPolicy",
                    "s3:GetBucketPublicAccessBlock",
                    "s3:PutBucketPublicAccessBlock",
                    "s3:GetBucketEncryption",
                    "s3:PutBucketEncryption",
                ],
                Resource=[f"arn:aws:s3:::{bucket}" for bucket in BUCKETS],
            )
        )
    return Policy(Version="2012-10-17", Statement=statements)
