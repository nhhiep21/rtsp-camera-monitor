import asyncio
from collections import Counter

from fastapi import APIRouter

from app.deps import MonitorDep, SupervisorDep
from app.schemas import (
    BackendMetrics,
    ContainerMetrics,
    GpuMetrics,
    HostMetrics,
    SystemMetrics,
)

router = APIRouter(tags=["system"])

NO_GPU = GpuMetrics(available=False, detail="not used: ffmpeg decodes on the CPU")


@router.get("/api/system/metrics", response_model=SystemMetrics)
async def system_metrics(monitor: MonitorDep, supervisor: SupervisorDep) -> SystemMetrics:
    """CPU and memory of the host, the container, the backend and its ffmpeg processes."""
    sample = monitor.latest or await asyncio.to_thread(monitor.sample)
    workers = supervisor.workers.values() if supervisor else []
    return SystemMetrics(
        sampled_at=sample.at,
        host=HostMetrics(
            cpu_percent=sample.host_cpu_percent,
            cpu_count=sample.cpu_count,
            load_average=sample.load_average,
            memory_used_bytes=sample.host_memory_used_bytes,
            memory_total_bytes=sample.host_memory_total_bytes,
        ),
        container=ContainerMetrics(
            memory_used_bytes=sample.container_memory_used_bytes,
            memory_limit_bytes=sample.container_memory_limit_bytes,
        ),
        backend=BackendMetrics(
            cpu_percent=round(sample.backend.cpu_percent, 1),
            rss_bytes=sample.backend.rss_bytes,
            ffmpeg_processes=len(sample.processes),
        ),
        gpu=NO_GPU,
        channels=dict(Counter(str(worker.state) for worker in workers)),
    )
