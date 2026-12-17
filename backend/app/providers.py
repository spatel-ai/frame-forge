"""AI providers. `FalProvider` makes paid calls to fal.ai; `MockProvider` makes
none and exists so the whole flow can be exercised without cost."""

import asyncio
import json
import math
import struct
import tempfile
import uuid
import wave
import zlib
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Protocol

import httpx
from PIL import Image, ImageEnhance, ImageFilter

from .core.config import Settings


class ProviderError(Exception):
    """A provider call failed. The message is safe to show to the user."""


@dataclass
class Speech:
    data: bytes
    extension: str  # without the dot
    duration_seconds: float


@dataclass
class ClonedVoice:
    """A cloned voice (M5.7, D-079): the provider's id for it and the lock-in clip."""

    provider_voice_id: str
    preview: Speech


class CloneOutcomeUnknown(Exception):
    """The clone was queued at fal but we could not learn how it ended (timeout). Not a
    ProviderError: the caller keeps the charge and flags the voice (money rule 5)."""

    def __init__(self, message: str = "", *, request_id: str | None = None):
        super().__init__(message)
        self.request_id = request_id


_clone_accepted_callback: ContextVar[Callable[[str], None] | None] = ContextVar(
    "_clone_accepted_callback", default=None
)


def notify_clone_accepted(request_id: str) -> None:
    """Invoke the active clone-accepted hook (if any) so the caller can persist request_id."""
    cb = _clone_accepted_callback.get()
    if cb is not None:
        cb(request_id)


class CloneLockInFailed(Exception):
    """The clone was made (and paid for) but the lock-in speech call failed. Not a ProviderError:
    the outcome counts as unknown, so the charge is kept and staff review it (D-079)."""

    def __init__(self, provider_voice_id: str):
        super().__init__("The voice was cloned but the first speech in it failed.")
        self.provider_voice_id = provider_voice_id


# D-065 (R-24, R-74): how long fal keeps the finished video. Sent with the video submission so
# the link the job stores stays playable this long (30 days, matching D-054). Source: fal docs
# "Media expiration", read 2026-11-17.
VIDEO_LIFETIME_SECONDS = 2_592_000
FAL_LIFECYCLE_HEADER = "X-Fal-Object-Lifecycle-Preference"
# How often a queued clone is polled (fal_client's own DEFAULT_QUEUE_POLL_INTERVAL is 0.1 s).
CLONE_POLL_INTERVAL_SECONDS = 1.0
# Request timeout, conflict and rate limit: fal_client would retry these, so they are transient
# and say nothing about the request itself. After a clone is queued they mean an unknown outcome.
UNKNOWN_OUTCOME_4XX = frozenset({408, 409, 429})


@dataclass
class VideoPoll:
    state: str  # "pending" | "done" | "failed"
    data: bytes | None = None  # the video itself (mock): written to our disk
    error: str | None = None
    url: str | None = None  # the provider's link to the video (fal, D-065): never downloaded


@dataclass
class ClonePoll:
    state: str  # "pending" | "done" | "failed" | "unknown"
    provider_voice_id: str | None = None
    error: str | None = None


async def audio_duration_seconds(data: bytes) -> float:
    """Length of an audio file: read directly for WAV, via ffprobe otherwise."""
    try:
        with wave.open(BytesIO(data), "rb") as wav:
            return wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError):
        pass
    # The file is closed before ffprobe opens it and removed afterwards: on Windows another
    # process cannot read a temporary file that Python still holds open.
    tmp = tempfile.NamedTemporaryFile(suffix=".audio", delete=False)
    try:
        with tmp:
            tmp.write(data)
        try:
            process = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", tmp.name,
                stdout=asyncio.subprocess.PIPE,
            )  # fmt: skip
        except FileNotFoundError:
            raise ProviderError("The audio is not WAV and ffprobe is not installed.") from None
        out, _ = await process.communicate()
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    try:
        return float(out.decode().strip())
    except ValueError:
        raise ProviderError("Could not measure the audio length.") from None


def _preset_language_code(settings: Settings, language: str) -> str:
    """The provider's code for `language` with a preset voice. Refused before any call."""
    code = settings.preset_language_codes.get(language)
    if code is None:
        raise ProviderError(f"Ready-made voices are not available in {language}.")
    return code


