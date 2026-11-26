from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dataops_ai.db.models import IncidentRecord
from dataops_ai.incidents.models import Incident


class IncidentService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def get(self, incident_id: UUID) -> Incident | None:
        async with self.sessions() as session:
            record = await session.get(IncidentRecord, incident_id)
            return Incident.model_validate(record) if record else None
