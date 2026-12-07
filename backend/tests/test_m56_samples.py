"""Voice sample clips (T-579; R-90, D-074): the make_samples command and the sample route.
Mock provider and temporary folders only. Free: no network, no paid service. Real voices are not
checked here."""

import asyncio
import wave
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.providers import MockProvider, ProviderError, Speech
from app.voice_presets import make_samples as ms

HTTPS = "https://testserver"


@pytest.fixture
def settings(tmp_path, database_url) -> Settings:
    return replace(Settings(), provider="mock", data_dir=tmp_path, database_url=database_url)


class Counting(MockProvider):
    """The mock, counting calls; the clips named in `fail` raise a ProviderError."""

    def __init__(self, settings: Settings, fail: set[tuple[str, str]] | None = None):
        super().__init__(settings)
        self.calls: list[tuple[str, str | None]] = []
        self.fail = fail or set()

    async def synthesize_speech(self, text, language, preset_voice=None):
        self.calls.append((language, preset_voice))
        for preset in self._settings.voice_presets:
            if (preset.id, language) in self.fail and preset.provider_voice == preset_voice:
                raise ProviderError("simulated failure")
        return await super().synthesize_speech(text, language, preset_voice)


def run(settings, provider, **kw):
    return asyncio.run(ms.make_samples(settings, provider, **kw))


def clip_count(settings: Settings) -> int:
    """One clip per preset and language, as `make_samples` walks them."""
    return len(settings.voice_presets) * len(settings.languages)


def test_a_run_makes_all_ninety_clips_as_wav_and_a_second_run_makes_none(settings):
    provider = Counting(settings)
    first = run(settings, provider)
    assert len(first.made) == 90 and not first.failed and not first.skipped
    assert len(provider.calls) == 90
    for preset in settings.voice_presets:
        for language in settings.languages:
            path = settings.voice_samples_dir / preset.id / f"{language}.wav"
            with wave.open(str(path)) as w:
                assert w.getnframes() > 0
    assert not list(settings.voice_samples_dir.rglob("*.part"))
    second = run(settings, provider)
    assert len(second.skipped) == 90 and not second.made
    assert len(provider.calls) == 90  # zero new calls


def test_a_failing_clip_stays_missing_is_not_retried_and_the_rest_are_made(settings):
    provider = Counting(settings, fail={("kore", "Hindi")})
    result = run(settings, provider)
    assert [(p, lang) for p, lang, _ in result.failed] == [("kore", "Hindi")]
    assert "simulated failure" in result.failed[0][2]  # the reason is kept for the report
    assert len(result.made) == clip_count(settings) - 1  # every clip but the failed one
    assert len(provider.calls) == clip_count(settings)  # one call each, no retry
    assert not (settings.voice_samples_dir / "kore" / "Hindi.wav").exists()
    assert (settings.voice_samples_dir / "kore" / "English.wav").is_file()


def test_main_exit_code_and_summary(settings, capsys):
    provider = Counting(settings, fail={("kore", "Hindi")})
    assert ms.main([], settings=settings, provider=provider) == 1
    out = capsys.readouterr().out
    assert "FAILED: kore Hindi (ProviderError: simulated failure)" in out
    assert f"{clip_count(settings) - 1} made, 0 skipped, 1 failed" in out
    assert ms.main([], settings=settings, provider=Counting(settings)) == 0


def test_a_paid_provider_is_refused_without_the_flag_and_makes_no_call(settings, capsys):
    provider = Counting(settings)
    provider.name = "fal"
    assert ms.main([], settings=settings, provider=provider) == 2
    assert provider.calls == []
    assert "90 paid call" in capsys.readouterr().err
    assert not settings.voice_samples_dir.exists()
    # With the flag it runs (against the counting stand-in, so still free).
    assert ms.main(["--confirm-paid-run"], settings=settings, provider=provider) == 0
    assert len(provider.calls) == 90


