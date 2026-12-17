"""M5.7 clone and cloned-voice speech in the providers (T-591; D-079; R-94). No network: fal is a
stub that records requests. This shows what our code would send, not that fal accepts it: the
clone response key and `voice_setting.voice_id` are Not verified (R-94)."""

import asyncio
import math
import struct
import wave
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from fal_client.client import Completed, FalClientHTTPError, Queued

from app import providers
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
    """Stands in for the fal_client module. The clone goes through submit_async, then
    status_async until Completed, then result_async; speech goes through subscribe_async."""

    def __init__(
        self,
        clone_result=None,
        clone_error=None,
        statuses=None,
        status_error=None,
        result_error=None,
        speech_url=None,
    ):
        self.calls: list[tuple[str, dict]] = []
        self.uploads: list = []
        self.polls = 0
        self.cancelled: list[str] = []
        self.clone_result = clone_result
        self.clone_error = clone_error
        # Each poll pops the next status; the last one repeats.
        self.statuses = list(statuses or [Completed(logs=None, metrics={})])
        self.status_error = status_error
        self.result_error = result_error
        # None: every speech call fails before any network call. A URL: speech succeeds and
        # returns that link (the test then replaces the provider's download with local bytes).
        self.speech_url = speech_url

    async def upload_file_async(self, path):
        self.uploads.append(path)
        return "https://fal.example/sample.wav"

    async def submit_async(self, model, arguments, start_timeout=None):
        self.calls.append((model, arguments))
        self.start_timeout = start_timeout
        if self.clone_error:
            raise self.clone_error
        return SimpleNamespace(request_id="req-1")

    async def status_async(self, model, request_id):
        assert request_id == "req-1"
        self.polls += 1
        if self.status_error:
            raise self.status_error
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    async def result_async(self, model, request_id):
        if self.result_error:
            raise self.result_error
        return self.clone_result

    async def cancel_async(self, model, request_id):
        self.cancelled.append(request_id)

    async def subscribe_async(self, model, arguments, client_timeout):
        self.calls.append((model, arguments))
        if self.speech_url is None:
            raise RuntimeError("stop before any network call")
        return {"audio": {"url": self.speech_url}, "duration_ms": 2000}


def fal_with(settings, fake, speech_bytes=None):
    provider = FalProvider(settings)
    provider._fal = fake
    if speech_bytes is not None:
        downloads: list[str] = []

        async def download(url):
            downloads.append(url)
            return speech_bytes

        provider._download = download  # type: ignore[method-assign]
        provider.downloads = downloads  # type: ignore[attr-defined]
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
    assert fake.start_timeout == settings.voice_timeout_seconds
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


def test_fal_clone_submit_4xx_is_a_clear_refusal_without_polling(settings, tmp_path):
    """T-596: a 4xx on the submission means fal queued nothing, so the charge is returned."""
    fake = FakeFal(clone_error=http_error(429))
    with pytest.raises(ProviderError):
        asyncio.run(
            fal_with(settings, fake).clone_voice(wav(tmp_path / "s.wav"), "Hello.", "English")
        )
    assert fake.polls == 0


@pytest.mark.parametrize("status", [408, 409, 429, 500])
def test_fal_clone_poll_error_after_submit_is_an_unknown_outcome(settings, tmp_path, status):
    """T-596 (money rule 5): once fal has queued the clone, a poll error (here a 408, 409, 429
    or 5xx) may still end in a billed clone, so it is not a ProviderError (no refund)."""
    fake = FakeFal(statuses=[Queued(position=0)], status_error=http_error(status))
    with pytest.raises(Exception) as caught:
        asyncio.run(
            fal_with(settings, fake).clone_voice(wav(tmp_path / "s.wav"), "Hello.", "English")
        )
    assert not isinstance(caught.value, (ProviderError, CloneLockInFailed))
    assert fake.polls == 1
    assert len(fake.calls) == 1  # never resubmitted


def test_fal_clone_timeout_after_submit_is_an_unknown_outcome(settings, tmp_path, monkeypatch):
    """T-596: a clone still queued when our timeout ends is an unknown outcome; we ask fal to
    cancel it (best effort) and never resubmit."""
    monkeypatch.setattr(providers, "CLONE_POLL_INTERVAL_SECONDS", 0.001)
    fake = FakeFal(statuses=[Queued(position=0)])
    quick = replace(settings, voice_timeout_seconds=0.05)
    with pytest.raises(Exception) as caught:
        asyncio.run(fal_with(quick, fake).clone_voice(wav(tmp_path / "s.wav"), "Hello.", "English"))
    assert not isinstance(caught.value, (ProviderError, CloneLockInFailed))
    assert fake.polls > 1
    assert fake.cancelled == ["req-1"]
    assert len(fake.calls) == 1


