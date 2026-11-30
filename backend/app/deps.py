"""FastAPI dependencies shared by the routers."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.metrics import ResourceMonitor
from app.streaming.supervisor import StreamSupervisor


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_supervisor(request: Request) -> StreamSupervisor | None:
    """None when streaming is disabled (STREAMING_ENABLED=false, used by the API tests)."""
    return request.app.state.supervisor


def get_monitor(request: Request) -> ResourceMonitor:
    return request.app.state.monitor


SessionDep = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
SupervisorDep = Annotated[StreamSupervisor | None, Depends(get_supervisor)]
MonitorDep = Annotated[ResourceMonitor, Depends(get_monitor)]
