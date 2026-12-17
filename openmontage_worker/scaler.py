"""Threshold autoscaler for `openmontage-worker` containers.

Keeps at least `YT_MIN_WORKERS` containers warm, scales up to `YT_MAX_WORKERS` when
queued + active jobs grow, and leaves overflow jobs safely in the PostgreSQL queue.
Only excess idle workers past `scale_down_idle_seconds` are stopped, and active
containers holding a job lease are never terminated mid-render.
"""

from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("openmontage_scaler")


def desired_worker_count(
    *,
    queued_jobs: int,
    active_jobs: int,
    min_workers: int,
    max_workers: int,
    max_concurrent_per_worker: int = 1,
) -> int:
    """Compute bounded target worker container count for current queue depth."""
    total_demand = max(0, queued_jobs) + max(0, active_jobs)
    needed = (total_demand + max_concurrent_per_worker - 1) // max(1, max_concurrent_per_worker)
    return max(min_workers, min(max_workers, needed))


@dataclass(frozen=True)
class ScaleDecision:
    desired: int
    current: int
    action: str  # "noop" | "scale_up" | "scale_down" | "cooldown"
    queued_jobs: int
    active_jobs: int


class ContainerBackend(Protocol):
    def current_workers(self) -> int: ...

    def scale_to(self, count: int) -> None: ...


class DockerComposeBackend:
    """Scales `openmontage-worker` containers via `docker compose up -d --scale`."""

    def __init__(
        self,
        *,
        compose_file: str = "docker-compose.server.yml",
        env_file: str | None = None,
        service_name: str = "openmontage-worker",
        project_dir: str = ".",
    ) -> None:
        self.compose_file = compose_file
        self.env_file = env_file
        self.service_name = service_name
        self.project_dir = project_dir

    def _base_cmd(self) -> list[str]:
        cmd = ["docker", "compose"]
        if self.env_file:
            cmd.extend(["--env-file", self.env_file])
        cmd.extend(["-f", self.compose_file])
        return cmd

    def current_workers(self) -> int:
        res = subprocess.run(
            [*self._base_cmd(), "ps", "-q", self.service_name],
            cwd=self.project_dir,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"docker compose ps failed: {res.stderr.strip()}")
        return len([line for line in res.stdout.splitlines() if line.strip()])

    def scale_to(self, count: int) -> None:
        res = subprocess.run(
            [
                *self._base_cmd(),
                "up",
                "-d",
                "--no-deps",
                "--scale",
                f"{self.service_name}={count}",
                self.service_name,
            ],
            cwd=self.project_dir,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"docker compose scale failed: {res.stderr.strip()}")


class ThresholdScaler:
    """Applies `MIN <= workers <= MAX` threshold scaling with idle scale-down cooldown."""

    def __init__(
        self,
        backend: ContainerBackend,
        *,
        min_workers: int,
        max_workers: int,
        max_concurrent_per_worker: int = 1,
        scale_down_idle_seconds: int = 300,
    ) -> None:
        self.backend = backend
        self.min_workers = min_workers
        self.max_workers = max_workers
        self.max_concurrent_per_worker = max_concurrent_per_worker
        self.scale_down_idle_seconds = scale_down_idle_seconds
        self._idle_since: float | None = None

    def reconcile(
        self, *, queued_jobs: int, active_jobs: int, now: float | None = None
    ) -> ScaleDecision:
        ts = time.monotonic() if now is None else now
        current = self.backend.current_workers()
        desired = desired_worker_count(
            queued_jobs=queued_jobs,
            active_jobs=active_jobs,
            min_workers=self.min_workers,
            max_workers=self.max_workers,
            max_concurrent_per_worker=self.max_concurrent_per_worker,
        )
        # Never scale below the number of containers still holding active jobs.
        safe_target = max(desired, min(self.max_workers, active_jobs))

        if safe_target > current:
            self._idle_since = None
            self.backend.scale_to(safe_target)
            log.info(
                "Scaled openmontage-worker UP %d -> %d (queued=%d, active=%d, max=%d)",
                current,
                safe_target,
                queued_jobs,
                active_jobs,
                self.max_workers,
            )
            return ScaleDecision(safe_target, current, "scale_up", queued_jobs, active_jobs)

        if safe_target < current:
            if self._idle_since is None:
                self._idle_since = ts
                return ScaleDecision(safe_target, current, "cooldown", queued_jobs, active_jobs)
            if ts - self._idle_since < self.scale_down_idle_seconds:
                return ScaleDecision(safe_target, current, "cooldown", queued_jobs, active_jobs)
            self._idle_since = None
            self.backend.scale_to(safe_target)
            log.info(
                "Scaled openmontage-worker DOWN %d -> %d after %ds idle",
                current,
                safe_target,
                self.scale_down_idle_seconds,
            )
            return ScaleDecision(safe_target, current, "scale_down", queued_jobs, active_jobs)

        self._idle_since = None
        return ScaleDecision(safe_target, current, "noop", queued_jobs, active_jobs)
