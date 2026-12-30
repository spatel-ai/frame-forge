"""Joining a long video's segments (D-111), and proving that the result is right.

The pictures of the segments are copied, never encoded again; then the master audio, which is all
voice parts end to end, is added once. The checks decode the finished file and compare it with
what every segment task measured when it finished.
"""

from __future__ import annotations

import array
import hashlib
import json
import math
import shutil
import subprocess
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

SAMPLE_RATE = 48_000
_TIMEOUT_SECONDS = 3600


class MergeError(RuntimeError):
    """The segments could not be joined, or the result is not what it must be."""


class SegmentsUnusable(MergeError):
    """These segments must be rendered again; the others are good."""

    def __init__(self, reasons: dict[int, str]) -> None:
        super().__init__("; ".join(f"segment {i}: {r}" for i, r in sorted(reasons.items())))
        self.reasons = reasons


@dataclass(frozen=True)
class Part:
    """One segment as the merge needs it."""

    index: int
    video: Path
    checksum: str
    frame_count: int
    format: dict[str, Any]
    frames_sha256: str
    voice: Path


def _run(tool: str, args: list[str], *, cwd: Path | None = None) -> bytes:
    exe = shutil.which(tool)
    if exe is None:
        raise MergeError(f"{tool} is not installed")
    done = subprocess.run(
        [exe, *args], cwd=cwd, capture_output=True, timeout=_TIMEOUT_SECONDS, check=False
    )
    if done.returncode != 0:
        raise MergeError(f"{tool} failed: {done.stderr.decode(errors='replace')[-800:]}")
    return done.stdout


def ffmpeg(args: list[str], *, cwd: Path | None = None) -> bytes:
    return _run("ffmpeg", ["-hide_banner", "-v", "error", "-nostdin", "-y", *args], cwd=cwd)


def file_sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def probe(path: Path) -> dict[str, Any]:
    args = ["-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    return json.loads(_run("ffprobe", args))


def video_format(path: Path) -> dict[str, Any]:
    """What must be equal in all segments for their pictures to be joined without encoding."""
    streams = [s for s in probe(path)["streams"] if s["codec_type"] == "video"]
    if len(streams) != 1:
        raise MergeError(f"{path.name} has {len(streams)} video streams")
    keys = ("codec_name", "profile", "level", "width", "height", "pix_fmt", "r_frame_rate")
    keys += ("time_base", "color_range", "color_space")
    return {k: streams[0].get(k) for k in keys}


def frame_times_and_hashes(path: Path) -> tuple[list[Fraction], list[str]]:
    """The time and the MD5 of every decoded picture. `passthrough`: none added, none dropped."""
    text = ffmpeg(
        ["-i", str(path), "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"]
    ).decode()
    base, times, hashes = Fraction(1), [], []
    for line in text.splitlines():
        if line.startswith("#tb 0:"):
            base = Fraction(line.split(":", 1)[1].strip())
        elif line and line[0] != "#":
            fields = [f.strip() for f in line.split(",")]
            times.append(int(fields[2]) * base)
            hashes.append(fields[-1])
    return times, hashes


def hash_of(hashes: list[str]) -> str:
    return hashlib.sha256("\n".join(hashes).encode()).hexdigest()


def fit_voice(source: Path, target: Path, frame_count: int, fps: int) -> Path:
    """The voice as 48 kHz mono WAV, exactly as long as its segment: silence is added at the end,
    and no speech is cut, because the segment is made at least as long as the voice."""
    samples = frame_count * SAMPLE_RATE // fps
    target.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(
        ["-i", str(source), "-map", "0:a:0", "-c:a", "pcm_s16le", "-af"]
        # Resampled first: the lengths after it count samples of the new rate.
        + [
            f"aresample={SAMPLE_RATE},aformat=sample_fmts=s16:channel_layouts=mono,"
            f"apad=whole_len={samples},atrim=end_sample={samples}",
            str(target),
        ]
    )
    with wave.open(str(target), "rb") as wav:
        if wav.getnframes() != samples:
            raise MergeError(f"the voice has {wav.getnframes()} samples instead of {samples}")
    return target


def finish_segment(rendered: Path, target: Path, frame_count: int, fps: int) -> dict[str, Any]:
    """Take a rendered segment's picture without its sound, check its length, and measure what
    the merge compares later."""
    ffmpeg(["-i", str(rendered), "-map", "0:v:0", "-an", "-c", "copy", str(target)])
    times, hashes = frame_times_and_hashes(target)
    found = video_format(target)
    if Fraction(found["r_frame_rate"]) != fps:
        raise MergeError(f"the segment has {found['r_frame_rate']} frames a second, not {fps}")
    if len(hashes) != frame_count:
        raise MergeError(f"the segment has {len(hashes)} frames instead of {frame_count}")
    if any(b - a != Fraction(1, fps) for a, b in zip(times, times[1:], strict=False)):
        raise MergeError("the segment's frames are not evenly spaced")
    return {"frame_count": frame_count, "format": found, "frames_sha256": hash_of(hashes)}


def check_parts(parts: list[Part]) -> None:
    """Every file must be the one its segment task made, in one common format."""
    bad: dict[int, str] = {}
    for part in parts:
        if not part.video.is_file():
            bad[part.index] = "the file is missing"
        elif file_sha256(part.video) != part.checksum:
            bad[part.index] = "the file was changed or damaged"
    formats = [json.dumps(p.format, sort_keys=True) for p in parts]
    common = max(formats, key=formats.count)
    for part, found in zip(parts, formats, strict=True):
        if found != common:
            bad.setdefault(part.index, "its video format differs from the other segments")
    if bad:
        raise SegmentsUnusable(bad)


def _join_voice(parts: list[Part], target: Path) -> None:
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        for part in parts:
            with wave.open(str(part.voice), "rb") as wav:
                if wav.getparams()[:3] != (1, 2, SAMPLE_RATE):
                    raise MergeError(f"the voice of segment {part.index} has another format")
                out.writeframes(wav.readframes(wav.getnframes()))


def merge(parts: list[Part], work_dir: Path, fps: int) -> tuple[Path, dict[str, Any]]:
    """Join the parts, in the order of their numbers, into `work_dir/final.mp4`. Returns it with
    the report of the checks; raises when one fails."""
    parts = sorted(parts, key=lambda p: p.index)
    if [p.index for p in parts] != list(range(1, len(parts) + 1)) or not parts:
        raise MergeError(f"segments {[p.index for p in parts]} are not a complete video")
    check_parts(parts)
    work_dir.mkdir(parents=True, exist_ok=True)
    # Links or copies with plain names: no path has to be escaped for ffmpeg's list.
    names = []
    for part in parts:
        name = f"part-{part.index:03d}.mp4"
        (work_dir / name).unlink(missing_ok=True)
        try:
            (work_dir / name).hardlink_to(part.video)
        except OSError:
            shutil.copyfile(part.video, work_dir / name)
        names.append(name)
    (work_dir / "parts.txt").write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")
    ffmpeg(
        ["-f", "concat", "-safe", "0", "-i", "parts.txt", "-map", "0:v:0", "-c", "copy"]
        + ["picture.mp4"],
        cwd=work_dir,
    )
    _join_voice(parts, work_dir / "master.wav")
    ffmpeg(
        ["-i", "picture.mp4", "-i", "master.wav", "-map", "0:v:0", "-map", "1:a:0"]
        + ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "final.mp4"],
        cwd=work_dir,
    )
    final = work_dir / "final.mp4"
    return final, check_merged(final, parts, work_dir / "master.wav", fps)


