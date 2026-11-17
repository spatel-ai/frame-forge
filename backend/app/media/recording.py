"""Check and convert a customer's microphone recording (T-573, M5.6).

The bytes come from a browser and are untrusted. Nothing here knows about jobs, the wallet or
settings: bytes in, a clean WAV out, or a `RecordingError` with a code and a plain message.

Rules: ffprobe/ffmpeg get an argument list, never a shell string; the input is written to a
temporary file with a fixed safe name; every subprocess has a timeout; the temporary folder is
removed on every path; metadata is dropped and only the first audio stream is kept.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
import wave
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

PROBE_TIMEOUT_S = 30
CONVERT_TIMEOUT_S = 120

# Only these demuxers may open a customer's upload (browser and common audio containers). Anything
# else, such as a playlist (hls, concat) or an image, is refused before it is parsed.
FORMAT_WHITELIST = "matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,ogg,wav,mp3,aac,flac"

OUTPUT_SAMPLE_RATE = 24000
OUTPUT_CHANNELS = 1

_MESSAGES = {
    "recording_too_large": "The recording is too large. Please record again, a little shorter.",
    "recording_not_audio": "We could not read that recording as audio. Please record again.",
    "recording_too_short": "The recording is too short. Please read the whole script "
    "and record again.",
    "recording_too_long": "The recording is longer than allowed. Shorten the script or read a "
    "little faster, then record again.",
}


class RecordingError(Exception):
    """The recording cannot be used. `code` is stable for the API; `message` is for the customer."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or _MESSAGES[code]
        super().__init__(self.message)


class RecordingToolMissing(RuntimeError):
    """ffprobe or ffmpeg is not installed on the server. Not the customer's fault."""


@dataclass(frozen=True)
class PreparedRecording:
    data: bytes  # WAV, mono, 24 kHz, 16-bit PCM
    extension: str  # always "wav"
    duration_seconds: float


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def _has_audio_stream(source: Path) -> bool:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise RecordingToolMissing("ffprobe is not installed or not on PATH")
    try:
        result = _run(
            [
                ffprobe, "-v", "error", "-format_whitelist", FORMAT_WHITELIST,
                "-select_streams", "a",
                "-show_entries", "stream=codec_type", "-of", "json", str(source),
            ],
            PROBE_TIMEOUT_S,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return False
    if result.returncode != 0:
        return False
    try:
        streams = json.loads(result.stdout or b"{}").get("streams", [])
    except ValueError:
        return False
    return any(s.get("codec_type") == "audio" for s in streams)


def _convert(source: Path, target: Path, max_seconds: float) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RecordingToolMissing("ffmpeg is not installed or not on PATH")
    try:
        result = _run(
            [
                ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-format_whitelist", FORMAT_WHITELIST, "-i", str(source),
                "-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1",
                # Stop one second past the limit: enough to detect "too long", bounded work.
                "-t", f"{max_seconds + 1:.3f}",
                "-ac", str(OUTPUT_CHANNELS), "-ar", str(OUTPUT_SAMPLE_RATE),
                "-c:a", "pcm_s16le", "-f", "wav", str(target),
            ],
            CONVERT_TIMEOUT_S,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return False
    return result.returncode == 0 and target.is_file()


def _wav_seconds(data: bytes) -> float:
    with wave.open(BytesIO(data), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def _prepare(
    data: bytes, min_seconds: float, max_seconds: float, max_bytes: int
) -> PreparedRecording:
    if len(data) > max_bytes:
        raise RecordingError("recording_too_large")
    if not data:
        raise RecordingError("recording_not_audio")
    with tempfile.TemporaryDirectory(prefix="recording-") as folder:
        source = Path(folder) / "input.audio"
        target = Path(folder) / "output.wav"
        source.write_bytes(data)
        if not _has_audio_stream(source):
            raise RecordingError("recording_not_audio")
        if not _convert(source, target, max_seconds):
            raise RecordingError("recording_not_audio")
        wav_bytes = target.read_bytes()
    try:
        seconds = _wav_seconds(wav_bytes)
    except (wave.Error, EOFError, ZeroDivisionError):
        raise RecordingError("recording_not_audio") from None
    if seconds < min_seconds:
        raise RecordingError("recording_too_short")
    if seconds > max_seconds:
        raise RecordingError("recording_too_long")
    return PreparedRecording(data=wav_bytes, extension="wav", duration_seconds=seconds)


async def prepare_recording(
    data: bytes, *, min_seconds: float, max_seconds: float, max_bytes: int
) -> PreparedRecording:
    """Check an uploaded recording and convert it to mono 24 kHz 16-bit WAV.

    Raises RecordingError (too_large, not_audio, too_short, too_long) when it cannot be used, and
    RecordingToolMissing when ffprobe or ffmpeg is not installed.
    The length limits apply to the converted file.
    """
    return await asyncio.to_thread(_prepare, data, min_seconds, max_seconds, max_bytes)
