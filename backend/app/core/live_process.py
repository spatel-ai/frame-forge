"""Run a subprocess and show its output in the terminal while it runs (D-091).

Every stdout/stderr line is logged as it arrives (or handed to a callback), a heartbeat line is
logged while the process is quiet, and the full output is still returned for the caller to parse.
Works the same on macOS, Linux and Windows: pipes plus reader threads, no shell, no select().

Standard library only; `openmontage_worker/live_process.py` is an identical copy.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

_MAX_LINE = 400
_ERROR_WORDS = re.compile(r"\b(error|exception|traceback|fatal|failed)\b", re.IGNORECASE)
_WARN_WORDS = re.compile(r"\bwarn(ing)?\b", re.IGNORECASE)


class ProcessStopped(Exception):
    """The caller's `stop` was set, so the process was killed."""


@dataclass(frozen=True)
class LiveResult:
    returncode: int
    stdout: str
    stderr: str
    seconds: float


def _level_for(line: str, default: int) -> int:
    if _ERROR_WORDS.search(line):
        return logging.ERROR
    if _WARN_WORDS.search(line):
        return logging.WARNING
    return default


def _kill(proc: subprocess.Popen[str]) -> None:
    """Kill the process. On Windows also its children: npm's `claude.cmd` is only a shell around
    the real program, which would go on using Claude."""
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603 - fixed arguments, no shell
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],  # noqa: S607
            capture_output=True,
            check=False,
        )
    proc.kill()


def run_live(
    args: Sequence[str],
    *,
    label: str,
    logger: logging.Logger,
    timeout_seconds: float,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    input_text: str | None = None,
    on_stdout_line: Callable[[str], None] | None = None,
    log_stdout: bool = True,
    heartbeat_seconds: float = 10.0,
    stop: threading.Event | None = None,
) -> LiveResult:
    """Run `args`, streaming output to `logger` as `<label> | <line>`.

    stdout lines go to `on_stdout_line` when given (the caller decides what is safe to log),
    otherwise they are logged at INFO when `log_stdout`. stderr lines are always logged: ERROR or
    WARNING when they say so, else INFO. Raises FileNotFoundError if the program is missing and
    subprocess.TimeoutExpired (after killing it) on timeout, or ProcessStopped once `stop` is set.
    """
    if stop is not None and stop.is_set():
        raise ProcessStopped(label)
    started = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 - argument list, no shell
        list(args),
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        cwd=str(cwd) if cwd is not None else None,
        env=dict(env) if env is not None else None,
    )
    out_lines: list[str] = []
    err_lines: list[str] = []
    last_output = [time.monotonic()]

    def pump_stdout() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            out_lines.append(line)
            last_output[0] = time.monotonic()
            if on_stdout_line is not None:
                try:
                    on_stdout_line(line)
                except Exception:  # a display problem must never break the run
                    logger.debug("%s | could not display a stdout line", label, exc_info=True)
            elif log_stdout and line.strip():
                logger.info("%s | %s", label, line[:_MAX_LINE])

    def pump_stderr() -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            line = raw.rstrip("\r\n")
            err_lines.append(line)
            last_output[0] = time.monotonic()
            if line.strip():
                logger.log(_level_for(line, logging.INFO), "%s | %s", label, line[:_MAX_LINE])

    def feed_stdin() -> None:
        assert proc.stdin is not None
        try:
            proc.stdin.write(input_text or "")
        except (BrokenPipeError, OSError):
            pass
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass

    threads = [
        threading.Thread(target=pump_stdout, daemon=True),
        threading.Thread(target=pump_stderr, daemon=True),
    ]
    if input_text is not None:
        threads.append(threading.Thread(target=feed_stdin, daemon=True))
    for t in threads:
        t.start()

    deadline = started + timeout_seconds
    next_beat = started + heartbeat_seconds
    while proc.poll() is None:
        now = time.monotonic()
        if now >= deadline:
            _kill(proc)
            proc.wait()
            for t in threads:
                t.join(timeout=2)
            logger.error("%s | stopped after %.0fs (time limit)", label, now - started)
            raise subprocess.TimeoutExpired(list(args), timeout_seconds)
        if stop is not None and stop.is_set():
            _kill(proc)
            proc.wait()
            for t in threads:
                t.join(timeout=2)
            logger.info("%s | stopped after %.0fs (no longer needed)", label, now - started)
            raise ProcessStopped(label)
        if heartbeat_seconds > 0 and now >= next_beat:
            if now - last_output[0] >= heartbeat_seconds:
                logger.info("%s | still running (%.0fs)", label, now - started)
            next_beat = now + heartbeat_seconds
        time.sleep(0.2)
    for t in threads:
        t.join(timeout=5)
    return LiveResult(
        returncode=proc.returncode,
        stdout="\n".join(out_lines),
        stderr="\n".join(err_lines),
        seconds=time.monotonic() - started,
    )
