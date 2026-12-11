"""Tests for the voice sample verification CLI and listening sheet output."""

from __future__ import annotations

import csv
import math
import struct
import wave
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.voice_presets import check_samples as check_mod


def _write_tone_wav(path: Path, *, amplitude: float = 0.25, rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame_count = rate // 2
    samples = [
        int(max(-1.0, min(1.0, amplitude * math.sin(2.0 * math.pi * 440.0 * i / rate))) * 32767)
        for i in range(frame_count)
    ]
    raw = struct.pack(f"<{frame_count}h", *samples)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(raw)


def _populate_all_90(settings: Settings, amplitude: float = 0.25) -> None:
    for preset in settings.voice_presets:
        for language in settings.languages:
            _write_tone_wav(
                settings.voice_samples_dir / preset.id / f"{language}.wav",
                amplitude=amplitude,
            )


def test_check_samples_passes_for_90_valid_clips_and_writes_listening_sheets(
    tmp_path: Path,
) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    _populate_all_90(settings, amplitude=0.25)
    md_path = tmp_path / "sheet.md"
    csv_path = tmp_path / "sheet.csv"

    exit_code = check_mod.main(
        [
            "--mock",
            "--listening-sheet-md",
            str(md_path),
            "--listening-sheet-csv",
            str(csv_path),
        ],
        settings=settings,
    )
    assert exit_code == 0

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 90
    assert all(row["technical_status"] == "PASS" for row in rows)
    assert all(row["verdict"] == check_mod.MOCK_VERDICT for row in rows)

    md_text = md_path.read_text(encoding="utf-8")
    assert check_mod.MOCK_VERDICT in md_text
    assert "`90/90` passed" in md_text


def test_check_samples_fails_on_silent_clip_below_minus_40_dbfs(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    _populate_all_90(settings, amplitude=0.25)
    # 0.002 amplitude is ~ -54 dBFS (below -40 dBFS threshold)
    _write_tone_wav(settings.voice_samples_dir / "kore" / "Hindi.wav", amplitude=0.002)

    catalogue = check_mod.expected_catalogue_from_settings(settings)
    report = check_mod.check_samples(settings.voice_samples_dir, catalogue)
    assert report.ok is False
    assert report.failed_count == 1
    bad = next(c for c in report.clips if c.voice_id == "kore" and c.language == "Hindi")
    assert bad.silent is True
    assert bad.passed is False
    assert bad.peak_dbfs is not None and bad.peak_dbfs < -40.0


def test_check_samples_fails_on_corrupt_or_missing_or_mismatched_clips(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    _populate_all_90(settings, amplitude=0.25)

    # Corrupt one clip, remove one clip, add an unexpected voice directory + language
    (settings.voice_samples_dir / "kore" / "English.wav").write_bytes(b"not-a-wav")
    (settings.voice_samples_dir / "zephyr" / "Punjabi.wav").unlink()
    _write_tone_wav(settings.voice_samples_dir / "unknown_voice" / "English.wav")
    _write_tone_wav(settings.voice_samples_dir / "kore" / "Spanish.wav")

    catalogue = check_mod.expected_catalogue_from_settings(settings)
    report = check_mod.check_samples(settings.voice_samples_dir, catalogue)
    assert report.ok is False
    assert report.failed_count == 2
    assert report.mismatch_count == 2

    corrupt = next(c for c in report.clips if c.voice_id == "kore" and c.language == "English")
    assert corrupt.exists is True
    assert corrupt.opens is False

    missing = next(c for c in report.clips if c.voice_id == "zephyr" and c.language == "Punjabi")
    assert missing.exists is False
    assert missing.opens is False

    mismatch_kinds = {issue.kind for issue in report.mismatches}
    assert mismatch_kinds == {"unknown_voice_id", "unknown_language"}


def test_check_samples_detects_config_url_mismatch(tmp_path: Path, monkeypatch: Any) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    _write_tone_wav(settings.voice_samples_dir / "bogus" / "English.wav")

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "languages": ["English"],
                "voice_options": {
                    "presets": [
                        {
                            "id": "bogus",
                            "name": "Bogus",
                            "gender": "Female",
                            "languages": ["English"],
                        }
                    ]
                },
            }

    monkeypatch.setattr(check_mod.httpx, "get", lambda url, timeout=10.0: _FakeResponse())
    exit_code = check_mod.main(
        ["--config-url", "http://127.0.0.1:8000/api/v1/config"],
        settings=settings,
    )
    assert exit_code == 1