def test_a_paid_run_refuses_existing_clips_unless_replace(settings, capsys):
    """T-582 F1: clips from a free mock run must not silently stand in for the real ones."""
    assert ms.main([], settings=settings, provider=Counting(settings)) == 0  # 90 mock clips
    provider = Counting(settings)
    provider.name = "fal"
    assert ms.main(["--confirm-paid-run"], settings=settings, provider=provider) == 2
    assert provider.calls == []
    assert "90 clip(s) already exist" in capsys.readouterr().err
    # --replace without the paid flag is still refused, with no call.
    assert ms.main(["--replace"], settings=settings, provider=provider) == 2
    assert provider.calls == []
    # Both flags: every clip is made again (against the counting stand-in, so still free).
    assert ms.main(["--replace", "--confirm-paid-run"], settings=settings, provider=provider) == 0
    assert len(provider.calls) == 90
    assert "90 made, 0 skipped, 0 failed" in capsys.readouterr().out


def test_replace_with_the_mock_makes_every_clip_again(settings):
    provider = Counting(settings)
    run(settings, provider)
    again = run(settings, provider, replace=True)
    assert len(again.made) == 90 and not again.skipped
    assert len(provider.calls) == 180


def test_dry_run_makes_nothing(settings, capsys):
    provider = Counting(settings)
    assert ms.main(["--dry-run"], settings=settings, provider=provider) == 0
    assert provider.calls == []
    assert not settings.voice_samples_dir.exists()
    assert "90 would make" in capsys.readouterr().out
    provider.name = "fal"  # a dry run is allowed for a paid provider: it costs nothing
    assert ms.main(["--dry-run"], settings=settings, provider=provider) == 0
    assert provider.calls == []


def test_non_wav_audio_that_cannot_be_converted_fails_the_clip(settings):
    class Mp3(Counting):
        async def synthesize_speech(self, text, language, preset_voice=None):
            await super().synthesize_speech(text, language, preset_voice)
            return Speech(data=b"not really audio", extension="mp3", duration_seconds=1.0)

    result = run(settings, Mp3(settings))
    # The bytes are not audio, so ffmpeg (or its absence) fails each clip; nothing mislabelled.
    assert len(result.failed) == 90
    assert not list(settings.voice_samples_dir.rglob("*.wav"))


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, start_poller=False), base_url=HTTPS) as c:
        yield c


def test_sample_route(client, settings, sign_up):
    path = "/api/v1/voice-presets/kore/sample?language=English"
    assert client.get(path).status_code == 401
    sign_up(client)
    for bad in (
        "/api/v1/voice-presets/nobody/sample?language=English",
        "/api/v1/voice-presets/kore/sample?language=Klingon",
    ):
        r = client.get(bad)
        assert r.status_code == 404 and r.json()["code"] == "voice_not_available"
    r = client.get(path)
    assert r.status_code == 404 and r.json()["code"] == "sample_not_found"
    assert r.json()["detail"] == "This sample is not ready yet."
    provider = Counting(settings)
    run(settings, provider)
    calls = len(provider.calls)
    r = client.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/wav"
    assert r.content == (settings.voice_samples_dir / "kore" / "English.wav").read_bytes()
    assert len(provider.calls) == calls  # playing never calls the provider
    options = client.get("/api/v1/config").json()["voice_options"]
    kore = next(p for p in options["presets"] if p["id"] == "kore")
    assert kore["sample_languages"] == list(settings.languages)


def test_path_traversal_gets_404_and_reads_nothing_outside(client, settings, sign_up):
    secret = Path(settings.data_dir) / "secret.wav"
    secret.write_bytes(b"secret")
    run(settings, Counting(settings))
    sign_up(client)
    for preset, language in (
        ("..%2Fsecret", "English"),
        ("%2e%2e", "English"),
        ("kore", "..%2F..%2Fsecret"),
        ("kore", "English/../../../secret"),
        ("kore", "../English"),
    ):
        r = client.get(f"/api/v1/voice-presets/{preset}/sample?language={language}")
        assert r.status_code == 404, (preset, language, r.status_code)
        assert b"secret" not in r.content
