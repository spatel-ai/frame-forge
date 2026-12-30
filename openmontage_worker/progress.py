"""Customer-facing progress for a YouTube job (D-101).

The worker shows the customer short, fixed step messages ("Recording the voice", "Rendering the
video"), never its logs: no prompt, script, file path, command or error text reaches them.
Messages are saved on the job row at most every few seconds, by a background thread, so a busy
agent does not write to the database on every step. Progress must never fail a job: a database
error is logged and the video goes on.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

log = logging.getLogger("openmontage_worker")

ProgressFn = Callable[[str], None]

MAX_EVENTS = 40
MAX_TEXT = 120


def no_progress(_message: str) -> None:
    """The progress sink for code run outside the worker (tests, scripts)."""


class JobProgress:
    """Collects a job's step messages and saves them on its row while this worker holds it."""

    def __init__(
        self,
        engine: Engine,
        job_id: str,
        worker_id: str,
        *,
        attempt: int | None = None,
        min_interval_seconds: float = 3.0,
    ) -> None:
        self._engine = engine
        self._job_id = job_id
        self._worker_id = worker_id
        self._attempt = attempt
        self._interval = min_interval_seconds
        self._events: list[dict[str, str]] = []
        self._lock = threading.Lock()
        self._dirty = False
        self._last_write = float("-inf")
        self._closed = threading.Event()
        self._flusher = threading.Thread(target=self._flush_loop, daemon=True)
        self._flusher.start()

    @property
    def events(self) -> list[dict[str, str]]:
        with self._lock:
            return [dict(e) for e in self._events]

    def __call__(self, message: str) -> None:
        message = " ".join(str(message).split())[:MAX_TEXT]
        if not message:
            return
        with self._lock:
            # An agent goes back and forth between a few steps; each is listed once, when it
            # first started, so the newest line is the furthest step reached.
            if any(e["text"] == message for e in self._events):
                return
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._events.append({"at": at, "text": message})
            # The first step is the job's start time on the card; never drop it.
            del self._events[1 : -(MAX_EVENTS - 1)]
            self._dirty = True
            if time.monotonic() - self._last_write >= self._interval:
                self._write_locked()

    def flush(self) -> None:
        with self._lock:
            if self._dirty:
                self._write_locked()

    def close(self) -> None:
        """Save what is left and stop the background thread."""
        self._closed.set()
        self._flusher.join(timeout=2)
        self.flush()

    def _flush_loop(self) -> None:
        while not self._closed.wait(self._interval):
            self.flush()

    def _write_locked(self) -> None:
        self._dirty = False
        self._last_write = time.monotonic()
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        UPDATE youtube_jobs SET progress = CAST(:progress AS JSON)
                        WHERE id = :job_id AND worker_id = :worker_id
                          AND attempts = COALESCE(CAST(:attempt AS INTEGER), attempts)
                        """
                    ),
                    {
                        "progress": json.dumps(self._events),
                        "job_id": self._job_id,
                        "worker_id": self._worker_id,
                        "attempt": self._attempt,
                    },
                )
        except Exception:
            log.exception("youtube %s | could not save progress", self._job_id)


_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_CODE_SUFFIXES = (".tsx", ".ts", ".jsx", ".js", ".css")


def agent_step_message(part: dict[str, Any]) -> str:
    """The customer's message for one agent tool call. Reads the tool's input only to choose a
    fixed message; nothing from it is shown."""
    name = str(part.get("name") or "")
    raw = part.get("input")
    params: dict[str, Any] = raw if isinstance(raw, dict) else {}
    path = str(params.get("file_path") or params.get("path") or "").lower()
    if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        if path.endswith((".glsl", ".frag", ".vert")) or "shader" in path:
            return "Building the 3D scene"
        if path.endswith(_CODE_SUFFIXES):
            return "Animating the scenes"
        return "Planning the scenes"
    if name == "Read":
        if path.endswith(_IMAGE_SUFFIXES):
            return "Reviewing the frames"
        return "Studying the style guides"
    if name in ("Glob", "Grep", "LS"):
        return "Studying the style guides"
    if name == "TodoWrite":
        return "Planning the scenes"
    if name in ("WebSearch", "WebFetch"):
        return "Researching the topic"
    if name == "Bash":
        command = str(params.get("command") or "").lower()
        if "remotion render" in command:
            return "Rendering the video"
        if "remotion still" in command:
            return "Rendering a preview frame"
        if "ffprobe" in command or "ffmpeg" in command:
            return "Checking the video"
        if "tsc" in command or "eslint" in command:
            return "Checking the animation code"
    return "Working on the video"
