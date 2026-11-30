"""CPU and memory figures: the host, this container, the backend and each ffmpeg process."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil

log = logging.getLogger(__name__)

CGROUP_DIR = Path("/sys/fs/cgroup")  # cgroup v2, as seen from inside a container


@dataclass(frozen=True)
class Usage:
    cpu_percent: float  # of one core, like `top`
    rss_bytes: int


@dataclass(frozen=True)
class Sample:
    at: datetime
    host_cpu_percent: float  # of all cores; /proc/stat is not namespaced, so host-wide
    cpu_count: int
    load_average: tuple[float, float, float]
    host_memory_used_bytes: int
    host_memory_total_bytes: int
    container_memory_used_bytes: int | None
    container_memory_limit_bytes: int | None  # None: no limit
    api: Usage  # the API process alone: WebSocket fan-out, HTTP, database writes
    backend: Usage  # the API process plus all its ffmpeg children
    processes: dict[int, Usage]  # ffmpeg children by pid


class ResourceMonitor:
    """Samples /proc at a fixed pace: psutil's cpu_percent() measures since its previous call,
    so the Process objects are kept from one sample to the next."""

    def __init__(self) -> None:
        self._me = psutil.Process()
        self._children: dict[int, psutil.Process] = {}
        self.latest: Sample | None = None
        psutil.cpu_percent()  # the first call only starts the measurement
        self._me.cpu_percent()

    @property
    def processes(self) -> dict[int, Usage]:
        return self.latest.processes if self.latest else {}

    async def run(self, interval_s: float) -> None:
        while True:
            try:
                self.latest = await asyncio.to_thread(self.sample)  # /proc reads block
            except Exception:
                log.exception("resource sampling failed")
            await asyncio.sleep(interval_s)

    def sample(self) -> Sample:
        processes: dict[int, Usage] = {}
        alive: dict[int, psutil.Process] = {}
        for child in self._me.children(recursive=True):
            proc = self._children.get(child.pid, child)
            try:
                with proc.oneshot():
                    processes[proc.pid] = Usage(proc.cpu_percent(), proc.memory_info().rss)
            except psutil.NoSuchProcess:
                continue
            alive[proc.pid] = proc
        self._children = alive

        own = Usage(self._me.cpu_percent(), self._me.memory_info().rss)
        memory = psutil.virtual_memory()
        return Sample(
            at=datetime.now(UTC),
            host_cpu_percent=psutil.cpu_percent(),
            cpu_count=psutil.cpu_count() or 0,
            load_average=psutil.getloadavg(),
            host_memory_used_bytes=memory.total - memory.available,
            host_memory_total_bytes=memory.total,
            container_memory_used_bytes=read_int(CGROUP_DIR / "memory.current"),
            container_memory_limit_bytes=read_int(CGROUP_DIR / "memory.max"),
            api=own,
            backend=Usage(
                own.cpu_percent + sum(u.cpu_percent for u in processes.values()),
                own.rss_bytes + sum(u.rss_bytes for u in processes.values()),
            ),
            processes=processes,
        )


def read_int(path: Path) -> int | None:
    try:
        text = path.read_text().strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None  # memory.max is "max" without a limit
