"""M5.7 clone and cloned-voice speech in the providers (T-591; D-079; R-94). No network: fal is a
stub that records requests. This shows what our code would send, not that fal accepts it: the
clone response key and `voice_setting.voice_id` are Not verified (R-94)."""

import asyncio
import math
import struct
import wave
from dataclasses import replace
from io import BytesIO

import httpx
import pytest
from fal_client.client import FalClientHTTPError

from app.core.config import Settings
from app.providers import CloneLockInFailed, FalProvider, MockProvider, ProviderError, mock_tone_hz


def wav(path, seconds=2.0, silent=False):
    rate = 16000
    buffer = BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(
            b"".join(
                struct.pack(
                    "<h", 0 if silent else int(5000 * math.sin(2 * math.pi * 300 * i / rate))
                )
                for i in range(int(seconds * rate))
            )
        )
    path.write_bytes(buffer.getvalue())
    return path


class FakeFal:
    def __init__(self, clone_result=None, clone_error=None):
        self.calls: list[tuple[str, dict]] = []
        self.uploads: list = []
        self.clone_result = clone_result
        self.clone_error = clone_error

    async def upload_file_async(self, path):
        self.uploads.append(path)
        return "https://fal.example/sample.wav"

    async def subscribe_async(self, model, arguments, client_timeout):
        self.calls.append((model, arguments))
        if model == "fal-ai/minimax/voice-clone":
            if self.clone_error:
                raise self.clone_error
            return self.clone_result
        raise RuntimeError("stop before any network call")


def fal_with(settings, fake):
    provider = FalProvider(settings)
    provider._fal = fake
    return provider


@pytest.fixture
def settings():
    return replace(Settings(), provider="mock")


def http_error(status):
    return FalClientHTTPError("refused", status, {}, httpx.Response(status))


def test_fal_clone_sends_the_sheet_arguments_then_one_lock_in_call(settings, tmp_path):
    """R-94 (Not verified live): upload, clone with audio_url + noise_reduction +
    need_volume_normalization, then one MiniMax call with voice_setting.voice_id. A lock-in
    failure after the clone id came back is CloneLockInFailed (not a ProviderError)."""
    fake = FakeFal(clone_result={"custom_voice_id": "fal-voice-1"})
    sample = wav(tmp_path / "s.wav")
    with pytest.raises(CloneLockInFailed) as caught:
        asyncio.run(fal_with(settings, fake).clone_voice(sample, "Hello.", "English"))
    assert not isinstance(caught.value, ProviderError)
    assert caught.value.provider_voice_id == "fal-voice-1"
    assert fake.uploads == [sample]
    assert fake.calls == [
        (
            "fal-ai/minimax/voice-clone",
            {
                "audio_url": "https://fal.example/sample.wav",
                "noise_reduction": True,
                "need_volume_normalization": True,
            },
        ),
        (
            "fal-ai/minimax/speech-02-hd",
            {
                "text": "Hello.",
                "voice_setting": {"voice_id": "fal-voice-1"},
                "language_boost": "English",
                "output_format": "url",
            },
        ),
    ]


def test_fal_clone_4xx_is_a_clear_refusal_and_5xx_is_unknown(settings, tmp_path):
    sample = wav(tmp_path / "s.wav")
    with pytest.raises(ProviderError):
        asyncio.run(fal_with(settings, FakeFal(clone_error=http_error(422))).clone_voice(
            sample, "Hello.", "English"))  # fmt: skip
    for error in (http_error(500), TimeoutError()):
        with pytest.raises(Exception) as caught:
            asyncio.run(fal_with(settings, FakeFal(clone_error=error)).clone_voice(
                sample, "Hello.", "English"))  # fmt: skip
        assert not isinstance(caught.value, ProviderError)


def test_fal_clone_without_a_voice_id_is_an_unknown_outcome(settings, tmp_path):
    sample = wav(tmp_path / "s.wav")
    with pytest.raises(Exception) as caught:
        asyncio.run(fal_with(settings, FakeFal(clone_result={})).clone_voice(
            sample, "Hello.", "English"))  # fmt: skip
    assert not isinstance(caught.value, (ProviderError, CloneLockInFailed))


def test_fal_speech_in_a_cloned_voice(settings):
    fake = FakeFal()
    provider = fal_with(settings, fake)
    with pytest.raises(ProviderError):
        asyncio.run(provider.synthesize_speech("Hi", "Hindi", custom_voice_id="v9"))
    assert fake.calls == [
        (
            "fal-ai/minimax/speech-02-hd",
            {
                "text": "Hi",
                "voice_setting": {"voice_id": "v9"},
                "language_boost": "Hindi",
                "output_format": "url",
            },
        )
    ]
    with pytest.raises(ValueError):
        asyncio.run(provider.synthesize_speech("Hi", "Hindi", preset_voice="Kore",
                                               custom_voice_id="v9"))  # fmt: skip


def test_mock_clone_ids_and_silence(settings, tmp_path):
    """The mock: `mock-clone-<crc32>`, a preview tone at mock_tone_hz(id); a silent first second
    is a ProviderError."""
    mock = MockProvider(settings)
    cloned = asyncio.run(mock.clone_voice(wav(tmp_path / "a.wav"), "Hello.", "English"))
    assert cloned.provider_voice_id.startswith("mock-clone-")
    assert cloned.preview.extension == "wav" and cloned.preview.duration_seconds >= 1
    again = asyncio.run(mock.clone_voice(wav(tmp_path / "b.wav"), "Hello.", "English"))
    assert again.provider_voice_id == cloned.provider_voice_id  # same bytes, same id
    assert mock_tone_hz(cloned.provider_voice_id) != mock_tone_hz(None)
    with pytest.raises(ProviderError):
        asyncio.run(mock.clone_voice(wav(tmp_path / "c.wav", silent=True), "Hello.", "English"))
    assert mock.clone_count == 3
