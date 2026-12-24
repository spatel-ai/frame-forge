"""Single-pass cached JSON scene planner for OpenMontage YouTube jobs.

Avoids OpenMontage's multi-turn IDE agent loops by generating structured scenes
and narration in one cached LLM call (or deterministic offline scenes in mock mode).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..core.config import CLAUDE_MODEL
from ..scripts.generator import ScriptLlmClient
from .atelier import estimate_claude_call_cost_usd
from .character_images import load_character_images, planner_character_brief
from .style_guide import planner_style_system_text, reference_brief

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)

_PLANNER_SYSTEM_PROMPT = (
    "You are a concise YouTube video planner. Return strict JSON only with keys: "
    '"title" (string), "narration" (string), and "scenes" (list of objects with '
    '"duration_seconds", "on_screen_text", "narration", "visual_query", '
    '"asset_type", and "transition"). Sum of scene durations must approximate '
    "the requested target duration. Keep scenes structured for deterministic rendering."
)


def _offline_plan(
    *, prompt: str, language: str, pipeline: str, tier: str, target_duration_seconds: int
) -> dict[str, Any]:
    scene_count = max(2, min(6, round(target_duration_seconds / 10)))
    per_scene = round(target_duration_seconds / scene_count, 2)
    clean_topic = " ".join(prompt.strip().split())
    short_title = clean_topic[:64]
    scenes = []
    for i in range(1, scene_count + 1):
        phase = "Hook" if i == 1 else ("Takeaway" if i == scene_count else f"Point {i - 1}")
        scenes.append(
            {
                "scene_number": i,
                "duration_seconds": per_scene,
                "on_screen_text": f"{phase}: {short_title[:36]}",
                "narration": f"{phase} on {clean_topic}.",
                "visual_query": clean_topic[:60],
                "asset_type": "video" if tier == "premium" else "image",
                "transition": "fade" if i > 1 else "cut",
            }
        )
    return {
        "title": short_title,
        "language": language,
        "pipeline": pipeline,
        "tier": tier,
        "narration": " ".join(str(s["narration"]) for s in scenes),
        "scenes": scenes,
    }


def _extract_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    m = _JSON_FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Planner output must be a JSON object.")
    if not data.get("scenes") and isinstance(data.get("shot_list"), list):
        data["scenes"] = [
            {
                "scene_number": idx,
                "duration_seconds": shot.get("duration_seconds", 5.0),
                "on_screen_text": shot.get("on_screen_text", ""),
                "narration": shot.get("dialogue_line", ""),
                "visual_query": shot.get("on_screen_text", "") or "explainer visual",
                "asset_type": "image",
                "transition": shot.get("transition", "cut"),
            }
            for idx, shot in enumerate(data["shot_list"], start=1)
        ]
    if not isinstance(data.get("scenes"), list) or not data["scenes"]:
        raise ValueError("Planner output must include a non-empty scenes list.")
    return data


async def build_youtube_plan(
    *,
    prompt: str,
    language: str,
    pipeline: str,
    tier: str,
    target_duration_seconds: int,
    llm_client: ScriptLlmClient | None = None,
    model: str = CLAUDE_MODEL,
    character_images_dir: Path | None = None,
) -> dict[str, Any]:
    """Produce a single-pass scene plan for `openmontage_worker`."""
    if llm_client is None:
        return _offline_plan(
            prompt=prompt,
            language=language,
            pipeline=pipeline,
            tier=tier,
            target_duration_seconds=target_duration_seconds,
        )

    system_blocks = [
        {
            "type": "text",
            "text": _PLANNER_SYSTEM_PROMPT + "\n\n" + planner_style_system_text(),
            "cache_control": {"type": "ephemeral"},
        }
    ]
    user_message = (
        f"Topic: {prompt}\n"
        f"Language: {language}\n"
        "Visual approach: Choose the creative style that best matches the topic "
        "(character animation, explainer, storytelling, or documentary).\n"
        f"Target duration seconds: {target_duration_seconds}\n"
        f"{reference_brief(prompt, pipeline)}\n"
        f"{planner_character_brief(load_character_images(character_images_dir))}"
        "Return strict JSON only."
    )
    res = await llm_client.complete(
        model=model,
        system_blocks=system_blocks,
        messages=[{"role": "user", "content": user_message}],
        max_tokens=1500,
    )
    parsed = _extract_json(res.raw_text)
    parsed.setdefault("language", language)
    parsed.setdefault("pipeline", pipeline)
    parsed.setdefault("tier", tier)
    parsed["_llm_cost_usd"] = estimate_claude_call_cost_usd(res)
    if not parsed.get("narration"):
        parsed["narration"] = " ".join(
            str(s.get("narration", "")).strip() for s in parsed["scenes"] if s.get("narration")
        )
    return parsed