def mock_tone_hz(preset_voice: str | None) -> float:
    """The mock voice's pitch: 220 Hz without a preset (as before M5.6); otherwise a pitch
    from 300 to 1302 Hz derived from the preset name (crc32 is stable across runs, unlike
    `hash`), so tests can tell preset voices apart. The modulus 1003 is the smallest from 1000
    up that gives each of the 30 catalogue voices its own pitch (a test checks it)."""
    if preset_voice is None:
        return 220.0
    return float(300 + zlib.crc32(preset_voice.encode()) % 1003)


def _first_second_silent(wav_bytes: bytes, threshold: int = 200) -> bool:
    """True when the first second of a 16-bit WAV never rises above `threshold` (out of 32767).
    Used by the mock only. A file that is not 16-bit WAV counts as silent."""
    try:
        with wave.open(BytesIO(wav_bytes), "rb") as wav:
            if wav.getsampwidth() != 2:
                return True
            frames = wav.readframes(wav.getframerate())
    except (wave.Error, EOFError):
        return True
    samples = struct.unpack(f"<{len(frames) // 2}h", frames[: len(frames) // 2 * 2])
    return not samples or max(abs(s) for s in samples) <= threshold


class Provider(Protocol):
    name: str

    async def synthesize_speech(
        self,
        text: str,
        language: str,
        preset_voice: str | None = None,
        custom_voice_id: str | None = None,
    ) -> Speech:
        """Make the voice for `text`. `preset_voice` is a `VoicePreset.provider_voice` value
        (M5.6, R-89); `custom_voice_id` is a cloned voice's provider id (M5.7, D-079). None for
        both keeps today's voice for the language."""
        ...

    async def clone_voice(self, sample: Path, lock_in_text: str, language: str) -> ClonedVoice:
        """Clone the voice in `sample` (paid), then speak `lock_in_text` in it once so the
        provider keeps it. Raise ProviderError only when the provider definitely refused the
        clone; CloneLockInFailed when the clone exists but the lock-in failed; any other error
        means the outcome is unknown."""
        ...

    async def upload_inputs(self, image: Path, audio: Path) -> tuple[str, str]:
        """Make the two files reachable by the provider. Not billed."""
        ...

    async def submit_video(self, image_ref: str, audio_ref: str) -> str:
        """Start the paid video generation and return the provider's request id.
        Raise ProviderError only when the provider definitely refused the
        request; any other error means the outcome is unknown."""
        ...

    async def poll_video(self, request_id: str) -> VideoPoll: ...

    async def poll_clone(self, request_id: str) -> ClonePoll: ...

    def reframe_portrait(self, image: Image.Image, target_ratio: float) -> Image.Image:
        """D-084: return a portrait version of `image` (width/height = `target_ratio`) with the
        person kept whole. Raise ProviderError when this provider cannot do it."""
        ...


class FalProvider:
    name = "fal"

    def reframe_portrait(self, image: Image.Image, target_ratio: float) -> Image.Image:
        """D-084: no AI reframe model is chosen or approved yet (cost and model not verified,
        R-102), so with the real provider a non-portrait photo is refused instead."""
        raise ProviderError(
            "Please upload a portrait photo (taller than it is wide). Landscape and square "
            "photos cannot be used yet."
        )

    def __init__(self, settings: Settings):
        import fal_client  # reads the FAL_KEY environment variable
        import fal_client.client as fal_client_internals

        # Money rule 5: never retry a paid call whose outcome is unknown. fal-client 1.0.3 retries
        # any request up to MAX_ATTEMPTS (10) on timeouts, transport errors and 408/409/429/5xx
        # (fal_client/client.py `_should_retry`, `_async_maybe_retry_request`), which could start a
        # second paid video or voice. One attempt only: an unknown outcome reaches our own code,
        # which flags the job (D-048, Q-19); polling is retried by our poller every cycle anyway.
        fal_client_internals.MAX_ATTEMPTS = 1
        self._fal = fal_client
        self._settings = settings

    async def _download(self, url: str) -> bytes:
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.content

    def _explain(self, action: str, exc: Exception) -> str:
        """Turn a fal error into a message that says what to do about it."""
        from fal_client.client import FalClientHTTPError, FalClientTimeoutError

        text = str(exc)
        if isinstance(exc, FalClientHTTPError) and (
            "balance" in text.lower() or "locked" in text.lower()
        ):
            return (
                f"{action} was refused by fal.ai because the account balance is exhausted. "
                "Nothing was charged. Top up at fal.ai/dashboard/billing and try again."
            )
        if isinstance(exc, (FalClientTimeoutError, TimeoutError)):
            return (
                f"{action} did not finish within {self._settings.voice_timeout_seconds:.0f} "
                "seconds, so the request was cancelled. fal.ai may be busy; try again shortly."
            )
        return f"{action} failed: {text}"

    async def synthesize_speech(
        self,
        text: str,
        language: str,
        preset_voice: str | None = None,
        custom_voice_id: str | None = None,
    ) -> Speech:
        settings = self._settings
        if preset_voice is not None and custom_voice_id is not None:
            raise ValueError("Give a preset voice or a cloned voice, not both.")
        if custom_voice_id is not None:
            # M5.7 cloned voice (D-079): the MiniMax speech model with the clone's id.
            # Not verified (R-94): no fal.ai page shows how a cloned voice id is passed to the
            # speech model. speech-02-hd's page (read 2026-12-11) has no custom-voice field and
            # calls `voice_setting.voice_id` a "predefined voice ID"; it is the likely field
            # (interface sheet) and only the owner's live test can settle it. Its
            # `language_boost` lists Hindi but not Punjabi, so clones are English and Hindi.
            model = settings.clone_tts_model
            arguments = {
                "text": text,
                "voice_setting": {"voice_id": custom_voice_id},
                "language_boost": language,
                "output_format": "url",
            }
        elif preset_voice is not None:
            # M5.6 preset voice (R-89, D-071): spoken by Gemini TTS in every language, built
            # exactly like the Punjabi call below with only the voice and language code changed.
            # Field names, the 30 voice names and the "English (India)", "Hindi (India)",
            # "Punjabi (India)" codes checked on https://fal.ai/models/fal-ai/gemini-3.1-flash-tts/api
            # on 2026-11-17.
            language_code = _preset_language_code(settings, language)
            model = settings.gemini_model
            arguments = {
                "prompt": text,
                "voice": preset_voice,
                "language_code": language_code,
                "output_format": "wav",
            }
        elif language in settings.gemini_voices:
            model = settings.gemini_model
            language_code, voice = settings.gemini_voices[language]
            arguments = {
                "prompt": text,
                "voice": voice,
                "language_code": language_code,
                "output_format": "wav",
            }
        elif settings.voice == "kokoro":
            model, voice = settings.kokoro_voices[language]
            arguments = {"prompt": text, "voice": voice}
        else:
            model = settings.minimax_model
            arguments = {"text": text, "language_boost": language, "output_format": "url"}
        try:
            # On timeout the fal client cancels the request on fal's side too.
            result = await self._fal.subscribe_async(
                model, arguments=arguments, client_timeout=settings.voice_timeout_seconds
            )
            url = result["audio"]["url"]
            data = await self._download(url)
            duration = await audio_duration_seconds(data)
        except Exception as exc:
            raise ProviderError(self._explain("Voice generation", exc)) from exc
        extension = url.rsplit("?", 1)[0].rsplit(".", 1)[-1].lower()
        if extension not in {"mp3", "wav", "flac"}:
            extension = "mp3" if model == settings.minimax_model else "wav"
        return Speech(data=data, extension=extension, duration_seconds=duration)

    async def clone_voice(self, sample: Path, lock_in_text: str, language: str) -> ClonedVoice:
        """M5.7 (D-079), written from the interface sheet (docs/M5.6-PLAN.md). Checked on
        https://fal.ai/models/fal-ai/minimax/voice-clone/llms.txt on 2026-12-11: the inputs
        `audio_url` (a sample of at least 10 s), `noise_reduction` and `need_volume_normalization`,
        the output key `custom_voice_id`, and $1.50 per clone. Read only, not run. Not verified
        (R-94): whether fal bills a refused clone, and the lock-in call's voice field (see
        synthesize_speech). Requires an owner-approved live test (D-076). One attempt only:
        fal_client's retries are off (see __init__).

        Submit, then poll (like submit_video/poll_video), so a refusal is only ever read from the
        submission: once fal has queued the clone, a poll error or a timeout is an unknown
        outcome, never a ProviderError (T-596)."""
        from fal_client.client import FalClientHTTPError

        try:
            audio_url = await self._fal.upload_file_async(sample)
        except Exception as exc:
            # Nothing was cloned yet, so an upload failure is a clear failure.
            raise ProviderError(f"Uploading the voice sample failed: {exc}") from exc
        model = self._settings.clone_model
        try:
            handle = await self._fal.submit_async(
                model,
                arguments={
                    "audio_url": audio_url,
                    "noise_reduction": True,
                    "need_volume_normalization": True,
                },
                # Server-side bound on queue wait, as subscribe_async(client_timeout=...) set it.
                start_timeout=self._settings.voice_timeout_seconds,
            )
        except FalClientHTTPError as exc:
            if 400 <= exc.status_code < 500:
                # fal refused the submission, so nothing was queued (like submit_video).
                raise ProviderError(self._explain("Voice cloning", exc)) from exc
            raise  # unknown outcome: the caller keeps the charge and flags the voice
        # From here the clone is queued at fal and may be billed. Any error or timeout below is
        # an unknown outcome (money rule 5): it is raised as a non-ProviderError so the caller
        # keeps the charge and flags the voice for staff. It is never retried.
        request_id = handle.request_id
        notify_clone_accepted(request_id)
        try:
            result = await asyncio.wait_for(
                self._wait_for_clone(model, request_id),
                timeout=self._settings.voice_timeout_seconds,
            )
        except TimeoutError as exc:
            await self._cancel_quietly(model, request_id)
            raise CloneOutcomeUnknown(
                f"Voice cloning {request_id} did not finish within "
                f"{self._settings.voice_timeout_seconds:.0f} seconds.",
                request_id=request_id,
            ) from exc
        voice_id = result.get("custom_voice_id") if isinstance(result, dict) else None
        if not voice_id:
            raise RuntimeError("The clone response had no custom_voice_id.")  # unknown outcome
        try:
            # The lock-in: one speech call in the new voice, so fal keeps it. fal's voice-clone
            # page (read 2026-12-11): a clone not used with a speech endpoint within 7 days is
            # deleted.
            preview = await self.synthesize_speech(lock_in_text, language, custom_voice_id=voice_id)
        except Exception as exc:
            raise CloneLockInFailed(voice_id) from exc
        return ClonedVoice(provider_voice_id=voice_id, preview=preview)

    async def _wait_for_clone(self, model: str, request_id: str) -> dict:
        """Poll a queued clone until fal reports it completed, then fetch its result. A poll
        error propagates as an unknown outcome (it is not a ProviderError)."""
        from fal_client.client import Completed, FalClientHTTPError

        status = await self._fal.status_async(model, request_id)
        while not isinstance(status, Completed):
            await asyncio.sleep(CLONE_POLL_INTERVAL_SECONDS)
            status = await self._fal.status_async(model, request_id)
        if status.error:
            # Not verified (R-94): whether fal bills a clone that completed with an error.
            # Treated like poll_video: fal's own verdict on a finished request is a failure.
            raise ProviderError(f"Voice cloning failed: {status.error}")
        try:
            # result_async (handle.get) polls the status once more before fetching the result.
            result = await self._fal.result_async(model, request_id)
        except FalClientHTTPError as exc:
            if 400 <= exc.status_code < 500 and exc.status_code not in UNKNOWN_OUTCOME_4XX:
                # Not verified (R-94): a 4xx on the result of a request fal reported completed
                # is taken as the model's verdict (for example a rejected sample), not a
                # transient problem, so it stays a clear refusal.
                raise ProviderError(self._explain("Voice cloning", exc)) from exc
            raise
        return result if isinstance(result, dict) else {}

    async def _cancel_quietly(self, model: str, request_id: str) -> None:
        """Best effort: ask fal to stop a clone we gave up on. The outcome stays unknown."""
        try:
            await asyncio.wait_for(self._fal.cancel_async(model, request_id), timeout=5)
        except Exception:
            pass

    async def upload_inputs(self, image: Path, audio: Path) -> tuple[str, str]:
        try:
            image_url, audio_url = await asyncio.gather(
                self._fal.upload_file_async(image), self._fal.upload_file_async(audio)
            )
        except Exception as exc:
            raise ProviderError(f"Uploading inputs failed: {exc}") from exc
        return image_url, audio_url

    async def submit_video(self, image_ref: str, audio_ref: str) -> str:
        from fal_client.client import FalClientHTTPError

        try:
            handle = await self._fal.submit_async(
                self._settings.video_model,
                arguments={"image_url": image_ref, "audio_url": audio_ref},
                # D-065: keep the output 30 days. fal_client 1.0.3 `AsyncClient.submit` merges
                # `headers` into the queue POST.
                headers={
                    FAL_LIFECYCLE_HEADER: json.dumps(
                        {"expiration_duration_seconds": VIDEO_LIFETIME_SECONDS}
                    )
                },
            )
        except FalClientHTTPError as exc:
            if 400 <= exc.status_code < 500:
                # fal definitely refused the request, so nothing was started.
                raise ProviderError(self._explain("Video generation", exc)) from exc
            raise
        return handle.request_id

    async def poll_video(self, request_id: str) -> VideoPoll:
        """Network errors and provider 5xx responses propagate so the caller
        retries on the next poll instead of abandoning a paid generation.
        A finished video comes back as fal's link and is not downloaded (D-065, R-24)."""
        from fal_client.client import Completed, FalClientHTTPError

        status = await self._fal.status_async(self._settings.video_model, request_id)
        if not isinstance(status, Completed):
            return VideoPoll("pending")
        if status.error:
            return VideoPoll("failed", error=f"Video generation failed: {status.error}")
        try:
            result = await self._fal.result_async(self._settings.video_model, request_id)
        except FalClientHTTPError as exc:
            if exc.status_code >= 500:
                raise
            # The request is finished, so a 4xx here is the model's verdict
            # (for example a rejected input), not a transient polling problem.
            return VideoPoll("failed", error=f"Video generation failed: {exc}")
        url = (result.get("video") or {}).get("url")
        if not url:
            return VideoPoll("failed", error="Provider returned no video.")
        return VideoPoll("done", url=url)

    async def poll_clone(self, request_id: str) -> ClonePoll:
        """Query an existing queued clone once without ever submitting a new clone."""
        from fal_client.client import Completed, FalClientHTTPError

        model = self._settings.clone_model
        status = await self._fal.status_async(model, request_id)
        if not isinstance(status, Completed):
            return ClonePoll("pending")
        if status.error:
            return ClonePoll("failed", error=f"Voice cloning failed: {status.error}")
        try:
            result = await self._fal.result_async(model, request_id)
        except FalClientHTTPError as exc:
            if 400 <= exc.status_code < 500 and exc.status_code not in UNKNOWN_OUTCOME_4XX:
                return ClonePoll("failed", error=self._explain("Voice cloning", exc))
            return ClonePoll("unknown", error=str(exc))
        voice_id = result.get("custom_voice_id") if isinstance(result, dict) else None
        if not voice_id:
            return ClonePoll("unknown", error="The clone response had no custom_voice_id.")
        return ClonePoll("done", provider_voice_id=voice_id)


class MockProvider:
    """Free stand-in: a tone for speech, and a still-image video made with ffmpeg."""

    name = "mock"
    chars_per_second = 15.0
    polls_before_done = 2

    def __init__(self, settings: Settings):
        self._settings = settings
        self._videos: dict[str, dict] = {}
        self._clones: dict[str, dict] = {}
        self.submit_count = 0
        self.clone_count = 0
        # Deterministic scenario selector for the next clone_voice() call:
        # "done" | "delayed" | "lock_in_fails" | "confirmed_failure" | "unknown".
        self.next_clone_outcome: str = "done"
        # The `custom_voice_id` of every speech call, in order (None for other voices).
        self.custom_voice_calls: list[str | None] = []

    async def clone_voice(self, sample: Path, lock_in_text: str, language: str) -> ClonedVoice:
        """`mock-clone-<crc32 of the sample>`. A sample whose first second is silent is a clear
        refusal (ProviderError), so tests can make one."""
        self.clone_count += 1
        data = sample.read_bytes()
        if _first_second_silent(data):
            raise ProviderError(
                "The voice sample is silent. Please record again, speaking clearly."
            )
        voice_id = f"mock-clone-{zlib.crc32(data):08x}"
        request_id = f"mock-clone-req-{zlib.crc32(data):08x}-{self.clone_count}"
        notify_clone_accepted(request_id)
        outcome = self.next_clone_outcome
        self.next_clone_outcome = "done"
        if outcome == "delayed":
            self._clones[request_id] = {
                "outcome": "done",
                "provider_voice_id": voice_id,
                "polls": 0,
            }
            raise CloneOutcomeUnknown("Mock clone delayed.", request_id=request_id)
        if outcome == "confirmed_failure":
            self._clones[request_id] = {
                "outcome": "failed",
                "error": "Mock clone failed.",
                "polls": 0,
            }
            raise CloneOutcomeUnknown("Mock clone failed after queue.", request_id=request_id)
        if outcome == "unknown":
            self._clones[request_id] = {"outcome": "unknown", "polls": 0}
            raise CloneOutcomeUnknown("Mock clone outcome unknown.", request_id=request_id)
        if outcome == "lock_in_fails":
            self._clones[request_id] = {
                "outcome": "done",
                "provider_voice_id": voice_id,
                "polls": 0,
            }
            raise CloneLockInFailed(voice_id)
        self._clones[request_id] = {"outcome": "done", "provider_voice_id": voice_id, "polls": 0}
        preview = await self.synthesize_speech(lock_in_text, language, custom_voice_id=voice_id)
        return ClonedVoice(provider_voice_id=voice_id, preview=preview)

    async def poll_clone(self, request_id: str) -> ClonePoll:
        entry = self._clones.get(request_id)
        if entry is None:
            return ClonePoll("unknown", error="Unknown mock clone request.")
        entry["polls"] += 1
        if entry["outcome"] == "done":
            if entry["polls"] < self.polls_before_done:
                return ClonePoll("pending")
            return ClonePoll("done", provider_voice_id=entry["provider_voice_id"])
        if entry["outcome"] == "failed":
            return ClonePoll("failed", error=entry.get("error"))
        return ClonePoll("unknown")

    async def synthesize_speech(
        self,
        text: str,
        language: str,
        preset_voice: str | None = None,
        custom_voice_id: str | None = None,
    ) -> Speech:
        if preset_voice is not None and custom_voice_id is not None:
            raise ValueError("Give a preset voice or a cloned voice, not both.")
        if preset_voice is not None:
            _preset_language_code(self._settings, language)  # same refusal as the fal provider
        self.custom_voice_calls.append(custom_voice_id)
        frequency = mock_tone_hz(custom_voice_id or preset_voice)
        duration = max(1.0, len(text) / self.chars_per_second)
        rate = 16000
        buffer = BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(
                b"".join(
                    struct.pack("<h", int(6000 * math.sin(2 * math.pi * frequency * i / rate)))
                    for i in range(int(duration * rate))
                )
            )
        return Speech(data=buffer.getvalue(), extension="wav", duration_seconds=duration)

    async def upload_inputs(self, image: Path, audio: Path) -> tuple[str, str]:
        return str(image), str(audio)

    def reframe_portrait(self, image: Image.Image, target_ratio: float) -> Image.Image:
        """Free stand-in for an AI reframe (D-084): the photo, whole and unchanged, centred on a
        taller canvas whose top and bottom are a blurred, slightly darker copy of the photo."""
        self.reframe_count = getattr(self, "reframe_count", 0) + 1
        rgb = image.convert("RGB")
        w, h = rgb.size
        new_h = max(h, round(w / target_ratio))
        new_h += new_h % 2
        scale = new_h / h
        fill = rgb.resize((max(w, round(w * scale)), new_h), Image.Resampling.BILINEAR)
        left = (fill.width - w) // 2
        fill = fill.crop((left, 0, left + w, new_h)).filter(ImageFilter.GaussianBlur(w * 0.04))
        canvas = ImageEnhance.Brightness(fill).enhance(0.8)
        canvas.paste(rgb, (0, (new_h - h) // 2))
        return canvas

    async def submit_video(self, image_ref: str, audio_ref: str) -> str:
        self.submit_count += 1
        request_id = f"mock-{uuid.uuid4().hex}"
        self._videos[request_id] = {"image": image_ref, "audio": audio_ref, "polls": 0}
        return request_id

    async def poll_video(self, request_id: str) -> VideoPoll:
        entry = self._videos.get(request_id)
        if entry is None:
            # The mock keeps requests in memory, so they do not survive a restart.
            return VideoPoll("failed", error="Mock request was lost when the server restarted.")
        entry["polls"] += 1
        if entry["polls"] < self.polls_before_done:
            return VideoPoll("pending")
        return VideoPoll("done", data=await self._render(entry["image"], entry["audio"]))

    async def _render(self, image: str, audio: str) -> bytes:
        out = Path(image).parent / "mock-render.mp4"
        try:
            process = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", image, "-i", audio,
                "-vf", "scale=480:-2", "-c:v", "libx264", "-tune", "stillimage",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(out),
            )  # fmt: skip
            await process.wait()
            if process.returncode == 0:
                return out.read_bytes()
        except FileNotFoundError:
            pass  # ffmpeg is not installed
        finally:
            out.unlink(missing_ok=True)
        return b"mock video: install ffmpeg to get a playable file"


def build_provider(settings: Settings) -> Provider:
    if settings.provider == "fal":
        return FalProvider(settings)
    if settings.provider == "mock":
        return MockProvider(settings)
    raise ValueError(f"Unknown AVATAR_PROVIDER {settings.provider!r}; use 'mock' or 'fal'.")
