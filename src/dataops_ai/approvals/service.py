from typing import Protocol
from uuid import UUID

from dataops_ai.approvals.models import ApprovalRequest, ApprovalStatus, RiskLevel


class ApprovalRequired(PermissionError):
    pass


class ApprovalService(Protocol):
    async def submit(self, request: ApprovalRequest) -> ApprovalRequest: ...

    async def decide(
        self, approval_id: UUID, decision: ApprovalStatus, *, reviewer_id: str
    ) -> ApprovalRequest: ...


def require_read_only(risk: RiskLevel) -> None:
    if risk is not RiskLevel.READ_ONLY:
        raise ApprovalRequired(
            "Write tools require human approval and are disabled in Phase 1."
        )