def test_fal_clone_polls_until_completed_then_fetches_the_result(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "CLONE_POLL_INTERVAL_SECONDS", 0)
    fake = FakeFal(
        clone_result={"custom_voice_id": "fal-voice-2"},
        statuses=[Queued(position=1), Queued(position=0), Completed(logs=None, metrics={})],
    )
    with pytest.raises(CloneLockInFailed) as caught:  # the speech stub stops the lock-in
        asyncio.run(
            fal_with(settings, fake).clone_voice(wav(tmp_path / "s.wav"), "Hello.", "English")
        )
    assert caught.value.provider_voice_id == "fal-voice-2"
    assert fake.polls == 3


def test_fal_clone_result_fetch_errors(settings, tmp_path):
    """Not verified (R-94): a 4xx on the result of a completed clone stays a clear refusal,
    except 408/409/429 and 5xx, which are unknown outcomes. A clone that completed with an
    error is a clear failure, like poll_video."""
    sample = wav(tmp_path / "s.wav")
    with pytest.raises(ProviderError):
        asyncio.run(fal_with(settings, FakeFal(result_error=http_error(422))).clone_voice(
            sample, "Hello.", "English"))  # fmt: skip
    for status in (408, 409, 429, 502):
        with pytest.raises(Exception) as caught:
            asyncio.run(fal_with(settings, FakeFal(result_error=http_error(status))).clone_voice(
                sample, "Hello.", "English"))  # fmt: skip
        assert not isinstance(caught.value, ProviderError)
    failed = FakeFal(statuses=[Completed(logs=None, metrics={}, error="bad sample")])
    with pytest.raises(ProviderError):
        asyncio.run(fal_with(settings, failed).clone_voice(sample, "Hello.", "English"))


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


def test_mock_clone_deterministic_case_b_outcomes(settings, tmp_path):
    """US-042 AC2 Case B: MockProvider deterministically simulates delayed completion,
    lock_in_fails, confirmed_failure, and unknown without extra clone_voice calls."""
    mock = MockProvider(settings)
    sample = wav(tmp_path / "d.wav")
    accepted: list[str] = []
    token = providers._clone_accepted_callback.set(accepted.append)
    try:
        # 1. Delayed completion: pending on first poll, done on second poll.
        mock.next_clone_outcome = "delayed"
        with pytest.raises(providers.CloneOutcomeUnknown) as caught:
            asyncio.run(mock.clone_voice(sample, "Hello.", "English"))
        req_id = caught.value.request_id
        assert req_id is not None and accepted[-1] == req_id
        assert asyncio.run(mock.poll_clone(req_id)).state == "pending"
        done = asyncio.run(mock.poll_clone(req_id))
        assert done.state == "done" and done.provider_voice_id.startswith("mock-clone-")

        # 2. Confirmed failure after acceptance.
        mock.next_clone_outcome = "confirmed_failure"
        with pytest.raises(providers.CloneOutcomeUnknown) as caught_fail:
            asyncio.run(mock.clone_voice(sample, "Hello.", "English"))
        assert asyncio.run(mock.poll_clone(caught_fail.value.request_id)).state == "failed"

        # 3. Unknown outcome.
        mock.next_clone_outcome = "unknown"
        with pytest.raises(providers.CloneOutcomeUnknown) as caught_unk:
            asyncio.run(mock.clone_voice(sample, "Hello.", "English"))
        assert asyncio.run(mock.poll_clone(caught_unk.value.request_id)).state == "unknown"

        # 4. Lock-in failure preserves provider_voice_id.
        mock.next_clone_outcome = "lock_in_fails"
        with pytest.raises(CloneLockInFailed) as caught_lock:
            asyncio.run(mock.clone_voice(sample, "Hello.", "English"))
        assert caught_lock.value.provider_voice_id.startswith("mock-clone-")
    finally:
        providers._clone_accepted_callback.reset(token)


