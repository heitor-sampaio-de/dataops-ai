from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import IncidentRecord, InvestigationRecord
from dataops_ai.investigations.models import InvestigationResult
from dataops_ai.memory.store import EVENTS, MemoryStore, restrict_memory_session
from dataops_ai.observability.logging import logger


class InvestigationStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine

    async def incident_exists(self, incident_id: UUID) -> bool:
        async with AsyncSession(self.engine) as db:
            return await db.get(IncidentRecord, incident_id) is not None

    async def save(
        self,
        report: InvestigationResult,
        session_id: UUID | None,
        settings: Settings | None = None,
    ) -> None:
        outcomes: list[str] = []
        async with AsyncSession(self.engine) as db, db.begin():
            db.add(
                InvestigationRecord(
                    id=report.investigation_id,
                    session_id=session_id,
                    incident_id=report.incident_id,
                    created_at=report.started_at,
                    report=report.model_dump(
                        mode="json", exclude={"incident_id", "historical_incidents"}
                    ),
                )
            )

            if settings and settings.memory_enabled:
                await db.flush()
                try:
                    async with db.begin_nested():
                        await restrict_memory_session(db)
                        outcomes = await MemoryStore(self.engine, settings).remember(
                            db, report
                        )
                        await db.flush()
                        await db.execute(text("RESET ROLE"))
                except (SQLAlchemyError, RuntimeError):
                    EVENTS.labels("persistence_error").inc()
                    logger.warning(
                        "incident_memory_persistence_unavailable",
                        extra={
                            "fields": {
                                "request_id": str(report.request_id),
                                "investigation_id": str(report.investigation_id),
                            }
                        },
                    )
        for outcome in outcomes:
            EVENTS.labels(outcome).inc()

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
