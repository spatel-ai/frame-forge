"""OpenMontage HyperFrames Atelier composition generator (Claude + animated SVG/GSAP fallback).

Produces a self-contained HyperFrames workspace (`index.html`, `hyperframes.json`, `assets/`)
compatible with `tools.video.video_compose.VideoCompose` (`composition_mode="atelier"`).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.config import CLAUDE_MODEL
from ..scripts.generator import LlmCallResult, ScriptLlmClient
from .character_images import (
    CharacterImage,
    atelier_character_brief,
    character_image_problems,
    character_manifest_assets,
    copy_character_images,
    load_character_images,
)
from .style_guide import (
    atelier_style_system_text,
    character_page_problems,
    reference_brief,
    repair_request,
)

log = logging.getLogger("avatar")

_HTML_FENCE_RE = re.compile(r"^\s*```(?:html)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

# Anthropic API standard published rates used purely for internal `actual_cost_usd` estimates.
_SONNET_INPUT_PER_MTOK = 3.0
_SONNET_CACHE_READ_PER_MTOK = 0.30
_SONNET_OUTPUT_PER_MTOK = 15.0
_OPUS_INPUT_PER_MTOK = 15.0
_OPUS_CACHE_READ_PER_MTOK = 1.50
_OPUS_OUTPUT_PER_MTOK = 75.0

_ATELIER_SYSTEM_PROMPT = (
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


class AtelierError(RuntimeError):
    """Claude could not author an acceptable animation page; the job fails (no template)."""

    def __init__(self, message: str, *, cost_usd: float = 0.0) -> None:
        super().__init__(message)
        self.cost_usd = cost_usd


@dataclass(frozen=True)
class AtelierResult:
    workspace_dir: Path
    used_llm: bool
    llm_cost_usd: float
    total_duration_seconds: float
    cuts: list[dict[str, Any]]
    assets: list[dict[str, Any]]
    index_html: str = ""


def estimate_claude_call_cost_usd(res: LlmCallResult) -> float:
    """USD cost: the Claude CLI's own `total_cost_usd` when given, else estimated from tokens."""
    if res.cost_usd is not None:
        return round(res.cost_usd, 6)
    is_opus = "opus" in res.model.lower()
    in_rate = _OPUS_INPUT_PER_MTOK if is_opus else _SONNET_INPUT_PER_MTOK
    cache_rate = _OPUS_CACHE_READ_PER_MTOK if is_opus else _SONNET_CACHE_READ_PER_MTOK
    out_rate = _OPUS_OUTPUT_PER_MTOK if is_opus else _SONNET_OUTPUT_PER_MTOK
    uncached = max(0, res.input_tokens - res.cache_read_input_tokens)
    cost = (
        (uncached / 1_000_000) * in_rate
        + (res.cache_read_input_tokens / 1_000_000) * cache_rate
        + (res.output_tokens / 1_000_000) * out_rate
    )
    return round(cost, 6)


def _strip_html_fences(raw: str) -> str:
    text = raw.strip()
    m = _HTML_FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    return text


def write_atelier_workspace_files(
    *,
    work_dir: Path,
    audio_path: Path,
    index_html: str,
    character_images: Sequence[CharacterImage] = (),
) -> Path:
    """Materialize a valid HyperFrames workspace (`hyperframes.json`, `assets/`, `index.html`)."""
    workspace = work_dir / "hyperframes"
    assets_dir = workspace / "assets"
    (workspace / "compositions").mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)
    dest_audio = assets_dir / audio_path.name
    if not dest_audio.exists() or dest_audio.stat().st_size != audio_path.stat().st_size:
        shutil.copy2(audio_path, dest_audio)
    copy_character_images(character_images, assets_dir)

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


async def generate_atelier_workspace(
    *,
    job: dict[str, Any],
    plan: dict[str, Any],
    scenes: list[dict[str, Any]],
    audio_path: Path,
    audio_duration: float,
    work_dir: Path,
    llm_client: ScriptLlmClient | None = None,
    model: str = CLAUDE_MODEL,
    repair: tuple[str, list[str]] | None = None,
    max_attempts: int = 2,
    character_images_dir: Path | None = None,
) -> AtelierResult:
    """Have Claude author the character-animated HyperFrames page (D-092).

    There is no template fallback: a page that misses the character requirements goes back to
    Claude with the exact problems (up to `max_attempts` calls), then the job fails with
    AtelierError. `repair` = (previous page, quality-check problems) asks Claude to fix a page
    that rendered but failed `hyperframes check`.
    """
    total_duration = round(sum(float(s.get("duration_seconds") or 5.0) for s in scenes), 3)
    audio_rel_src = f"assets/{audio_path.name}"
    audio_dur = round(
        min(audio_duration, total_duration) if audio_duration > 0 else total_duration, 3
    )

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

    character_images = load_character_images(character_images_dir)
    assets = [
        {"id": "narration_audio", "type": "audio", "path": str(audio_path)},
        *character_manifest_assets(character_images),
    ]

    if llm_client is None:
        raise AtelierError(
            "Claude is not available, so the character animation cannot be authored "
            "(set AVATAR_CLAUDE_MODE=cli and check the Claude CLI login)."
        )
    system_blocks: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": _ATELIER_SYSTEM_PROMPT + "\n\n" + atelier_style_system_text(),
            "cache_control": {"type": "ephemeral"},
        }
    ]
    scene_summary = json.dumps(scenes, indent=2)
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
                f"- Scenes (keep exact in/duration; stage each scene's characters and action):\n"
                f"{scene_summary}\n\n"
                "Return ONLY the complete HTML document.\n\n"
                + reference_brief(str(job["prompt"]), str(job.get("pipeline") or ""))
                + atelier_character_brief(character_images, scenes)
            ),
        }
    ]
    if repair is not None:
        # A rendered page failed the HyperFrames quality check: Claude fixes its own page.
        previous_html, problems = repair
        messages += [
            {"role": "assistant", "content": previous_html},
            {"role": "user", "content": repair_request(problems)},
        ]

    llm_cost = 0.0
    chosen_html = ""
    for attempt in range(1, max_attempts + 1):
        res = await llm_client.complete(
            model=model, system_blocks=system_blocks, messages=messages, max_tokens=4096
        )
        llm_cost += estimate_claude_call_cost_usd(res)
        candidate = _strip_html_fences(res.raw_text)
        problems = character_page_problems(candidate, audio_rel_src, len(scenes))
        problems += character_image_problems(candidate, character_images, scenes)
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
            raise AtelierError(
                "Claude's animation page did not meet the character-animation requirements: "
                + "; ".join(problems[:5]),
                cost_usd=llm_cost,
            )
        messages = [
            *messages,
            {"role": "assistant", "content": candidate},
            {"role": "user", "content": repair_request(problems)},
        ]

    workspace_dir = write_atelier_workspace_files(
        work_dir=work_dir,
        audio_path=audio_path,
        index_html=chosen_html,
        character_images=character_images,
    )
    return AtelierResult(
        workspace_dir=workspace_dir,
        used_llm=True,
        llm_cost_usd=llm_cost,
        index_html=chosen_html,
        total_duration_seconds=total_duration,
        cuts=cuts,
        assets=assets,
    )