@pytest.mark.parametrize(
    "flag, env, provider, expected",
    [
        (None, "development", "mock", False),
        ("false", "development", "mock", False),
        ("true", "development", "mock", True),
        ("true", "production", "mock", False),
        ("true", "development", "fal", False),
        ("true", "production", "fal", False),
    ],
)
def test_allows_unverified_voice_cloning_settings_guard(monkeypatch, flag, env, provider, expected):
    """Local testing exception applies ONLY when flag=true, env=development, and provider=mock."""
    if flag is None:
        monkeypatch.delenv("ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL", raising=False)
    else:
        monkeypatch.setenv("ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL", flag)
    monkeypatch.setenv("AVATAR_ENV", env)
    monkeypatch.setenv("AVATAR_PROVIDER", provider)
    if provider == "fal":
        monkeypatch.setenv("FAL_KEY", "test-fal-key-not-used")
    if env == "production":
        monkeypatch.setenv("AVATAR_PAYMENTS", "razorpay")
        monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_test")
        monkeypatch.setenv("RAZORPAY_KEY_SECRET", "secret")
        monkeypatch.setenv("USER_EMAIL", "test@example.com")
        monkeypatch.setenv("USER_EMAIL_PASSWORD", "app-password")
        monkeypatch.setenv("AVATAR_S3_BUCKET", "test-bucket")
    s = Settings()
    assert s.allows_unverified_voice_cloning is expected


def test_allows_unverified_voice_cloning_rejects_invalid_value(monkeypatch):
    monkeypatch.setenv("ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL", "maybe")
    with pytest.raises(ValueError, match="ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL"):
        Settings()


def test_fal_clone_success_returns_the_id_and_a_preview(settings, tmp_path):
    """R-94 readiness (fake fal, no network): a clone that completes with custom_voice_id and a
    lock-in speech call that succeeds gives ClonedVoice(id, preview). Exactly one clone request
    and one speech request in that voice; the preview is the downloaded speech."""
    speech = wav(tmp_path / "speech.wav").read_bytes()
    fake = FakeFal(
        clone_result={"custom_voice_id": "fal-voice-ok"},
        speech_url="https://fal.example/lock-in.wav",
    )
    provider = fal_with(settings, fake, speech_bytes=speech)
    cloned = asyncio.run(provider.clone_voice(wav(tmp_path / "s.wav"), "Hello.", "English"))
    assert cloned.provider_voice_id == "fal-voice-ok"
    assert cloned.preview.data == speech
    assert cloned.preview.extension == "wav"
    assert cloned.preview.duration_seconds == pytest.approx(2.0, abs=0.01)
    assert [model for model, _ in fake.calls] == [
        "fal-ai/minimax/voice-clone",
        "fal-ai/minimax/speech-02-hd",
    ]
    assert fake.calls[1][1]["voice_setting"] == {"voice_id": "fal-voice-ok"}
    assert provider.downloads == ["https://fal.example/lock-in.wav"]


def test_fal_clone_reports_the_request_id_as_soon_as_fal_accepts(settings, tmp_path):
    """The request id reaches the caller's hook before the poll, so a restart can reconcile."""
    seen: list[str] = []
    token = providers._clone_accepted_callback.set(seen.append)
    try:
        fake = FakeFal(
            clone_result={"custom_voice_id": "fal-voice-ok"}, speech_url="https://x/a.wav"
        )
        provider = fal_with(settings, fake, speech_bytes=wav(tmp_path / "a.wav").read_bytes())
        asyncio.run(provider.clone_voice(wav(tmp_path / "s.wav"), "Hello.", "English"))
    finally:
        providers._clone_accepted_callback.reset(token)
    assert seen == ["req-1"]


@pytest.mark.parametrize(
    "fake, state, voice_id",
    [
        (FakeFal(statuses=[Queued(position=0)]), "pending", None),
        (FakeFal(statuses=[Completed(logs=None, metrics={}, error="bad sample")]), "failed", None),
        (FakeFal(result_error=http_error(422)), "failed", None),
        (FakeFal(result_error=http_error(429)), "unknown", None),
        (FakeFal(result_error=http_error(503)), "unknown", None),
        (FakeFal(clone_result={}), "unknown", None),
        (FakeFal(clone_result={"custom_voice_id": "fal-voice-late"}), "done", "fal-voice-late"),
    ],
)
def test_fal_poll_clone_states(settings, fake, state, voice_id):
    """The reconciler's one-shot check never submits a clone and sorts each answer into
    pending, failed (refund), unknown (charge kept) or done (the voice id)."""
    poll = asyncio.run(fal_with(settings, fake).poll_clone("req-1"))
    assert poll.state == state
    assert poll.provider_voice_id == voice_id
    assert fake.calls == []  # nothing submitted
