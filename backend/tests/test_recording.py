"""Recording intake (T-573, R-91): small ffmpeg-generated clips, no network, no database.

Tests that need a codec the local ffmpeg lacks are skipped with the reason.
"""

import asyncio
import os
import shutil
import subprocess
import tempfile
import wave
from io import BytesIO
from pathlib import Path

import pytest

from app.media import recording
from app.media.recording import (
    PreparedRecording,
    RecordingError,
    RecordingToolMissing,
    prepare_recording,
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are needed for the recording tests",
)

MIN_S, MAX_S, MAX_BYTES = 1.0, 5.0, 1_000_000


def _encoders() -> str:
    if shutil.which("ffmpeg") is None:
        return ""
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, check=False
    )
    return out.stdout


ENCODERS = _encoders()


def needs(encoder: str) -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        encoder not in ENCODERS, reason=f"local ffmpeg has no {encoder} encoder"
    )


def ffmpeg(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args],
        check=True,
        stdin=subprocess.DEVNULL,
    )


def make_audio(path: Path, seconds: float, codec: str, *, rate: int = 44100, ac: int = 2) -> bytes:
    ffmpeg(
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration={seconds}",
        "-ac", str(ac), "-c:a", codec, str(path),
    )  # fmt: skip
    return path.read_bytes()


def run(data: bytes, **kw: float) -> PreparedRecording:
    args = {"min_seconds": MIN_S, "max_seconds": MAX_S, "max_bytes": MAX_BYTES, **kw}
    return asyncio.run(prepare_recording(data, **args))  # type: ignore[arg-type]


def refused(data: bytes, code: str, **kw: float) -> None:
    with pytest.raises(RecordingError) as info:
        run(data, **kw)
    assert info.value.code == code
    assert info.value.message


def assert_wav(result: PreparedRecording, seconds: float) -> None:
    assert result.extension == "wav"
    with wave.open(BytesIO(result.data), "rb") as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, 24000, 2)
    assert result.duration_seconds == pytest.approx(seconds, abs=0.15)


@pytest.fixture(autouse=True)
def private_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point temporary files at an empty folder so leftovers are visible."""
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@needs("libopus")
def test_webm_opus(tmp_path: Path, private_tmp: Path) -> None:
    assert_wav(run(make_audio(tmp_path / "a.webm", 2.0, "libopus")), 2.0)
    assert os.listdir(private_tmp) == []


@needs("aac")
def test_mp4_aac(tmp_path: Path) -> None:
    assert_wav(run(make_audio(tmp_path / "a.mp4", 2.0, "aac")), 2.0)


@needs("aac")
def test_m4a(tmp_path: Path) -> None:
    assert_wav(run(make_audio(tmp_path / "a.m4a", 1.5, "aac")), 1.5)


def test_wav_mono_other_rate(tmp_path: Path) -> None:
    assert_wav(run(make_audio(tmp_path / "a.wav", 1.5, "pcm_s16le", rate=16000, ac=1)), 1.5)


@needs("libmp3lame")
def test_mp3(tmp_path: Path) -> None:
    assert_wav(run(make_audio(tmp_path / "a.mp3", 1.5, "libmp3lame")), 1.5)


@needs("libvorbis")
def test_ogg(tmp_path: Path) -> None:
    assert_wav(run(make_audio(tmp_path / "a.ogg", 1.5, "libvorbis")), 1.5)


@needs("aac")
def test_video_with_audio_keeps_only_audio(tmp_path: Path) -> None:
    path = tmp_path / "v.mp4"
    ffmpeg(
        "-f", "lavfi", "-i", "color=c=red:s=64x64:r=10:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "mpeg4", "-c:a", "aac", str(path),
    )  # fmt: skip
    assert_wav(run(path.read_bytes()), 2.0)


def test_metadata_is_stripped(tmp_path: Path) -> None:
    path = tmp_path / "m.wav"
    ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=1.5",
        "-metadata", "title=SecretTitle", str(path),
    )  # fmt: skip
    assert b"SecretTitle" in path.read_bytes()
    assert b"SecretTitle" not in run(path.read_bytes()).data


def test_random_bytes_not_audio() -> None:
    refused(os.urandom(4000), "recording_not_audio")


def test_png_not_audio(tmp_path: Path) -> None:
    png = tmp_path / "i.png"
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=32x32:d=1", "-frames:v", "1", str(png))
    refused(png.read_bytes(), "recording_not_audio")


@pytest.mark.parametrize(
    "playlist",
    [
        b"ffconcat version 1.0\nfile '/etc/hosts'\n",
        b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile:///etc/hosts\n#EXT-X-ENDLIST\n",
    ],
    ids=["ffconcat", "hls"],
)
def test_playlists_are_refused(playlist: bytes) -> None:
    """T-582 F3: only whitelisted audio containers are opened; a playlist never reads other
    files."""
    refused(playlist, "recording_not_audio")


def test_both_tools_get_the_format_whitelist_before_the_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-582 F3: the playlist refusal above must not rest on one ffmpeg build's defaults."""
    calls: list[list[str]] = []
    real = recording._run

    def spy(cmd: list[str], timeout: int):  # type: ignore[no-untyped-def]
        calls.append(cmd)
        return real(cmd, timeout)

    monkeypatch.setattr(recording, "_run", spy)
    run(make_audio(tmp_path / "a.wav", 1.5, "pcm_s16le"))
    assert len(calls) == 2
    for cmd in calls:
        at = cmd.index("-format_whitelist")
        assert cmd[at + 1] == recording.FORMAT_WHITELIST
        source = next(i for i, arg in enumerate(cmd) if arg.endswith("input.audio"))
        assert at < source


def test_missing_ffmpeg_raises_tool_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T-582 F2: a server without ffprobe/ffmpeg is a server problem, not a bad recording."""
    data = make_audio(tmp_path / "a.wav", 1.5, "pcm_s16le")
    monkeypatch.setattr(recording.shutil, "which", lambda _name: None)
    with pytest.raises(RecordingToolMissing):
        run(data)


def test_empty_not_audio() -> None:
    refused(b"", "recording_not_audio")


def test_too_large(tmp_path: Path) -> None:
    data = make_audio(tmp_path / "a.wav", 1.5, "pcm_s16le")
    refused(data, "recording_too_large", max_bytes=len(data) - 1)
    assert run(data, max_bytes=len(data)).duration_seconds > 0


def test_too_short(tmp_path: Path) -> None:
    refused(make_audio(tmp_path / "a.wav", 0.4, "pcm_s16le"), "recording_too_short")


def test_too_long(tmp_path: Path) -> None:
    data = make_audio(tmp_path / "a.wav", 9.0, "pcm_s16le", rate=8000, ac=1)
    refused(data, "recording_too_long")


def test_no_audio_stream(tmp_path: Path) -> None:
    path = tmp_path / "silent.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=64x64:r=10:d=2", "-c:v", "mpeg4", str(path))
    refused(path.read_bytes(), "recording_not_audio")


def test_no_temp_files_left_after_refusal(tmp_path: Path, private_tmp: Path) -> None:
    refused(os.urandom(2000), "recording_not_audio")
    refused(make_audio(tmp_path / "a.wav", 0.3, "pcm_s16le"), "recording_too_short")
    assert os.listdir(private_tmp) == []
