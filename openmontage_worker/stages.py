"""The six stages of a YouTube job, logged in order with their timing (D-093).

Every stage logs a `started` line and then either `done in Ns: <result>` or
`FAILED after Ns`, so the log reads top to bottom as one job moving through:

    youtube <id> | [1/6] PLAN      | started: animated-explainer, standard, English, 30s
    youtube <id> | [1/6] PLAN      | done in 23.2s: 8 scenes (Claude, $0.0432)
    ...
    youtube <id> | SUMMARY | plan 23s, voiceover 1s, animation 939s, ... | total 1205s

A failure line names only the error type: error texts can quote the page (D-092); the worker's
own FAILED line keeps the full reason.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

log = logging.getLogger("openmontage_worker")

STAGES = ("PLAN", "VOICEOVER", "ANIMATION", "RENDER", "REVIEW", "SAVE")
_WIDTH = max(len(s) for s in STAGES)


def file_note(path: Path) -> str:
    """`name 12.5 MB` for a file the stage produced, or `name missing`."""
    if not path.is_file():
        return f"{path.name} missing"
    size = path.stat().st_size
    if size >= 1024 * 1024:
        return f"{path.name} {size / (1024 * 1024):.1f} MB"
    return f"{path.name} {max(1, round(size / 1024))} KB"


class StageLog:
    """Logs each stage of one job and keeps how long each took, for the summary line."""

    def __init__(self, job_id: object) -> None:
        self.tag = f"youtube {job_id}"
        self.seconds: dict[str, float] = {}
        self.started = time.monotonic()
        self._note = ""

    def _head(self, name: str) -> str:
        return f"{self.tag} | [{STAGES.index(name) + 1}/{len(STAGES)}] {name:<{_WIDTH}}"

    def note(self, text: str) -> None:
        """What the running stage produced; shown on its `done` line."""
        self._note = text

    def skip(self, name: str, reason: str) -> None:
        log.info("%s | skipped: %s", self._head(name), reason)

    @contextmanager
    def stage(self, name: str, detail: str = "") -> Iterator[StageLog]:
        head = self._head(name)
        log.info("%s | started%s", head, f": {detail}" if detail else "")
        self._note = ""
        began = time.monotonic()
        try:
            yield self
        except BaseException as exc:
            spent = time.monotonic() - began
            self.seconds[name] = self.seconds.get(name, 0.0) + spent
            log.error("%s | FAILED after %.1fs (%s)", head, spent, type(exc).__name__)
            raise
        spent = time.monotonic() - began
        self.seconds[name] = self.seconds.get(name, 0.0) + spent
        log.info("%s | done in %.1fs%s", head, spent, f": {self._note}" if self._note else "")

    def summary(self, outcome: str, cost_usd: float | None = None) -> None:
        parts = ", ".join(
            f"{name.lower()} {self.seconds[name]:.0f}s" for name in STAGES if name in self.seconds
        )
        log.info(
            "%s | SUMMARY | %s | %s | total %.0fs%s",
            self.tag,
            outcome,
            parts or "no stage ran",
            time.monotonic() - self.started,
            f", cost ${cost_usd:.4f}" if cost_usd is not None else "",
        )
