"""Stage 5 of a YouTube job: a technical review of the finished video (D-093).

Free and local: one `ffprobe` call and one `ffmpeg` decoding pass. It reports what a person
would notice first (wrong size, wrong length, no sound, silent sound, black or frozen picture)
in the worker log and in `review.json` next to the video. It never fails the job and never
changes a charge: a problem is logged as a warning for staff to look at.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("openmontage_worker")

EXPECTED_WIDTH = 1920
EXPECTED_HEIGHT = 1080
# A rendered video may differ from the plan by a frame or two of audio padding.
DURATION_TOLERANCE_SECONDS = 1.0
# ffmpeg detector settings: digital silence, near-black frames, a picture still for 2 s or more.
_SILENCE_DB = -50
_BLACK_MIN_SECONDS = 0.5
_FREEZE_MIN_SECONDS = 2.0
# More than this share of the video black or silent is reported.
_MAX_BLACK_SHARE = 0.10
_MAX_SILENT_SHARE = 0.90
_TIMEOUT_SECONDS = 300

_SILENCE_RE = re.compile(r"silence_duration:\s*([0-9.]+)")
_BLACK_RE = re.compile(r"black_duration:\s*([0-9.]+)")
_FREEZE_RE = re.compile(r"freeze_duration:\s*([0-9.]+)")
# A freeze that lasts to the end of the video logs freeze_start but never a duration (ffmpeg 8,
# checked 2026-12-18), so starts are counted too.
_FREEZE_START_RE = re.compile(r"freeze_start:\s*([0-9.]+)")


@dataclass(frozen=True)
class ReviewCheck:
    name: str
    ok: bool
    detail: str


def _probe(ffprobe: str, path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        return {}
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _detect(ffmpeg: str, path: Path, *, has_audio: bool) -> str:
    """One decoding pass with the black, freeze and (if there is sound) silence detectors."""
    args = [
        ffmpeg,
        "-hide_banner",
        "-nostats",
        "-i",
        str(path),
        "-vf",
        f"blackdetect=d={_BLACK_MIN_SECONDS}:pix_th=0.10,"
        f"freezedetect=n=0.003:d={_FREEZE_MIN_SECONDS}",
    ]
    if has_audio:
        args += ["-af", f"silencedetect=n={_SILENCE_DB}dB:d=1"]
    args += ["-f", "null", "-"]
    proc = subprocess.run(
        args, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS, check=False
    )
    return proc.stderr or ""


def _total(pattern: re.Pattern[str], text: str) -> float:
    return sum(float(m) for m in pattern.findall(text))


def review_video(path: Path, *, expected_seconds: float) -> list[ReviewCheck]:
    """Check the finished video; return one result per check. Never raises for a bad video."""
    ffprobe, ffmpeg = shutil.which("ffprobe"), shutil.which("ffmpeg")
    if ffprobe is None or ffmpeg is None:
        return [ReviewCheck("tools", False, "ffprobe or ffmpeg is not installed; not reviewed")]
    if not path.is_file():
        return [ReviewCheck("file", False, f"{path.name} does not exist")]

    probe = _probe(ffprobe, path)
    streams = [s for s in probe.get("streams") or [] if isinstance(s, dict)]
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        return [ReviewCheck("picture", False, f"{path.name} has no readable video stream")]

    checks: list[ReviewCheck] = []
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    checks.append(
        ReviewCheck(
            "picture",
            (width, height) == (EXPECTED_WIDTH, EXPECTED_HEIGHT),
            f"{width}x{height} {video.get('codec_name')}, {video.get('r_frame_rate')} fps"
            + (
                ""
                if (width, height) == (EXPECTED_WIDTH, EXPECTED_HEIGHT)
                else f" (expected {EXPECTED_WIDTH}x{EXPECTED_HEIGHT})"
            ),
        )
    )
    duration = float((probe.get("format") or {}).get("duration") or 0.0)
    checks.append(
        ReviewCheck(
            "length",
            abs(duration - expected_seconds) <= DURATION_TOLERANCE_SECONDS,
            f"{duration:.1f}s (planned {expected_seconds:.1f}s)",
        )
    )
    checks.append(
        ReviewCheck(
            "sound track",
            audio is not None,
            (
                f"{audio.get('codec_name')}, {audio.get('sample_rate')} Hz"
                if audio is not None
                else "the video has no sound track"
            ),
        )
    )

    detected = _detect(ffmpeg, path, has_audio=audio is not None)
    length = duration or expected_seconds or 1.0
    if audio is not None:
        silent = _total(_SILENCE_RE, detected)
        checks.append(
            ReviewCheck(
                "sound",
                silent / length < _MAX_SILENT_SHARE,
                f"silent for {silent:.1f}s of {length:.1f}s",
            )
        )
    black = _total(_BLACK_RE, detected)
    checks.append(
        ReviewCheck(
            "black frames",
            black / length <= _MAX_BLACK_SHARE,
            f"{black:.1f}s black",
        )
    )
    starts = [float(v) for v in _FREEZE_START_RE.findall(detected)]
    frozen = _total(_FREEZE_RE, detected)
    freezes = len(starts)
    if freezes > len(_FREEZE_RE.findall(detected)):
        frozen += max(0.0, length - starts[-1])  # still until the last frame
    checks.append(
        ReviewCheck(
            "movement",
            freezes == 0,
            "the picture keeps moving"
            if freezes == 0
            else f"{freezes} still stretch(es) of {_FREEZE_MIN_SECONDS:g}s or more, "
            f"{frozen:.1f}s in all",
        )
    )
    return checks


def run_review(path: Path, *, expected_seconds: float, tag: str) -> str:
    """Review, log each check, write review.json beside the video; return a one-line summary.

    A review that cannot run is logged and summarised; it never stops the job.
    """
    try:
        checks = review_video(path, expected_seconds=expected_seconds)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("%s |   review could not run: %s", tag, type(exc).__name__)
        return "not reviewed (the review tools failed)"
    for check in checks:
        if check.ok:
            log.info("%s |   ok    %-12s %s", tag, check.name, check.detail)
        else:
            log.warning("%s |   WARN  %-12s %s", tag, check.name, check.detail)
    try:
        path.with_name("review.json").write_text(
            json.dumps([asdict(c) for c in checks], indent=2), encoding="utf-8"
        )
    except OSError:
        log.warning("%s |   could not write review.json", tag)
    warnings = [c.name for c in checks if not c.ok]
    passed = len(checks) - len(warnings)
    if not warnings:
        return f"{passed} checks passed"
    return f"{passed} passed, {len(warnings)} warning(s): {', '.join(warnings)}"
