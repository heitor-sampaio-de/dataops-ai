from datetime import UTC, datetime

from pydantic import BaseModel

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.tools.base import NoArguments, Tool, ToolContext, ToolSpec


class CurrentTime(BaseModel):
    timestamp: datetime


class CurrentTimeTool(Tool[NoArguments]):
    spec = ToolSpec(
        name="current_time",
        description="Read the actual current date and time in UTC",
        risk_level=RiskLevel.READ_ONLY,
        scope="LOCAL_RUNTIME_CLOCK",
        data_available=("utc_date", "utc_time"),
    )
    arguments_model = NoArguments

    async def execute(
        self, context: ToolContext, arguments: NoArguments
    ) -> CurrentTime:
        return CurrentTime(timestamp=datetime.now(UTC))
