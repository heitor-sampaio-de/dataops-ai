from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from dataops_ai.db.models import IncidentRecord, InvestigationRecord
from dataops_ai.investigations.models import InvestigationResult


class InvestigationStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def incident_exists(self, incident_id: UUID) -> bool:
        async with AsyncSession(self.engine) as db:
            return await db.get(IncidentRecord, incident_id) is not None

    async def save(self, report: InvestigationResult, session_id: UUID | None) -> None:
        async with AsyncSession(self.engine) as db, db.begin():
            db.add(
                InvestigationRecord(
                    id=report.investigation_id,
                    session_id=session_id,
                    incident_id=report.incident_id,
                    created_at=report.started_at,
                    report=report.model_dump(mode="json", exclude={"incident_id"}),
                )
            )

    async def get(self, identity: UUID) -> InvestigationResult | None:
        async with AsyncSession(self.engine) as db:
            row = await db.get(InvestigationRecord, identity)
            return self.report(row) if row else None

    async def list(self, session_id: UUID | None = None) -> list[InvestigationResult]:
        query = select(InvestigationRecord).order_by(
            InvestigationRecord.created_at.desc(), InvestigationRecord.id.desc()
        )
        if session_id is not None:
            query = query.where(InvestigationRecord.session_id == session_id)
        async with AsyncSession(self.engine) as db:
            rows = await db.scalars(query.limit(1 if session_id else 25))
            return [self.report(row) for row in rows]

    @staticmethod
    def report(row: InvestigationRecord) -> InvestigationResult:
        return InvestigationResult.model_validate(
            {**row.report, "incident_id": row.incident_id}
        )
