from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from dataops_ai.agents.base import Agent
from dataops_ai.config.settings import Settings
from dataops_ai.tools.registry import ToolRegistry


@dataclass(frozen=True)
class Runtime:
    settings: Settings
    database: AsyncEngine
    agent: Agent
    tools: ToolRegistry
    provider_readiness: Callable[[], Awaitable[str]]


def get_runtime(request: Request) -> Runtime:
    return cast(Runtime, request.app.state.runtime)


RuntimeDependency = Annotated[Runtime, Depends(get_runtime)]
