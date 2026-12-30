"""Standalone Claude planner, Fal voice synthesis, and HyperFrames Atelier HTML generator.

Keeps `openmontage_worker` 100% self-contained (zero imports from `backend/app`) so Docker
worker pools run the exact same prompt-driven pipeline as the backend in-process worker.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .claude_auth import PAID_CLAUDE_ENV_KEYS
from .claude_cli import flatten_messages, run_claude_print
from .kit import kit_brief, kit_symbols, stage_page
from .mithi_voice import synthesize_narration
from .scene_changes import add_scene_fades
from .style_guide import (
    atelier_style_system_text,
    character_page_problems,
    planner_style_system_text,
    reference_brief,
    repair_request,
)

log = logging.getLogger("openmontage_worker")

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
_HTML_FENCE_RE = re.compile(r"^\s*```(?:html)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

_PLANNER_PROMPT = (
    "You are a concise YouTube video planner. Return strict JSON only with keys: "
    '"title" (string), "narration" (string), and "scenes" (list of objects with '
    '"duration_seconds", "on_screen_text", "narration", "visual_query", '
    '"asset_type", and "transition"). Sum of scene durations must approximate '
    "the requested target duration. Keep scenes structured for deterministic rendering."
)

_ATELIER_PROMPT = (
    "You are an expert motion designer authoring a single-file HyperFrames HTML5 + inline SVG + "
    "GSAP composition (1920x1080 landscape). Output ONLY valid HTML starting with "
    "<!DOCTYPE html>.\n"
    "Strict technical contract so OpenMontage `hyperframes check` & Chromium capture pass:\n"
    '1. Include `<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js">'
    "</script>`.\n"
    '2. Root container: `<div data-composition-id="root" data-start="0" '
    'data-duration="TOTAL_DUR" data-width="1920" data-height="1080">` with CSS '
    "`width:1920px;height:1080px;position:relative;overflow:hidden`.\n"
    '3. For each scene create a full-frame `<section id="scene-i" class="clip" '
    'data-start="IN_S" data-duration="DUR_S" data-track-index="1">` containing custom '
    "inline `<svg>` illustrations/characters matching the user's topic (expressive faces, "
    "characters, limbs, props, dynamic backgrounds, speech bubbles, kinetic typography).\n"
    '4. Include `<audio id="nar-0" data-start="0" data-duration="AUDIO_DUR" '
    'data-track-index="2" src="AUDIO_REL_SRC" data-volume="1"></audio>` inside root.\n'
    "5. Pause timeline cleanly for deterministic frame capture: "
    "`window.__timelines = window.__timelines || {}; const tl = gsap.timeline({ paused: true }); "
    '...; window.__timelines["root"] = tl;` NEVER set `visibility:hidden` or animate `visibility`, '
    "`display`, or `autoAlpha` on `.clip` elements—HyperFrames manages clip visibility via "
    "`data-start` and `data-duration` automatically! Animate only inner SVG groups/characters "
    "and captions. Keep high contrast using system-ui sans-serif; do not fetch external images."
)

_KOKORO_MODELS: dict[str, tuple[str, str]] = {
    "English": ("fal-ai/kokoro/american-english", "af_heart"),
    "Hindi": ("fal-ai/kokoro/hindi", "hf_alpha"),
}
_GEMINI_VOICES: dict[str, tuple[str, str]] = {"Punjabi": ("Punjabi (India)", "Charon")}


@dataclass(frozen=True)
class WorkerAtelierResult:
    workspace_dir: Path
    used_llm: bool
    llm_cost_usd: float
    total_duration_seconds: float
    cuts: list[dict[str, Any]]
    assets: list[dict[str, Any]]
    index_html: str = ""


class WorkerAtelierError(RuntimeError):
    """Claude could not plan or author an acceptable animation; the job fails (no template)."""


def call_claude_sync(
    *,
    claude_cli: str,
    model: str,
    system_text: str,
    user_message: str,
    max_tokens: int,
    timeout_seconds: float = 180.0,
    messages: list[dict[str, str]] | None = None,
) -> tuple[str, float]:
    """Run one prompt through Claude Code's CLI (`claude -p`); return (text, cost in USD).

    `max_tokens` is kept for call-site compatibility; the CLI has no such flag.
    """
    del max_tokens
    res = run_claude_print(
        cli=claude_cli,
        model=model,
        system_prompt=system_text,
        user_prompt=flatten_messages(messages) if messages else user_message,
        timeout_seconds=timeout_seconds,
        drop_env=PAID_CLAUDE_ENV_KEYS,
    )
    return res.text, res.cost_usd


def plan_scenes_sync(
    *,
    prompt: str,
    language: str,
    pipeline: str,
    tier: str,
    target_duration_seconds: int,
    claude_cli: str,
    model: str,
    timeout_seconds: float = 180.0,
    extra_instruction: str = "",
) -> tuple[dict[str, Any], float]:
    """Scene plan from Claude through the CLI. No offline scenes (D-092): without Claude, or if
    Claude's answer is not a usable plan, the job fails with WorkerAtelierError."""
    if not claude_cli:
        raise WorkerAtelierError(
            "Claude is off (AVATAR_CLAUDE_MODE=mock or the Claude CLI was not found), so this "
            "video cannot be planned or animated"
        )
    raw, cost = call_claude_sync(
        claude_cli=claude_cli,
        timeout_seconds=timeout_seconds,
        model=model,
        system_text=_PLANNER_PROMPT + "\n\n" + planner_style_system_text(),
        user_message=(
            f"Topic: {prompt}\nLanguage: {language}\n"
            "Visual approach: Choose the creative style that best matches the topic "
            "(character animation, explainer, storytelling, or documentary).\n"
            f"Target duration seconds: {target_duration_seconds}\n"
            f"{reference_brief(prompt, pipeline)}\n"
            + (f"{extra_instruction}\n" if extra_instruction else "")
            + "Return strict JSON only."
        ),
        max_tokens=1500,
    )
    cleaned = raw.strip()
    m = _JSON_FENCE_RE.match(cleaned)
    if m:
        cleaned = m.group(1).strip()
    try:
        parsed = json.loads(cleaned)
    except ValueError as exc:
        raise WorkerAtelierError("Claude's scene plan was not valid JSON") from exc
    if not isinstance(parsed, dict) or not parsed.get("scenes"):
        raise WorkerAtelierError("Claude's scene plan has no scenes")
    parsed.setdefault("language", language)
    parsed.setdefault("pipeline", pipeline)
    parsed.setdefault("tier", tier)
    if not parsed.get("narration"):
        parsed["narration"] = " ".join(
            str(s.get("narration", "")).strip() for s in parsed["scenes"] if s.get("narration")
        )
    return parsed, cost


