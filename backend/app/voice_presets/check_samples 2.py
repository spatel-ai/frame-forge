"""Verify voice sample WAV clips against configuration and write a listening sheet."""

from __future__ import annotations

import argparse
import csv
import json
import math
import struct
import sys
import wave
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from app.core.config import Settings

DEFAULT_SILENCE_THRESHOLD_DB = -40.0
MIN_DBFS = -120.0
VERDICT_CHOICES = "pending (correct / wrong voice / distorted / wrong language)"
MOCK_VERDICT = "tone only, not quality evidence"


@dataclass(frozen=True)
class ExpectedVoice:
    id: str
    name: str
    gender: str
    languages: tuple[str, ...]


@dataclass(frozen=True)
class ClipCheckResult:
    voice_id: str
    voice_name: str
    gender: str
    language: str
    file_path: str
    config_match: bool
    exists: bool
    opens: bool
    sample_rate: int | None
    channels: int | None
    sample_width: int | None
    duration_seconds: float | None
    peak_dbfs: float | None
    silent: bool
    passed: bool
    error: str | None = None


@dataclass(frozen=True)
class MismatchIssue:
    kind: str
    path: str
    detail: str


@dataclass(frozen=True)
class SampleCheckReport:
    samples_dir: str
    config_source: str
    silence_threshold_db: float
    expected_count: int
    passed_count: int
    failed_count: int
    mismatch_count: int
    clips: tuple[ClipCheckResult, ...]
    mismatches: tuple[MismatchIssue, ...]

    @property
    def ok(self) -> bool:
        return self.failed_count == 0 and self.mismatch_count == 0


def expected_catalogue_from_settings(settings: Settings) -> list[ExpectedVoice]:
    """Build the expected voice catalogue directly from application settings."""
    languages = tuple(settings.languages)
    return [
        ExpectedVoice(
            id=preset.id,
            name=preset.name,
            gender=preset.gender,
            languages=languages,
        )
        for preset in settings.voice_presets
    ]


def expected_catalogue_from_config_payload(payload: dict[str, Any]) -> list[ExpectedVoice]:
    """Parse the expected voice catalogue from a GET /api/v1/config response payload."""
    default_languages = tuple(str(lang) for lang in payload.get("languages", []))
    voice_options = payload.get("voice_options") or {}
    presets = voice_options.get("presets") or []
    result: list[ExpectedVoice] = []
    for item in presets:
        langs_raw = item.get("languages") or default_languages
        result.append(
            ExpectedVoice(
                id=str(item["id"]),
                name=str(item.get("name", item["id"])),
                gender=str(item.get("gender", "")),
                languages=tuple(str(lang) for lang in langs_raw),
            )
        )
    return result


