"""D-094: the free Mithi v2 Flash voice for YouTube narration (worker only).

These tests never load the real model: the engine is replaced by a fake. The real model is
checked when the worker image is built (a short line is spoken as the worker user).
"""

from __future__ import annotations

import sys
import wave
from pathlib import Path

import pytest

from app.core.config import Settings

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker import atelier, mithi_voice  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402


class _FakeMithi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def synthesize(self, text: str, lang: str, voice: str) -> list[float]:
        self.calls.append((text, lang, voice))
        return [0.0, 0.5, -1.0, 0.25] * 6000  # one second at 24 kHz


@pytest.fixture
def fake_mithi(monkeypatch: pytest.MonkeyPatch) -> _FakeMithi:
    fake = _FakeMithi()
    monkeypatch.setattr(mithi_voice, "_load_engine", lambda model_dir, threads: fake)
    return fake


def _no_network(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("the Mithi voice must not call fal.ai")


def test_one_fixed_voice_for_each_youtube_language_and_never_siddhant() -> None:
    """D-094 (owner, 2026-12-18): the customer picks only the language; every YouTube language
    has a Mithi voice, and the voice with unclear rights is never used."""
    assert set(mithi_voice.MITHI_VOICES) == set(Settings().languages)
    codes = {lang: code for lang, (code, _voice) in mithi_voice.MITHI_VOICES.items()}
    assert codes == {"English": "en", "Hindi": "hi", "Punjabi": "pa"}
    assert all(voice != "siddhant" for _code, voice in mithi_voice.MITHI_VOICES.values())


def test_mithi_speaks_the_language_in_its_fixed_voice(
    fake_mithi: _FakeMithi, tmp_path: Path
) -> None:
    """D-094: Hindi narration goes to Mithi as "hi" in the fixed voice; a 24 kHz WAV comes back."""
    out = mithi_voice.synthesize_narration(
        narration="  एक छोटा रोबोट।  ",
        language="Hindi",
        out_path=tmp_path / "voiceover.wav",
        model_dir=tmp_path,
        threads=2,
    )
    assert fake_mithi.calls == [("एक छोटा रोबोट।", "hi", mithi_voice.MITHI_VOICES["Hindi"][1])]
    with wave.open(str(out), "rb") as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (1, 2, 24_000)
        assert wf.getnframes() == 24_000


def test_mithi_audio_is_peak_limited_so_it_never_clips(tmp_path: Path) -> None:
    """D-094: Mithi's raw audio can touch full scale; the file is scaled to about -1 dBFS."""
    path = tmp_path / "v.wav"
    mithi_voice._write_wav(path, [0.0, 1.0, -1.0, 0.5])
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    peak = max(abs(int.from_bytes(raw[i : i + 2], "little", signed=True)) for i in range(0, 8, 2))
    assert peak == round(0.89 * 32767)


@pytest.mark.parametrize(
    ("narration", "language", "reason"),
    [
        ("Hello there.", "Tamil", "does not speak"),
        ("   ", "English", "no narration"),
    ],
)
def test_mithi_refuses_what_it_cannot_speak(
    fake_mithi: _FakeMithi, tmp_path: Path, narration: str, language: str, reason: str
) -> None:
    """D-092/D-094: no silent fallback; an unsupported language or empty text fails clearly."""
    with pytest.raises(mithi_voice.MithiVoiceError, match=reason):
        mithi_voice.synthesize_narration(
            narration=narration,
            language=language,
            out_path=tmp_path / "v.wav",
            model_dir=tmp_path,
            threads=1,
        )
    assert fake_mithi.calls == []


def test_silent_or_empty_model_output_fails_the_voice(tmp_path: Path) -> None:
    """D-094: a model that returns nothing or silence is an error, never a silent video."""
    with pytest.raises(mithi_voice.MithiVoiceError, match="no audio"):
        mithi_voice._write_wav(tmp_path / "a.wav", [])
    with pytest.raises(mithi_voice.MithiVoiceError, match="silent"):
        mithi_voice._write_wav(tmp_path / "b.wav", [0.0] * 100)


def test_missing_model_folder_fails_clearly(tmp_path: Path) -> None:
    """D-094: without the model in the image the job fails with a plain reason."""
    with pytest.raises(mithi_voice.MithiVoiceError, match="not installed"):
        mithi_voice._load_engine(tmp_path / "nowhere", 1)


def test_youtube_voice_step_uses_mithi_without_a_fal_key(
    fake_mithi: _FakeMithi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-094: with the Mithi engine the voiceover is made locally, costs nothing and needs no
    fal.ai key or network call."""
    monkeypatch.setattr(atelier.httpx, "Client", _no_network)
    path, cost = atelier.prepare_voiceover_sync(
        narration="A small blue robot found a glowing seed.",
        language="English",
        work_dir=tmp_path,
        duration_seconds=10,
        fal_key="",
        voice_preference="minimax",
        voice_engine="mithi",
        mithi_model_dir=tmp_path,
        mithi_threads=2,
    )
    assert cost == 0.0 and path.name == "voiceover.wav" and path.is_file()
    assert fake_mithi.calls[0][1] == "en"


def test_youtube_voice_speaks_whatever_avatar_provider_says(
    fake_mithi: _FakeMithi, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-102: AVATAR_PROVIDER belongs to the talking-head backend. With it at mock (the server's
    safe setting) or fal, the YouTube worker still speaks with Mithi, never calls fal.ai, and does
    not even read the setting."""
    monkeypatch.setattr(atelier.httpx, "Client", _no_network)
    monkeypatch.delenv("YT_VOICE_ENGINE", raising=False)
    for value in ("mock", "fal", ""):
        monkeypatch.setenv("AVATAR_PROVIDER", value)
        settings = WorkerSettings()
        assert not hasattr(settings, "provider")
        path, cost = atelier.prepare_voiceover_sync(
            narration="A small blue robot found a glowing seed.",
            language="English",
            work_dir=tmp_path / (value or "unset"),
            duration_seconds=10,
            fal_key="a-key-that-must-not-be-used",
            voice_preference=settings.voice,
            voice_engine=settings.voice_engine,
            mithi_model_dir=tmp_path,
            mithi_threads=1,
        )
        assert cost == 0.0 and path.is_file()
    assert len(fake_mithi.calls) == 3


def test_fal_engine_keeps_the_old_youtube_voice_path(
    fake_mithi: _FakeMithi, tmp_path: Path
) -> None:
    """D-094: YT_VOICE_ENGINE=fal keeps the fal.ai path (here: no key, so the old silent WAV)."""
    path, cost = atelier.prepare_voiceover_sync(
        narration="Hello.",
        language="English",
        work_dir=tmp_path,
        duration_seconds=2,
        fal_key="",
        voice_preference="minimax",
        voice_engine="fal",
    )
    assert cost == 0.0 and path.is_file() and fake_mithi.calls == []


def test_worker_voice_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """D-094: Mithi is the default YouTube voice; the setting is the worker's own, not the
    AVATAR_VOICE the talking-head backend reads."""
    monkeypatch.delenv("YT_VOICE_ENGINE", raising=False)
    monkeypatch.delenv("YT_MITHI_MODEL_DIR", raising=False)
    monkeypatch.delenv("YT_MITHI_THREADS", raising=False)
    settings = WorkerSettings()
    assert settings.voice_engine == "mithi"
    assert settings.mithi_model_dir == Path("/opt/mithi")
    assert settings.mithi_threads == 4
    monkeypatch.setenv("YT_VOICE_ENGINE", "fal")
    assert WorkerSettings().voice_engine == "fal"
    monkeypatch.setenv("YT_VOICE_ENGINE", "piper")
    with pytest.raises(ValueError, match="YT_VOICE_ENGINE"):
        WorkerSettings()


def test_talking_head_backend_does_not_use_mithi() -> None:
    """Owner, 2026-12-18: the talking-head voice stays on fal.ai. Nothing in backend/app uses
    Mithi, and the backend's AVATAR_VOICE still allows only its fal.ai voices."""
    app_dir = ROOT_DIR / "backend" / "app"
    for py in app_dir.rglob("*.py"):
        assert "mithi" not in py.read_text(encoding="utf-8").lower(), py
    assert Settings().voice in ("minimax", "kokoro")
