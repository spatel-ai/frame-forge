"""M5.6 preset voices in the providers (T-576; R-89, D-071). No network: fal is a stub that
records the request and stops before anything is sent, and the mock makes a local tone."""

import asyncio
import math
import struct
import wave
from dataclasses import replace
from io import BytesIO

import pytest

from app.core.config import Settings
from app.providers import FalProvider, MockProvider, ProviderError, mock_tone_hz

LANGUAGES = ("English", "Hindi", "Punjabi")
GEMINI = "fal-ai/gemini-3.1-flash-tts"


class FakeFal:
    """Records each voice request, then fails it so no download or network call follows."""

    def __init__(self):
        self.calls: list[tuple[str, dict, float]] = []

    async def subscribe_async(self, model, arguments, client_timeout):
        self.calls.append((model, arguments, client_timeout))
        raise RuntimeError("stop before any network call")


def fal_requests(settings, requests):
    """Run each (text, language, preset_voice-or-omitted) through a FalProvider with a FakeFal
    and return what fal would have been sent."""
    provider = FalProvider(settings)
    fake = FakeFal()
    provider._fal = fake

    async def run():
        for request in requests:
            with pytest.raises(ProviderError):
                await provider.synthesize_speech(*request)

    asyncio.run(run())
    return fake.calls


# What each language sends today (before M5.6), per AVATAR_VOICE value. Literal on purpose: a
# change to the request without a preset must fail here.
TODAY = {
    "minimax": {
        "English": (
            "fal-ai/minimax/speech-02-hd",
            {"text": "hi", "language_boost": "English", "output_format": "url"},
        ),
        "Hindi": (
            "fal-ai/minimax/speech-02-hd",
            {"text": "hi", "language_boost": "Hindi", "output_format": "url"},
        ),
        "Punjabi": (
            GEMINI,
            {
                "prompt": "hi",
                "voice": "Charon",
                "language_code": "Punjabi (India)",
                "output_format": "wav",
            },
        ),
    },
    "kokoro": {
        "English": ("fal-ai/kokoro/american-english", {"prompt": "hi", "voice": "af_heart"}),
        "Hindi": ("fal-ai/kokoro/hindi", {"prompt": "hi", "voice": "hf_alpha"}),
        "Punjabi": (
            GEMINI,
            {
                "prompt": "hi",
                "voice": "Charon",
                "language_code": "Punjabi (India)",
                "output_format": "wav",
            },
        ),
    },
}


@pytest.mark.parametrize("voice", ["minimax", "kokoro"])
def test_no_preset_sends_exactly_todays_request(voice):
    """R-89: without a preset, every language sends today's model and arguments, whether the
    preset argument is left out or passed as None, with today's timeout."""
    settings = replace(Settings(), voice=voice)
    omitted = fal_requests(settings, [("hi", language) for language in LANGUAGES])
    explicit_none = fal_requests(settings, [("hi", language, None) for language in LANGUAGES])
    assert omitted == explicit_none
    for (model, arguments, timeout), language in zip(omitted, LANGUAGES, strict=True):
        assert (model, arguments) == TODAY[voice][language]
        assert timeout == settings.voice_timeout_seconds


# The 30 voice names of fal-ai/gemini-3.1-flash-tts, exactly as its `voice` options spell them
# (read 2026-12-04). Literal on purpose: a renamed or re-cased catalogue voice must fail here.
GEMINI_VOICES = [
    "Achernar", "Achird", "Algenib", "Algieba", "Alnilam", "Aoede", "Autonoe", "Callirrhoe",
    "Charon", "Despina", "Enceladus", "Erinome", "Fenrir", "Gacrux", "Iapetus", "Kore",
    "Laomedeia", "Leda", "Orus", "Pulcherrima", "Puck", "Rasalgethi", "Sadachbia", "Sadaltager",
    "Schedar", "Sulafat", "Umbriel", "Vindemiatrix", "Zephyr", "Zubenelgenubi",
]  # fmt: skip


def test_the_catalogue_names_exactly_the_thirty_provider_voices():
    """R-89, D-071: every preset's `provider_voice` is one of fal's 30 names, each used once."""
    presets = Settings().voice_presets
    assert len(GEMINI_VOICES) == len(set(GEMINI_VOICES)) == 30
    assert sorted(p.provider_voice for p in presets) == sorted(GEMINI_VOICES)


