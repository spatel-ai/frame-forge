"""Tests for US-048: Gemini voice limit benchmark, Gate C guard, and Kokoro fallback."""

from __future__ import annotations

import asyncio
import json
import wave
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.providers import FalProvider, MockProvider, ProviderError, Speech
from app.voice_presets import bench_limits as bench_mod


def _tiny_wav_bytes() -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x10\x00" * 1600)
    return buf.getvalue()


class _FakeFalClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def subscribe_async(
        self, model: str, *, arguments: dict[str, Any], client_timeout: float
    ) -> dict[str, Any]:
        del client_timeout
        self.calls.append((model, arguments))
        return {"audio": {"url": "https://fake-fal.example/out.wav"}}


class _RateLimitingProvider(MockProvider):
    name = "fal"

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.calls = 0

    async def synthesize_speech(
        self,
        text: str,
        language: str,
        preset_voice: str | None = None,
        custom_voice_id: str | None = None,
    ) -> Speech:
        self.calls += 1
        call_no = self.calls
        await asyncio.sleep(0.002)
        if call_no in (7, 23):
            raise ProviderError("Voice generation failed: 429 Too Many Requests")
        if call_no == 24:
            raise ProviderError("Voice generation failed: 503 Service Unavailable")
        return await super().synthesize_speech(
            text, language, preset_voice=preset_voice, custom_voice_id=custom_voice_id
        )


def test_benchmark_runs_20_sequential_and_5_parallel_on_mock_provider(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    md_path = tmp_path / "bench.md"
    exit_code = bench_mod.main(
        ["--report-md", str(md_path)],
        settings=settings,
        provider=MockProvider(settings),
    )
    assert exit_code == 0

    md_text = md_path.read_text(encoding="utf-8")
    assert "`MOCK-VERIFIED`" in md_text
    assert "| sequential | 20 | 20 | 0 | 0 |" in md_text
    assert "| parallel | 5 | 5 | 0 | 0 |" in md_text


@pytest.mark.anyio
async def test_benchmark_records_rate_limits_errors_and_latencies(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    provider = _RateLimitingProvider(settings)
    report = await bench_mod.run_voice_benchmark(provider)

    assert report.sequential.requests == 20
    assert report.sequential.succeeded == 19
    assert report.sequential.failed == 1
    assert report.sequential.rate_limited == 1
    assert report.sequential.min_ms > 0
    assert report.sequential.p95_ms >= report.sequential.p50_ms

    assert report.parallel.requests == 5
    assert report.parallel.succeeded == 3
    assert report.parallel.failed == 2
    assert report.parallel.rate_limited == 1
    assert len(report.parallel.errors) == 2

    payload = json.loads(json.dumps(report.__dict__, default=lambda o: o.__dict__))
    assert len(payload["samples"]) == 25


def test_benchmark_cli_refuses_paid_provider_without_confirm_flag(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    provider = _RateLimitingProvider(settings)
    exit_code = bench_mod.main([], settings=settings, provider=provider)
    assert exit_code == 2
    assert provider.calls == 0


@pytest.mark.anyio
async def test_voice_adapter_uses_gemini_for_presets_and_kokoro_as_fallback(tmp_path: Path) -> None:
    """AC 4: Paid Gemini route for presets; Kokoro works behind the same Provider adapter."""
    settings = Settings(data_dir=tmp_path / "data", provider="fal", voice="kokoro")
    fake_fal = _FakeFalClient()
    fal_provider = FalProvider(settings)
    fal_provider._fal = fake_fal  # type: ignore[assignment]
    wav_bytes = _tiny_wav_bytes()

    async def fake_download(url: str) -> bytes:
        del url
        return wav_bytes

    fal_provider._download = fake_download  # type: ignore[method-assign]

    preset_speech = await fal_provider.synthesize_speech(
        "Hello creator!", "English", preset_voice="Kore"
    )
    assert preset_speech.extension == "wav"

    kokoro_en = await fal_provider.synthesize_speech("Fallback English check.", "English")
    kokoro_hi = await fal_provider.synthesize_speech("नमस्ते भारत।", "Hindi")
    assert kokoro_en.extension == "wav"
    assert kokoro_hi.extension == "wav"

    assert fake_fal.calls[0][0] == "fal-ai/gemini-3.1-flash-tts"
    assert fake_fal.calls[0][1]["voice"] == "Kore"
    assert fake_fal.calls[1][0] == "fal-ai/kokoro/american-english"
    assert fake_fal.calls[2][0] == "fal-ai/kokoro/hindi"
