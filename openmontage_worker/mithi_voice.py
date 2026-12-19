"""Free local narration voice for YouTube videos: Mithi v2 Flash (Oomni AI, Apache-2.0), D-094.

Runs on the worker's CPU, so a YouTube voiceover needs no fal.ai call. Only the YouTube worker
uses it; the talking-head videos keep their fal.ai voice (backend, untouched).

The customer chooses only the language (owner, 2026-12-18). Each language has one fixed voice,
set in MITHI_VOICES below: Vaidehi, a v2 female voice that was in the samples the owner heard. To
change a voice, change it there. "siddhant" is never used: its upstream voice rights are not clear
(Oomni's reply on the model's discussion #3).

The model folder is baked into the worker image at a pinned revision (see the Dockerfile). Its
`run.py` is loaded from that folder under a private module name; nothing is downloaded at run time.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import threading
import time
import wave
from array import array
from pathlib import Path
from typing import Any

log = logging.getLogger("openmontage_worker")

# Frameforge language -> (Mithi language code, voice). One voice per language, no customer choice.
MITHI_VOICES: dict[str, tuple[str, str]] = {
    "English": ("en", "vaidehi"),
    "Hindi": ("hi", "vaidehi"),
    "Punjabi": ("pa", "vaidehi"),
}
_BLOCKED_VOICES = frozenset({"siddhant"})
SAMPLE_RATE = 24_000
_PEAK = 0.89  # about -1 dBFS: headroom so the 16-bit file never clips

_lock = threading.Lock()
_engine: Any = None
_engine_key: tuple[str, int] | None = None


class MithiVoiceError(RuntimeError):
    """The Mithi voice could not be made. The message is for logs, not customers."""


def _load_engine(model_dir: Path, threads: int) -> Any:
    """Load the model once per worker process (about 1-2 s) and reuse it for every job."""
    global _engine, _engine_key
    key = (str(model_dir), threads)
    with _lock:
        if _engine is not None and _engine_key == key:
            return _engine
        run_py = model_dir / "run.py"
        if not run_py.is_file():
            raise MithiVoiceError(f"the Mithi model is not installed at {model_dir}")
        # The model folder is local; never let transformers or the hub go online.
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        try:
            import torch  # type: ignore[import-not-found]  # worker image only

            torch.set_num_threads(threads)
            spec = importlib.util.spec_from_file_location("ff_mithi_run", run_py)
            if spec is None or spec.loader is None:
                raise MithiVoiceError(f"cannot load {run_py}")
            module = importlib.util.module_from_spec(spec)
            sys.modules["ff_mithi_run"] = module
            spec.loader.exec_module(module)
            started = time.monotonic()
            engine = module.Mithi(model_dir=str(model_dir), device="cpu")
        except MithiVoiceError:
            raise
        except Exception as exc:  # noqa: BLE001 - any load failure fails the job with a clear reason
            raise MithiVoiceError(f"the Mithi model could not be loaded: {exc}") from exc
        log.info(
            "mithi | model loaded in %.1fs (%d CPU threads)", time.monotonic() - started, threads
        )
        _engine, _engine_key = engine, key
        return engine


def _write_wav(path: Path, audio: Any) -> None:
    """Float audio in [-1, 1] -> 16-bit mono WAV, peak-limited to about -1 dBFS.

    Plain Python (no numpy) so it can be tested without the model's libraries.
    """
    samples = [float(x) for x in audio]
    if not samples:
        raise MithiVoiceError("Mithi returned no audio")
    peak = max(abs(x) for x in samples)
    if peak <= 1e-4:
        raise MithiVoiceError("Mithi returned silent audio")
    scale = _PEAK / peak * 32767.0
    pcm = array("h", (round(x * scale) for x in samples))
    if sys.byteorder != "little":
        pcm.byteswap()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def synthesize_narration(
    *,
    narration: str,
    language: str,
    out_path: Path,
    model_dir: Path,
    threads: int,
) -> Path:
    """Speak the narration in the language's fixed Mithi voice and write a WAV to out_path."""
    text = narration.strip()
    if not text:
        raise MithiVoiceError("there is no narration to speak")
    if language not in MITHI_VOICES:
        raise MithiVoiceError(
            f"the Mithi voice does not speak {language!r} (one of {', '.join(MITHI_VOICES)})"
        )
    lang_code, voice = MITHI_VOICES[language]
    if voice in _BLOCKED_VOICES:
        raise MithiVoiceError(f"the voice {voice!r} is not allowed")
    engine = _load_engine(model_dir, threads)
    started = time.monotonic()
    try:
        audio = engine.synthesize(text, lang=lang_code, voice=voice)
    except Exception as exc:  # noqa: BLE001 - surface as a voice failure, never as silence
        raise MithiVoiceError(f"Mithi could not speak the narration: {exc}") from exc
    _write_wav(out_path, audio)
    took = time.monotonic() - started
    seconds = len(audio) / SAMPLE_RATE
    log.info(
        "mithi | %s voice (%s): %.1fs of speech in %.1fs, %d characters",
        language,
        voice,
        seconds,
        took,
        len(text),
    )
    return out_path
