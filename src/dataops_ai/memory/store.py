from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any, Literal
from uuid import UUID

from prometheus_client import Counter, Histogram
from sqlalchemy import and_, delete, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.sql import Select

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import MemoryIncident, MemoryOccurrence
from dataops_ai.investigations.models import InvestigationResult
from dataops_ai.memory.models import Confirmation, HistoricalIncident, Occurrence
from dataops_ai.memory.signature import SOURCE, VERSION, fingerprints, occurrence_time

EVENTS = Counter(
    "incident_memory_events_total", "Incident memory operations", ["outcome"]
)
LATENCY = Histogram("incident_memory_retrieval_seconds", "Incident retrieval time")
CONTEXT_SIZE = Histogram(
    "incident_memory_context_bytes",
    "Size of returned historical context",
    buckets=(0, 512, 1024, 2048, 4096, 8192, 16384),
)
RCA_LATENCY = Histogram("incident_memory_rca_seconds", "RCA duration", ["mode"])
RetentionReason = Literal[
    "exact_signature", "specific_shared_signature", "incident_history"
]


async def restrict_memory_session(db: AsyncSession) -> None:
    await db.execute(text("SET LOCAL ROLE dataops_incident_memory"))


class MemoryStore:
    def __init__(self, engine: AsyncEngine, settings: Settings) -> None:
        self.engine = engine
        self.settings = settings
        self.environment = settings.memory_environment

    async def remember(
        self, db: AsyncSession, report: InvestigationResult
    ) -> list[str]:
        if report.run_id is None:
            return []
        outcomes: list[str] = []
        stamps = fingerprints(report, self.environment)
        for stamp in stamps:
            # Lock execution keys before accessing shared incident groups.
            lock_key = int.from_bytes(
                bytes.fromhex(stamp.execution[:16]), "big", signed=True
            )
            await db.execute(select(func.pg_advisory_xact_lock(lock_key)))
        for stamp in sorted(stamps, key=lambda mark: mark.exact):
            if await db.get(MemoryOccurrence, stamp.execution):
                outcomes.append("deduplicated")
                continue
            new_group = (
                insert(MemoryIncident)
                .values(
                    environment=self.environment,
                    source=SOURCE,
                    version=VERSION,
                    dag_id=report.dag_id,
                    task_id=stamp.task_id,
                    category=stamp.category,
                    signature=stamp.signature,
                    fingerprint=stamp.exact,
                    created_at=report.completed_at,
                )
                .on_conflict_do_nothing(index_elements=[MemoryIncident.fingerprint])
            )
            new_id = await db.scalar(new_group.returning(MemoryIncident.id))
            incident_id = new_id or await db.scalar(
                select(MemoryIncident.id).where(
                    MemoryIncident.fingerprint == stamp.exact
                )
            )
            if incident_id is None:
                raise RuntimeError("Incident group disappeared during persistence")
            db.add(
                MemoryOccurrence(
                    execution_key=stamp.execution,
                    incident_id=incident_id,
                    investigation_id=report.investigation_id,
                    run_id=report.run_id,
                    observed_at=occurrence_time(report),
                    confidence=report.confidence,
                    status=report.status,
                    model=self.settings.ollama_model or None,
                    investigation_version=1,
                )
            )
            outcomes.append("created" if new_id else "recurrence")
        return outcomes

    def scoped(self) -> Select[MemoryIncident, int, datetime, datetime]:
        return (
            select(
                MemoryIncident,
                func.count(MemoryOccurrence.execution_key),
                func.min(MemoryOccurrence.observed_at),
                func.max(MemoryOccurrence.observed_at),
            )
            .join(MemoryOccurrence)
            .where(
                MemoryIncident.environment == self.environment,
                MemoryIncident.source == SOURCE,
            )
            .group_by(MemoryIncident.id)
        )

    @staticmethod
    def summarize(row: Any, reason: RetentionReason) -> HistoricalIncident:
        incident, count, first, last = row
        return HistoricalIncident(
            incident_id=incident.id,
            environment=incident.environment,
            source=incident.source,
            dag_id=incident.dag_id,
            task_id=incident.task_id,
            category=incident.category,
            occurrence_count=count,
            first_seen=first,
            last_seen=last,
            reason=reason,
            confirmed_cause=incident.confirmed_cause,
            resolution=incident.resolution,
            confirmed_at=incident.confirmed_at,
        )

    async def related(self, report: InvestigationResult) -> list[HistoricalIncident]:
        start = perf_counter()
        try:
            stamps = fingerprints(report, self.environment)
            exact = [s.exact for s in stamps]
            # HTTP status alone and generic categories lack cross-pipeline specificity.
            specific = [
                s.signature
                for s in stamps
                if ":" in s.signature
                and s.category
                in {
                    "SCHEMA_DRIFT",
                    "BAD_SQL",
                }
            ]
            if not exact:
                EVENTS.labels("miss").inc()
                return []
            query = (
                self.scoped()
                .where(
                    MemoryIncident.version == VERSION,
                    or_(
                        MemoryIncident.fingerprint.in_(exact),
                        MemoryIncident.signature.in_(specific),
                    ),
                    ~and_(
                        MemoryIncident.dag_id == report.dag_id,
                        MemoryOccurrence.run_id == report.run_id,
                    ),
                    MemoryOccurrence.observed_at <= occurrence_time(report),
                )
                .order_by(
                    MemoryIncident.fingerprint.in_(exact).desc(),
                    MemoryIncident.confirmed_at.is_not(None).desc(),
                    func.count(MemoryOccurrence.execution_key).desc(),
                    func.max(MemoryOccurrence.observed_at).desc(),
                    MemoryIncident.id,
                )
                .limit(self.settings.memory_limit)
            )
            async with AsyncSession(self.engine) as db:
                await restrict_memory_session(db)
                rows = await db.execute(query)
                result = [
                    self.summarize(
                        row,
                        "exact_signature"
                        if row[0].fingerprint in exact
                        else "specific_shared_signature",
                    )
                    for row in rows
                ]
            EVENTS.labels("hit" if result else "miss").inc()
            EVENTS.labels("relevant").inc(len(result))
            CONTEXT_SIZE.observe(
                sum(len(item.model_dump_json().encode()) for item in result)
            )
            return result
        finally:
            LATENCY.observe(perf_counter() - start)

    async def history(self, dag_id: str | None = None) -> list[HistoricalIncident]:
        query = self.scoped()
        if dag_id:
            query = query.where(MemoryIncident.dag_id == dag_id)
        query = query.order_by(
            func.count(MemoryOccurrence.execution_key).desc(),
            func.max(MemoryOccurrence.observed_at).desc(),
            MemoryIncident.id,
        ).limit(self.settings.memory_limit)
        async with AsyncSession(self.engine) as db:
            await restrict_memory_session(db)
            return [
                self.summarize(row, "incident_history")
                for row in await db.execute(query)
            ]

    async def timeline(self, incident_id: UUID) -> list[Occurrence] | None:
        async with AsyncSession(self.engine) as db:
            await restrict_memory_session(db)
            incident = await self.get_scoped(db, incident_id)
            if incident is None:
                return None
            query = (
                select(MemoryOccurrence)
                .where(MemoryOccurrence.incident_id == incident_id)
                .order_by(MemoryOccurrence.observed_at.desc())
                .limit(20)
            )
            return [
                Occurrence(
                    run_id=row.run_id,
                    investigation_id=row.investigation_id,
                    observed_at=row.observed_at,
                    confidence=row.confidence,
                    status=row.status,
                )
                for row in await db.scalars(query)
            ]

    async def get_scoped(
        self, db: AsyncSession, incident_id: UUID
    ) -> MemoryIncident | None:
        return await db.scalar(
            select(MemoryIncident).where(
                MemoryIncident.id == incident_id,
                MemoryIncident.environment == self.environment,
                MemoryIncident.source == SOURCE,
            )
        )

    async def confirm(self, incident_id: UUID, body: Confirmation) -> bool:
        async with AsyncSession(self.engine) as db, db.begin():
            await restrict_memory_session(db)
            row = await self.get_scoped(db, incident_id)
            if row is None:
                return False
            row.confirmed_cause = body.cause
            row.resolution = body.resolution
            row.confirmed_at = datetime.now(UTC)
            return True

    async def remove(self, incident_id: UUID) -> bool:
        async with AsyncSession(self.engine) as db, db.begin():
            await restrict_memory_session(db)
            row = await self.get_scoped(db, incident_id)
            if row is None:
                return False
            await db.delete(row)
            return True

    async def prune(self) -> None:
        cutoff = datetime.now(UTC) - timedelta(days=self.settings.memory_retention_days)
        scope = select(MemoryIncident.id).where(
            MemoryIncident.environment == self.environment,
            MemoryIncident.source == SOURCE,
        )
        async with AsyncSession(self.engine) as db, db.begin():
            await restrict_memory_session(db)
            await db.execute(
                delete(MemoryOccurrence).where(
                    MemoryOccurrence.incident_id.in_(scope),
                    MemoryOccurrence.observed_at < cutoff,
                )
            )
            await db.execute(
                delete(MemoryIncident).where(
                    MemoryIncident.id.in_(scope),
                    ~exists(
                        select(MemoryOccurrence.execution_key).where(
                            MemoryOccurrence.incident_id == MemoryIncident.id,
                        )
                    ),
                )
            )