def load_catalogue_from_url(config_url: str, timeout: float = 10.0) -> list[ExpectedVoice]:
    """Fetch GET /api/v1/config over HTTP and parse the voice catalogue."""
    response = httpx.get(config_url, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("Config endpoint did not return a JSON object")
    catalogue = expected_catalogue_from_config_payload(payload)
    if not catalogue:
        raise ValueError("Config endpoint returned zero voice presets")
    return catalogue


def _peak_normalized_amplitude(frames: bytes, sample_width: int) -> float:
    if not frames:
        return 0.0
    if sample_width == 1:
        return max(abs(byte - 128) for byte in frames) / 128.0
    if sample_width == 2:
        count = len(frames) // 2
        if count == 0:
            return 0.0
        samples = struct.unpack(f"<{count}h", frames[: count * 2])
        return max(abs(sample) for sample in samples) / 32768.0
    if sample_width == 3:
        usable = (len(frames) // 3) * 3
        if usable == 0:
            return 0.0
        peak = 0
        for offset in range(0, usable, 3):
            val = int.from_bytes(frames[offset : offset + 3], "little", signed=True)
            peak = max(peak, abs(val))
        return peak / 8388608.0
    if sample_width == 4:
        count = len(frames) // 4
        if count == 0:
            return 0.0
        samples = struct.unpack(f"<{count}i", frames[: count * 4])
        return max(abs(sample) for sample in samples) / 2147483648.0
    raise ValueError(f"Unsupported WAV sample width: {sample_width} bytes")


def inspect_wav_clip(
    path: Path,
    *,
    voice: ExpectedVoice,
    language: str,
    config_match: bool,
    silence_threshold_db: float = DEFAULT_SILENCE_THRESHOLD_DB,
) -> ClipCheckResult:
    """Inspect one WAV clip for existence, readability, audio metrics, and silence."""
    if not path.is_file():
        return ClipCheckResult(
            voice_id=voice.id,
            voice_name=voice.name,
            gender=voice.gender,
            language=language,
            file_path=str(path),
            config_match=config_match,
            exists=False,
            opens=False,
            sample_rate=None,
            channels=None,
            sample_width=None,
            duration_seconds=None,
            peak_dbfs=None,
            silent=True,
            passed=False,
            error="missing_file",
        )

    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            sample_rate = wav.getframerate()
            frame_count = wav.getnframes()
            frames = wav.readframes(frame_count)
    except Exception as exc:
        return ClipCheckResult(
            voice_id=voice.id,
            voice_name=voice.name,
            gender=voice.gender,
            language=language,
            file_path=str(path),
            config_match=config_match,
            exists=True,
            opens=False,
            sample_rate=None,
            channels=None,
            sample_width=None,
            duration_seconds=None,
            peak_dbfs=None,
            silent=True,
            passed=False,
            error=f"unreadable_wav: {exc}",
        )

    if sample_rate <= 0 or channels <= 0 or frame_count <= 0:
        return ClipCheckResult(
            voice_id=voice.id,
            voice_name=voice.name,
            gender=voice.gender,
            language=language,
            file_path=str(path),
            config_match=config_match,
            exists=True,
            opens=True,
            sample_rate=sample_rate,
            channels=channels,
            sample_width=sample_width,
            duration_seconds=0.0,
            peak_dbfs=MIN_DBFS,
            silent=True,
            passed=False,
            error="empty_audio",
        )

    duration = round(frame_count / sample_rate, 3)
    try:
        amplitude = min(_peak_normalized_amplitude(frames, sample_width), 1.0)
    except ValueError as exc:
        return ClipCheckResult(
            voice_id=voice.id,
            voice_name=voice.name,
            gender=voice.gender,
            language=language,
            file_path=str(path),
            config_match=config_match,
            exists=True,
            opens=False,
            sample_rate=sample_rate,
            channels=channels,
            sample_width=sample_width,
            duration_seconds=duration,
            peak_dbfs=None,
            silent=True,
            passed=False,
            error=str(exc),
        )

    peak_dbfs = MIN_DBFS if amplitude <= 0.0 else round(20.0 * math.log10(amplitude), 2)
    silent = peak_dbfs < silence_threshold_db
    error: str | None = None
    if not config_match:
        error = "config_mismatch"
    elif silent:
        error = f"silent_below_{silence_threshold_db}_dbfs"

    return ClipCheckResult(
        voice_id=voice.id,
        voice_name=voice.name,
        gender=voice.gender,
        language=language,
        file_path=str(path),
        config_match=config_match,
        exists=True,
        opens=True,
        sample_rate=sample_rate,
        channels=channels,
        sample_width=sample_width,
        duration_seconds=duration,
        peak_dbfs=peak_dbfs,
        silent=silent,
        passed=config_match and not silent,
        error=error,
    )


def find_disk_mismatches(
    samples_dir: Path,
    catalogue: Sequence[ExpectedVoice],
) -> list[MismatchIssue]:
    """Detect extra directories or WAV files that do not match the config catalogue."""
    if not samples_dir.exists():
        return []

    expected_by_id = {voice.id: voice for voice in catalogue}
    issues: list[MismatchIssue] = []

    for entry in sorted(samples_dir.iterdir(), key=lambda p: p.name):
        if entry.is_file():
            issues.append(
                MismatchIssue(
                    kind="unexpected_file",
                    path=str(entry),
                    detail="Top-level file outside voice_id folder",
                )
            )
            continue
        if not entry.is_dir():
            continue
        voice = expected_by_id.get(entry.name)
        if voice is None:
            issues.append(
                MismatchIssue(
                    kind="unknown_voice_id",
                    path=str(entry),
                    detail=f"Voice directory '{entry.name}' is not in config",
                )
            )
            continue
        expected_langs = set(voice.languages)
        for clip in sorted(entry.iterdir(), key=lambda p: p.name):
            if clip.is_dir():
                issues.append(
                    MismatchIssue(
                        kind="unexpected_dir",
                        path=str(clip),
                        detail="Nested directory inside voice folder",
                    )
                )
                continue
            if clip.suffix.lower() != ".wav":
                issues.append(
                    MismatchIssue(
                        kind="unexpected_extension",
                        path=str(clip),
                        detail=f"Non-WAV file '{clip.name}' in voice folder",
                    )
                )
                continue
            if clip.stem not in expected_langs:
                issues.append(
                    MismatchIssue(
                        kind="unknown_language",
                        path=str(clip),
                        detail=f"Language '{clip.stem}' is not configured for '{voice.id}'",
                    )
                )
    return issues


def check_samples(
    samples_dir: Path,
    catalogue: Sequence[ExpectedVoice],
    *,
    config_source: str = "settings",
    silence_threshold_db: float = DEFAULT_SILENCE_THRESHOLD_DB,
    allowed_voice_ids: set[str] | None = None,
    allowed_languages: set[str] | None = None,
) -> SampleCheckReport:
    """Check every expected voice/language clip plus unexpected files on disk."""
    clips: list[ClipCheckResult] = []
    for voice in catalogue:
        for language in voice.languages:
            config_match = (allowed_voice_ids is None or voice.id in allowed_voice_ids) and (
                allowed_languages is None or language in allowed_languages
            )
            clip_path = samples_dir / voice.id / f"{language}.wav"
            clips.append(
                inspect_wav_clip(
                    clip_path,
                    voice=voice,
                    language=language,
                    config_match=config_match,
                    silence_threshold_db=silence_threshold_db,
                )
            )

    mismatches = find_disk_mismatches(samples_dir, catalogue)
    passed_count = sum(1 for clip in clips if clip.passed)
    failed_count = len(clips) - passed_count
    return SampleCheckReport(
        samples_dir=str(samples_dir),
        config_source=config_source,
        silence_threshold_db=silence_threshold_db,
        expected_count=len(clips),
        passed_count=passed_count,
        failed_count=failed_count,
        mismatch_count=len(mismatches),
        clips=tuple(clips),
        mismatches=tuple(mismatches),
    )


def write_listening_sheet_csv(
    report: SampleCheckReport,
    output_path: Path,
    *,
    mock: bool = False,
) -> None:
    """Write a 90-row CSV listening sheet from a sample check report."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    verdict = MOCK_VERDICT if mock else VERDICT_CHOICES
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "row",
                "voice_id",
                "voice_name",
                "gender",
                "language",
                "config_match",
                "exists",
                "opens",
                "sample_rate_hz",
                "duration_s",
                "peak_dbfs",
                "technical_status",
                "verdict",
            ]
        )
        for index, clip in enumerate(report.clips, start=1):
            writer.writerow(
                [
                    index,
                    clip.voice_id,
                    clip.voice_name,
                    clip.gender,
                    clip.language,
                    clip.config_match,
                    clip.exists,
                    clip.opens,
                    clip.sample_rate if clip.sample_rate is not None else "",
                    clip.duration_seconds if clip.duration_seconds is not None else "",
                    clip.peak_dbfs if clip.peak_dbfs is not None else "",
                    "PASS" if clip.passed else f"FAIL ({clip.error})",
                    verdict,
                ]
            )


def write_listening_sheet_markdown(
    report: SampleCheckReport,
    output_path: Path,
    *,
    mock: bool = False,
) -> None:
    """Write a Markdown listening sheet with one row per clip."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    verdict = MOCK_VERDICT if mock else VERDICT_CHOICES
    lines = [
        "# Voice Sample Listening Sheet",
        "",
        f"- **Config source:** `{report.config_source}`",
        f"- **Samples directory:** `{report.samples_dir}`",
        f"- **Silence threshold:** `{report.silence_threshold_db} dBFS`",
        (
            f"- **Technical summary:** `{report.passed_count}/{report.expected_count}` passed, "
            f"`{report.failed_count}` failed, `{report.mismatch_count}` disk mismatches"
        ),
        "- **Allowed verdicts:** `correct` | `wrong voice` | `distorted` | `wrong language`",
        "",
        (
            "| # | Voice ID | Name | Gender | Language | Exists | Opens | "
            "Sample Rate | Duration (s) | Peak (dBFS) | Tech Status | Verdict |"
        ),
        "|---:|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for index, clip in enumerate(report.clips, start=1):
        rate = f"{clip.sample_rate} Hz" if clip.sample_rate is not None else "-"
        duration = f"{clip.duration_seconds:.3f}" if clip.duration_seconds is not None else "-"
        peak = f"{clip.peak_dbfs:.2f}" if clip.peak_dbfs is not None else "-"
        status = "PASS" if clip.passed else f"FAIL ({clip.error})"
        lines.append(
            f"| {index} | `{clip.voice_id}` | {clip.voice_name} | {clip.gender} | "
            f"{clip.language} | {'yes' if clip.exists else 'no'} | "
            f"{'yes' if clip.opens else 'no'} | {rate} | {duration} | {peak} | "
            f"{status} | {verdict} |"
        )
    lines.append("")
    output_path.write_text("\n".join(lines), encoding="utf-8")


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.voice_presets.check_samples",
        description="Verify voice sample clips against config and generate a listening sheet.",
    )
    parser.add_argument(
        "--config-url",
        default="",
        help="Optional URL for GET /api/v1/config (uses local Settings if omitted).",
    )
    parser.add_argument(
        "--samples-dir",
        default="",
        help="Optional directory overriding settings.voice_samples_dir.",
    )
    parser.add_argument(
        "--silence-threshold-db",
        type=float,
        default=DEFAULT_SILENCE_THRESHOLD_DB,
        help="Peak amplitude threshold in dBFS below which a clip fails (default: -40.0).",
    )
    parser.add_argument(
        "--listening-sheet-md",
        default="",
        help="Write a Markdown listening sheet to this path.",
    )
    parser.add_argument(
        "--listening-sheet-csv",
        default="",
        help="Write a CSV listening sheet to this path.",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Mark listening-sheet verdicts as mock ('tone only, not quality evidence').",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print full machine-readable JSON check output.",
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
) -> int:
    """CLI entrypoint for voice sample verification."""
    args = _parse_args(argv)
    resolved_settings = settings or Settings()
    samples_dir = (
        Path(args.samples_dir) if args.samples_dir else resolved_settings.voice_samples_dir
    )

    settings_catalogue = expected_catalogue_from_settings(resolved_settings)
    allowed_voice_ids = {voice.id for voice in settings_catalogue}
    allowed_languages = set(resolved_settings.languages)

    if args.config_url:
        try:
            catalogue = load_catalogue_from_url(args.config_url)
        except Exception as exc:
            print(f"Failed to load config from {args.config_url}: {exc}", file=sys.stderr)
            return 2
        config_source = args.config_url
    else:
        catalogue = settings_catalogue
        config_source = "settings"

    report = check_samples(
        samples_dir,
        catalogue,
        config_source=config_source,
        silence_threshold_db=args.silence_threshold_db,
        allowed_voice_ids=allowed_voice_ids,
        allowed_languages=allowed_languages,
    )

    if args.listening_sheet_md:
        write_listening_sheet_markdown(report, Path(args.listening_sheet_md), mock=args.mock)
    if args.listening_sheet_csv:
        write_listening_sheet_csv(report, Path(args.listening_sheet_csv), mock=args.mock)

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        for clip in report.clips:
            if clip.passed:
                print(
                    f"PASS {clip.voice_id}/{clip.language}.wav: "
                    f"rate={clip.sample_rate}Hz dur={clip.duration_seconds}s "
                    f"peak={clip.peak_dbfs}dBFS"
                )
            else:
                print(f"FAIL {clip.voice_id}/{clip.language}.wav: {clip.error}")
        for issue in report.mismatches:
            print(f"MISMATCH [{issue.kind}] {issue.path}: {issue.detail}")
        print(
            f"Summary: {report.passed_count}/{report.expected_count} passed, "
            f"{report.failed_count} failed, {report.mismatch_count} mismatches."
        )

    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
