"""A still picture of one scene of a finished YouTube video, for the edit page (D-106).

ffmpeg takes one frame and scales it to 480 px wide. The source is the local video file, or the
storage's signed link when the video is kept in S3 (D-068; the worker then deletes the local copy,
D-075). The link is passed as an argument, never through a shell, and is never logged.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

WIDTH = 480
TIMEOUT_SECONDS = 30


def make_scene_picture(
    source: str, at_seconds: float, out: Path, *, from_end: bool = False
) -> bool:
    """Write a JPEG of the frame at `at_seconds` (or that long before the end, with `from_end`)
    to `out`. False when it could not be made."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        log.warning("scene picture | ffmpeg not found")
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f".{out.stem}-{uuid.uuid4().hex}.jpg")
    cmd = [
        ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-threads", "1",
        "-sseof" if from_end else "-ss",
        f"{-max(0.05, at_seconds):.3f}" if from_end else f"{max(0.0, at_seconds):.3f}",
        "-i", source,
        "-frames:v", "1", "-vf", f"scale={WIDTH}:-2", "-q:v", "5", str(partial),
    ]  # fmt: skip
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT_SECONDS, check=False)
        if done.returncode != 0 or not partial.is_file() or partial.stat().st_size == 0:
            log.warning(
                "scene picture | ffmpeg could not take the frame (exit %s)", done.returncode
            )
            return False
        os.replace(partial, out)
        return True
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("scene picture | ffmpeg failed: %s", type(exc).__name__)
        return False
    finally:
        partial.unlink(missing_ok=True)