def test_every_catalogue_preset_sends_its_own_provider_voice_to_gemini():
    """R-89: looked up by id, as a job does, each of the 30 presets reaches `gemini_model` with
    its exact `provider_voice` and nothing but the four documented arguments. Fake client."""
    settings = Settings()
    requests = [
        ("hi", language, settings.preset_by_id(p.id).provider_voice)  # type: ignore[union-attr]
        for p in settings.voice_presets
        for language in LANGUAGES
    ]
    calls = fal_requests(settings, requests)
    assert len(calls) == 30 * len(LANGUAGES)
    assert calls == [
        (
            settings.gemini_model,
            {
                "prompt": "hi",
                "voice": preset.provider_voice,
                "language_code": settings.preset_language_codes[language],
                "output_format": "wav",
            },
            settings.voice_timeout_seconds,
        )
        for preset in settings.voice_presets
        for language in LANGUAGES
    ]
    assert {c[1]["voice"] for c in calls} == set(GEMINI_VOICES)


@pytest.mark.parametrize("voice", ["minimax", "kokoro"])
@pytest.mark.parametrize("preset", GEMINI_VOICES)
def test_preset_uses_gemini_in_every_language(voice, preset):
    """R-89, D-071: a preset is spoken by `gemini_model` in English, Hindi and Punjabi, with
    the preset's voice and the language's code, whatever AVATAR_VOICE is."""
    settings = replace(Settings(), voice=voice)
    calls = fal_requests(settings, [("hi", language, preset) for language in LANGUAGES])
    assert calls == [
        (
            settings.gemini_model,
            {
                "prompt": "hi",
                "voice": preset,
                "language_code": settings.preset_language_codes[language],
                "output_format": "wav",
            },
            settings.voice_timeout_seconds,
        )
        for language in LANGUAGES
    ]
    assert [c[1]["language_code"] for c in calls] == [
        "English (India)",
        "Hindi (India)",
        "Punjabi (India)",
    ]


def test_preset_with_unknown_language_is_refused_before_any_call():
    """R-89: a language with no preset language code is refused, and fal is never called."""
    calls = fal_requests(Settings(), [("hi", "Tamil", "Kore")])
    assert calls == []

    async def mock():
        with pytest.raises(ProviderError, match="not available in Tamil"):
            await MockProvider(Settings()).synthesize_speech("hi", "Tamil", "Kore")

    asyncio.run(mock())


def test_preset_fal_failure_is_explained_like_today():
    """Rule 5 unchanged: a failed preset voice call becomes one ProviderError (no retry)."""
    provider = FalProvider(Settings())
    fake = FakeFal()
    provider._fal = fake

    async def run():
        with pytest.raises(ProviderError, match="Voice generation failed"):
            await provider.synthesize_speech("hi", "English", "Kore")

    asyncio.run(run())
    assert len(fake.calls) == 1


def _dominant_hz(data: bytes) -> float:
    """Pitch of a mock tone from its zero crossings."""
    with wave.open(BytesIO(data), "rb") as wav:
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    crossings = sum(1 for a, b in zip(samples, samples[1:], strict=False) if a < 0 <= b)
    return crossings / (len(samples) / rate)


def test_mock_presets_sound_different_and_none_is_unchanged():
    """R-89: two presets give different audio; no preset gives today's 220 Hz tone, byte for
    byte; the length rule is unchanged."""
    provider = MockProvider(Settings())
    text = "a" * 45  # 3 seconds at 15 characters a second

    async def run():
        return (
            await provider.synthesize_speech(text, "English"),
            await provider.synthesize_speech(text, "English", None),
            await provider.synthesize_speech(text, "Hindi", "Kore"),
            await provider.synthesize_speech(text, "Hindi", "Puck"),
        )

    default, none, kore, puck = asyncio.run(run())
    assert default.data == none.data
    assert kore.data != puck.data != default.data

    # Today's tone, rebuilt the way the mock built it before M5.6.
    rate = 16000
    expected = b"".join(
        struct.pack("<h", int(6000 * math.sin(2 * math.pi * 220 * i / rate)))
        for i in range(int(3.0 * rate))
    )
    with wave.open(BytesIO(default.data), "rb") as wav:
        assert wav.readframes(wav.getnframes()) == expected

    for speech in (default, kore, puck):
        assert speech.duration_seconds == pytest.approx(3.0)
        assert speech.extension == "wav"
    assert _dominant_hz(default.data) == pytest.approx(220, abs=2)
    assert _dominant_hz(kore.data) == pytest.approx(mock_tone_hz("Kore"), abs=2)
    assert _dominant_hz(puck.data) == pytest.approx(mock_tone_hz("Puck"), abs=2)


def test_every_preset_has_its_own_mock_pitch():
    """R-89: every catalogue voice has its own mock pitch, and none of them is 220 Hz."""
    pitches = {mock_tone_hz(p.provider_voice) for p in Settings().voice_presets}
    assert len(pitches) == len(Settings().voice_presets)
    assert 220.0 not in pitches
    assert mock_tone_hz(None) == 220.0