def check_merged(final: Path, parts: list[Part], master: Path, fps: int) -> dict[str, Any]:
    """Frame, duration, sound and boundary checks of the finished video."""
    problems: list[str] = []
    total = sum(p.frame_count for p in parts)
    info = probe(final)
    kinds = sorted(s["codec_type"] for s in info["streams"])
    if kinds != ["audio", "video"]:
        raise MergeError(f"the video has the streams {kinds}")

    times, hashes = frame_times_and_hashes(final)
    if len(hashes) != total:
        problems.append(f"{len(hashes)} frames instead of {total}")
    off = [n for n, t in enumerate(times) if t != Fraction(n, fps)]
    if off:
        problems.append(f"{len(off)} frames are not at their time, first frame {off[0]}")
    # Each segment's frames, all of them, at their place: this covers order and boundaries.
    boundaries, start = [], 0
    for part in parts:
        same = hash_of(hashes[start : start + part.frame_count]) == part.frames_sha256
        if not same:
            problems.append(f"the pictures of segment {part.index} are not at their place")
        boundaries.append({"segment": part.index, "first_frame": start, "frames_equal": same})
        start += part.frame_count

    samples = array.array("h")
    samples.frombytes(
        ffmpeg(["-i", str(final), "-map", "0:a:0", "-f", "s16le", "-c:a", "pcm_s16le", "-"])
    )
    with wave.open(str(master), "rb") as wav:
        original = array.array("h")
        original.frombytes(wav.readframes(wav.getnframes()))
    wanted = total * SAMPLE_RATE // fps
    if len(original) != wanted:
        problems.append(f"the master audio has {len(original)} samples instead of {wanted}")
    # The AAC encoder works in blocks of 1024; a player may give the last one in full.
    if not 0 <= len(samples) - wanted < 1024:
        problems.append(f"the sound has {len(samples)} samples instead of {wanted}")
    for row in boundaries:
        at = row["first_frame"] * SAMPLE_RATE // fps
        row["sound_match"] = match = round(_likeness(samples, original, at), 4)
        if match < 0.9:
            problems.append(f"the sound at the start of segment {row['segment']} is not its own")

    seconds = total / fps
    for stream in info["streams"]:
        if abs(float(stream.get("start_time") or 0)) > 0.001:
            problems.append(f"the {stream['codec_type']} does not start at 0")
        if abs(float(stream["duration"]) - seconds) > 1 / fps:
            problems.append(f"the {stream['codec_type']} lasts {stream['duration']} s")
    if problems:
        raise MergeError("the merged video is wrong: " + "; ".join(problems[:8]))
    return {
        "frame_count": total,
        "duration_seconds": round(seconds, 3),
        "audio_samples": len(samples),
        "boundaries": boundaries,
    }


def _likeness(sound: array.array, master: array.array, around: int) -> float:
    """How alike half a second of both is around one moment: 1 is the same. Silence in both
    counts as the same."""
    first = max(0, around - SAMPLE_RATE // 4)
    b = master[first : around + SAMPLE_RATE // 4]
    a = sound[first : first + len(b)]
    if len(a) != len(b):
        return 0.0
    power_a, power_b = sum(x * x for x in a), sum(x * x for x in b)
    quiet = len(b) * 30**2  # about -60 dB
    if power_a < quiet and power_b < quiet:
        return 1.0
    if not power_a or not power_b:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / math.sqrt(power_a * power_b)