def write_silent_wav(path: Path, duration_seconds: float, sample_rate: int = 48000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = max(sample_rate, int(round(duration_seconds * sample_rate)))
    chunk = b"\x00\x00\x00\x00" * 4096
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        rem = frames
        while rem > 0:
            take = min(4096, rem)
            wf.writeframes(chunk[: take * 4] if take < 4096 else chunk)
            rem -= take
    return path


def _extract_audio_url(body: Any) -> str | None:
    if not isinstance(body, dict):
        return None
    for key in ("audio_url", "url"):
        if isinstance(body.get(key), str):
            return str(body[key])
    audio = body.get("audio")
    if isinstance(audio, dict) and isinstance(audio.get("url"), str):
        return str(audio["url"])
    return None


def prepare_voiceover_sync(
    *,
    narration: str,
    language: str,
    work_dir: Path,
    duration_seconds: float,
    fal_key: str,
    voice_preference: str,
    voice_engine: str = "mithi",
    mithi_model_dir: Path | None = None,
    mithi_threads: int = 4,
) -> tuple[Path, float]:
    """Generate the voiceover: Mithi on this CPU (free, D-094), or fal.ai only when
    YT_VOICE_ENGINE=fal and a key is set.

    AVATAR_PROVIDER (the talking-head videos' provider) plays no part (D-102): the server keeps it
    at mock so no talking-head call is paid by mistake, and the YouTube voice still speaks.
    A worker in YT_WORKER_MODE=mock never gets here: it renders a test video with no voice.
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    if voice_engine == "mithi":
        if mithi_model_dir is None:
            raise RuntimeError("the Mithi voice is on but no model folder is set")
        # Same 800-character limit as the fal.ai path (owner to decide on lifting it).
        path = synthesize_narration(
            narration=narration.strip()[:800],
            language=language,
            out_path=work_dir / "voiceover.wav",
            model_dir=mithi_model_dir,
            threads=mithi_threads,
        )
        return path, 0.0
    if not fal_key.strip():
        return write_silent_wav(work_dir / "voiceover.wav", duration_seconds), 0.0

    clipped = narration.strip()[:800]
    if language in _GEMINI_VOICES:
        lang_code, voice_name = _GEMINI_VOICES[language]
        model = "fal-ai/gemini-3.1-flash-tts"
        args: dict[str, Any] = {
            "prompt": clipped,
            "voice": voice_name,
            "language_code": lang_code,
            "output_format": "wav",
        }
        ext = "wav"
        per_char = 0.00005
    elif voice_preference == "kokoro" and language in _KOKORO_MODELS:
        model, voice_name = _KOKORO_MODELS[language]
        args = {"prompt": clipped, "voice": voice_name}
        ext = "wav"
        per_char = 0.00002
    else:
        model = "fal-ai/minimax/speech-02-hd"
        args = {"text": clipped, "language_boost": language, "output_format": "url"}
        ext = "mp3"
        per_char = 0.00002

    headers = {"Authorization": f"Key {fal_key.strip()}", "Content-Type": "application/json"}
    with httpx.Client(timeout=90.0) as client:
        resp = client.post(f"https://fal.run/{model}", headers=headers, json=args)
        if resp.status_code >= 400:
            raise RuntimeError(f"fal TTS returned {resp.status_code}")
        url = _extract_audio_url(resp.json())
        if not url:
            raise RuntimeError("fal TTS response did not include an audio URL.")
        dl = client.get(url)
        dl.raise_for_status()
        audio_bytes = dl.content

    if url.lower().split("?")[0].endswith(".wav"):
        ext = "wav"
    elif url.lower().split("?")[0].endswith(".mp3"):
        ext = "mp3"
    audio_path = work_dir / f"voiceover.{ext}"
    audio_path.write_bytes(audio_bytes)
    return audio_path, round(len(clipped) * per_char, 5)


def media_duration_seconds(path: Path) -> float:
    if not path.is_file():
        return 0.0
    ffprobe = shutil.which("ffprobe")
    if ffprobe is not None:
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if probe.returncode == 0:
            try:
                return max(0.0, float(probe.stdout.strip()))
            except ValueError:
                pass
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                rate = wf.getframerate()
                return wf.getnframes() / float(rate) if rate > 0 else 0.0
        except Exception:
            return 0.0
    return 0.0


def scale_scenes_to_audio(
    scenes: list[dict[str, Any]], audio_duration: float
) -> list[dict[str, Any]]:
    copied = [dict(s) for s in scenes]
    total_dur = sum(max(2.0, float(s.get("duration_seconds") or 5.0)) for s in copied) or 1.0
    scale = (audio_duration / total_dur) if audio_duration > total_dur else 1.0
    for s in copied:
        base = max(2.0, float(s.get("duration_seconds") or 5.0))
        s["duration_seconds"] = round(base * scale, 2)
    return copied


def write_workspace(work_dir: Path, audio_path: Path, index_html: str) -> Path:
    workspace = work_dir / "hyperframes"
    assets_dir = workspace / "assets"
    (workspace / "compositions").mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)
    dest = assets_dir / audio_path.name
    if not dest.exists() or dest.stat().st_size != audio_path.stat().st_size:
        shutil.copy2(audio_path, dest)
    (workspace / "hyperframes.json").write_text(
        json.dumps(
            {
                "registry": "https://raw.githubusercontent.com/heygen-com/hyperframes/main/registry",
                "paths": {
                    "blocks": "compositions",
                    "components": "compositions/components",
                    "assets": "assets",
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (workspace / "index.html").write_text(index_html, encoding="utf-8")
    return workspace


def atelier_cuts(scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The compose step's cuts for an Atelier page: one per scene, laid end to end."""
    cuts: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, scene in enumerate(scenes, start=1):
        dur = float(scene.get("duration_seconds") or 5.0)
        in_s = round(cursor, 3)
        out_s = round(cursor + dur, 3)
        cuts.append(
            {
                "id": f"cut_{idx}",
                "scene_id": f"scene_{idx}",
                "type": "composition",
                "in_seconds": in_s,
                "out_seconds": out_s,
                "text": str(scene.get("on_screen_text") or ""),
                "narration": str(scene.get("narration") or ""),
            }
        )
        cursor = out_s
    return cuts


def build_atelier_workspace_sync(
    *,
    job: dict[str, Any],
    plan: dict[str, Any],
    scenes: list[dict[str, Any]],
    audio_path: Path,
    audio_duration: float,
    work_dir: Path,
    claude_cli: str,
    model: str,
    timeout_seconds: float = 180.0,
    repair: tuple[str, list[str]] | None = None,
    max_attempts: int = 2,
    extra_context: str = "",
    kit_svg: str = "",
) -> WorkerAtelierResult:
    """Claude authors the character-animated page; no template fallback (D-092). See the
    backend's generate_atelier_workspace, which this mirrors."""
    total_duration = round(sum(float(s.get("duration_seconds") or 5.0) for s in scenes), 3)
    audio_rel_src = f"assets/{audio_path.name}"
    audio_dur = round(
        min(audio_duration, total_duration) if audio_duration > 0 else total_duration, 3
    )

    cuts = atelier_cuts(scenes)

    assets = [{"id": "narration_audio", "type": "audio", "path": str(audio_path)}]
    if not claude_cli:
        raise WorkerAtelierError("Claude is off, so the character animation cannot be authored")
    messages: list[dict[str, str]] = [
        {
            "role": "user",
            "content": (
                "Create a character-animated HyperFrames 1920x1080 video for:\n"
                f"- Prompt: {job['prompt']}\n"
                f"- Language: {job['language']}\n"
                f"- Total Duration Seconds: {total_duration:g}\n"
                f'- Audio Element: <audio id="nar-0" data-start="0" '
                f'data-duration="{audio_dur:g}" data-track-index="2" '
                f'src="{audio_rel_src}" data-volume="1"></audio>\n'
                "- Scenes (keep exact in/duration; stage each scene's characters and action):\n"
                f"{json.dumps(scenes, indent=2)}\n\n"
                # A part of a long video (D-108): what it must match in the other parts.
                + (f"{extra_context.strip()}\n\n" if extra_context.strip() else "")
                # The long video's drawing kit (D-108): placed, never redrawn.
                + (f"{kit_brief(kit_svg)}\n\n" if kit_svg else "")
                + "Return ONLY the complete HTML document.\n\n"
                + reference_brief(str(job["prompt"]), str(job.get("pipeline") or ""))
            ),
        }
    ]
    if repair is not None:
        previous_html, problems = repair
        messages += [
            {"role": "assistant", "content": previous_html},
            {"role": "user", "content": repair_request(problems)},
        ]

    llm_cost = 0.0
    chosen_html = ""
    for attempt in range(1, max_attempts + 1):
        raw, cost = call_claude_sync(
            claude_cli=claude_cli,
            timeout_seconds=timeout_seconds,
            model=model,
            system_text=_ATELIER_PROMPT + "\n\n" + atelier_style_system_text(),
            user_message="",
            messages=messages,
            max_tokens=4096,
        )
        llm_cost += cost
        candidate = raw.strip()
        m = _HTML_FENCE_RE.match(candidate)
        if m:
            candidate = m.group(1).strip()
        problems = character_page_problems(candidate, audio_rel_src, len(scenes))
        if not problems:
            chosen_html = candidate
            break
        log.warning(
            "youtube %s | Claude's animation page was rejected (attempt %d of %d): %s",
            job["id"],
            attempt,
            max_attempts,
            "; ".join(problems[:5]),
        )
        if attempt == max_attempts:
            raise WorkerAtelierError(
                "Claude's animation page did not meet the character-animation requirements: "
                + "; ".join(problems[:5])
            )
        messages = [
            *messages,
            {"role": "assistant", "content": candidate},
            {"role": "user", "content": repair_request(problems)},
        ]

    if kit_svg:
        used = sum(1 for ident, _d, _b in kit_symbols(kit_svg) if f"#{ident}" in chosen_html)
        log.info(
            "youtube %s | drawing kit: the page places %d of %d kit drawings",
            job["id"],
            used,
            len(kit_symbols(kit_svg)),
        )
    # The kit goes into the saved page only, with the scene layers in their fixed order;
    # `index_html` stays Claude's own page, so a repair round sends Claude its page without
    # the kit's code.
    saved_html = chosen_html
    if kit_svg:
        saved_html, layer_notes = stage_page(chosen_html, kit_svg)
        if layer_notes:
            log.warning(
                "youtube %s | scene layers: %d note(s): %s",
                job["id"],
                len(layer_notes),
                "; ".join(layer_notes[:8]),
            )
    # Every scene after the first fades in over the one before (no sudden jumps; D-108).
    saved_html, fade_note = add_scene_fades(saved_html)
    if fade_note:
        log.info("youtube %s | scene fades left out: %s", job["id"], fade_note)
    workspace_dir = write_workspace(work_dir, audio_path, saved_html)
    return WorkerAtelierResult(
        workspace_dir=workspace_dir,
        used_llm=True,
        llm_cost_usd=llm_cost,
        total_duration_seconds=total_duration,
        cuts=cuts,
        assets=assets,
        index_html=chosen_html,
    )
