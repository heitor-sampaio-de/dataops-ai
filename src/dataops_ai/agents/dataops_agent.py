import re
from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID

from dataops_ai.agents.base import AgentRequest, AgentResponse
from dataops_ai.llm.base import LLMProvider
from dataops_ai.llm.models import Message
from dataops_ai.tools.base import ToolContext
from dataops_ai.tools.builtin.current_time import CurrentTime
from dataops_ai.tools.builtin.system_info import SystemInfo
from dataops_ai.tools.registry import ToolRegistry

SYSTEM_INFO_QUESTION = re.compile(
    r"\b(?:hostname|host name|operating system|system info(?:rmation)?|"
    r"python version|version of python|cpu architecture|machine architecture|"
    r"what (?:machine|host|hardware|os|architecture|system)\b|"
    r"what (?:are you|is this (?:service|app)) running on|"
    r"(?:which|what) (?:computer|server) (?:are you|is this|do you)|"
    r"(?:qual|que) (?:é o |é a )?(?:máquina|computador|"
    r"sistema operacional|arquitetura)|"
    r"versão do python)\b",
    re.IGNORECASE,
)
CURRENT_TIME_QUESTION = re.compile(
    r"\b(?:current (?:utc )?(?:time|date)|"
    r"what(?:'s| is) the (?:utc )?time|what time is it|today's date|"
    r"what(?:'s| is) (?:today's|the) date|"
    r"que horas são|hora atual|data atual|horário atual|que dia é hoje)\b",
    re.IGNORECASE,
)
SYSTEM_PROMPT = (
    "You are DataOps AI, a local Data Platform Engineering assistant. "
    "The deployed foundation consists of a FastAPI API, a CLI, PostgreSQL for "
    "the foundation schema, and a configured language model. "
    "Pipeline management, monitoring, and log or metadata inspection are planned. "
    "Do not invent facts about the host, deployment, pipelines, logs, or database. "
    "If you lack verified information, say so. Do not claim to have inspected a system "
    "or executed a change."
)


class DataOpsAgent:
    def __init__(self, provider: LLMProvider, tools: ToolRegistry) -> None:
        self.provider = provider
        self.tools = tools

    async def ask(self, request: AgentRequest, request_id: UUID) -> AgentResponse:
        start = perf_counter()
        timestamp = datetime.now(UTC)
        context = ToolContext(request_id=request_id)
        tools_called: list[str] = []
        facts: list[str] = []

        if SYSTEM_INFO_QUESTION.search(request.message):
            info = SystemInfo.model_validate(
                await self.tools.execute("system_info", context, {})
            )
            tools_called.append("system_info")
            facts.append(
                f"Hostname: {info.hostname}. "
                f"Operating system: {info.operating_system}. "
                f"Architecture: {info.architecture}. Python: {info.python_version}."
            )
        if CURRENT_TIME_QUESTION.search(request.message):
            current = CurrentTime.model_validate(
                await self.tools.execute("current_time", context, {})
            )
            tools_called.append("current_time")
            facts.append(f"Current UTC time: {current.timestamp.isoformat()}.")

        model = None
        if facts:
            answer = "\n".join(facts)
        else:
            response = await self.provider.chat(
                [
                    Message(role="system", content=SYSTEM_PROMPT),
                    Message(role="user", content=request.message),
                ]
            )
            answer, model = response.answer, response.model

        return AgentResponse(
            request_id=request_id,
            answer=answer,
            model=model,
            latency_ms=round((perf_counter() - start) * 1000),
            tools_called=tools_called,
            timestamp=timestamp,
        )
