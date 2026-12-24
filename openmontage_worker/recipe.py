"""A finished video's recipe (D-106): the sources an edit starts from, kept for a while.

Standard keeps its HyperFrames page and voice; Studio and Cinematic keep the agent's project
without renders, the voice and the agent's scene list. They live in `<youtube_dir>/<job>/recipe/`
until `youtube_jobs.recipe_expires_at`, and all of them together stay under a size limit.
"""

from __future__ import annotations

import logging
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

log = logging.getLogger("openmontage_worker")

RECIPE_DIR = "recipe"


def recipe_dir(youtube_dir: Path, job_id: str) -> Path:
    return youtube_dir / job_id / RECIPE_DIR


def _folder_bytes(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_file() and not child.is_symlink():
                total += child.stat().st_size
        except OSError:
            continue
    return total


def _drop(engine: Engine, youtube_dir: Path, job_id: str) -> None:
    shutil.rmtree(recipe_dir(youtube_dir, job_id), ignore_errors=True)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET recipe_expires_at = NULL WHERE id = :id"),
            {"id": job_id},
        )


def sweep_recipes(engine: Engine, youtube_dir: Path, *, max_bytes: int, now: datetime) -> int:
    """Delete recipes past their date, then the ones that expire first until all recipes fit in
    `max_bytes`. A recipe that a queued or running edit needs is never deleted; it goes on a
    later sweep. Returns how many were deleted. Never raises: a leftover recipe is only disk."""
    removed = 0
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT j.id, j.recipe_expires_at, EXISTS ("
                    "  SELECT 1 FROM youtube_jobs e WHERE e.edited_from_id = j.id"
                    "  AND e.status NOT IN ('completed', 'failed', 'cancelled')"
                    ") AS in_use FROM youtube_jobs j "
                    "WHERE j.recipe_expires_at IS NOT NULL "
                    "ORDER BY j.recipe_expires_at ASC, j.id ASC"
                )
            ).all()
        kept: list[tuple[str, int]] = []
        busy_bytes = 0
        for job_id, expires, in_use in rows:
            if in_use:
                folder = recipe_dir(youtube_dir, job_id)
                busy_bytes += _folder_bytes(folder) if folder.is_dir() else 0
            elif expires <= now:
                _drop(engine, youtube_dir, job_id)
                removed += 1
            else:
                folder = recipe_dir(youtube_dir, job_id)
                kept.append((job_id, _folder_bytes(folder) if folder.is_dir() else 0))
        total = busy_bytes + sum(size for _, size in kept)
        for job_id, size in kept:
            if total <= max_bytes:
                break
            _drop(engine, youtube_dir, job_id)
            total -= size
            removed += 1
    except Exception:
        log.exception("Could not sweep old video recipes")
    if removed:
        log.info("recipes | removed %d old video recipe(s)", removed)
    return removed


def timed_scenes(scenes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The scenes with `start_seconds`, `end_seconds` (laid end to end by `duration_seconds`)
    and a one-line `description` for the customer's scene list; other keys are kept."""
    out: list[dict[str, Any]] = []
    cursor = 0.0
    for index, scene in enumerate(scenes, start=1):
        length = float(scene.get("duration_seconds") or 5.0)
        description = (
            str(scene.get("on_screen_text") or "").strip()
            or str(scene.get("visual_query") or "").strip()
            or f"Scene {index}"
        )
        out.append(
            {
                **scene,
                "start_seconds": round(cursor, 3),
                "end_seconds": round(cursor + length, 3),
                "description": description,
            }
        )
        cursor += length
    return out


SCENES_FILE = "frameforge_scenes.json"
_SCENE_KEYS = ("start_seconds", "end_seconds", "description", "narration")


def _squash(value: str) -> str:
    return "".join(value.split())


def scene_list_problems(scenes: Any, *, narration: str, video_seconds: float) -> list[str]:
    """What is wrong with the agent's scene list; empty when it can drive an edit (D-106). The
    scenes must cover the video in order (0.5 s slack between scenes, 1 s at the end), each with
    a description, and their narrations joined must be exactly the words that were voiced."""
    if not isinstance(scenes, list) or not scenes:
        return ["the scene list is not a non-empty list"]
    problems: list[str] = []
    previous_end = 0.0
    for index, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict) or any(k not in scene for k in _SCENE_KEYS):
            return [f"scene {index} in the list is missing one of {', '.join(_SCENE_KEYS)}"]
        try:
            start, end = float(scene["start_seconds"]), float(scene["end_seconds"])
        except (TypeError, ValueError):
            return [f"scene {index} in the list has times that are not numbers"]
        if abs(start - previous_end) > 0.5:
            problems.append(f"gap or overlap before scene {index} ({previous_end}s to {start}s)")
        if end <= start:
            problems.append(f"scene {index} ends before it starts")
        if not str(scene["description"]).strip():
            problems.append(f"scene {index} has no description")
        previous_end = end
    if abs(previous_end - video_seconds) > 1.0:
        problems.append(f"the last scene ends at {previous_end}s, the video at {video_seconds}s")
    spoken = "".join(str(s["narration"]) for s in scenes)
    if _squash(spoken) != _squash(narration):
        problems.append("the scenes' narration does not match the narration that was voiced")
    return problems


class RecipeMissing(RuntimeError):
    """The original video's recipe is gone (expired or swept), so it cannot be edited. The text
    is written for the customer."""


EXPIRED_MESSAGE = "The original video's source has expired, so it can no longer be edited."


def edit_parts(edit_request: Any) -> tuple[list[dict[str, Any]], str | None]:
    """The stored edit's scene list and its change for the whole video (D-106). Edits queued
    before 2026-12-24 store only the scene list."""
    if isinstance(edit_request, dict):
        wanted = str(edit_request.get("video_instruction") or "").strip()
        return list(edit_request.get("scenes") or []), wanted or None
    return list(edit_request or []), None


def apply_edits(
    scenes: list[dict[str, Any]],
    edit_request: list[dict[str, Any]],
    *,
    video_instruction: str | None = None,
) -> list[dict[str, Any]]:
    """The edited video's scenes, in the requested order: each is the original scene with its
    `source_index`, its new or old `narration`, an `instruction` (or None), `changed` and
    `words_changed` (its narration is different from before). A change for the whole video
    marks every scene changed."""
    out: list[dict[str, Any]] = []
    for item in edit_request:
        source = dict(scenes[int(item["source_index"]) - 1])
        new_words = item.get("narration")
        instruction = item.get("instruction")
        out.append(
            {
                **source,
                "source_index": int(item["source_index"]),
                "narration": new_words if new_words is not None else source.get("narration", ""),
                "instruction": instruction,
                "changed": new_words is not None
                or instruction is not None
                or video_instruction is not None,
                "words_changed": new_words is not None
                and _squash(new_words) != _squash(str(source.get("narration") or "")),
            }
        )
    return out


def needs_new_voice(scenes: list[dict[str, Any]], edited: list[dict[str, Any]]) -> bool:
    """The voice is one recording of the whole narration: it is made again when any words change
    or scenes are removed or moved."""
    if [s["source_index"] for s in edited] != list(range(1, len(scenes) + 1)):
        return True
    return any(
        str(e["narration"]) != str(scenes[e["source_index"] - 1].get("narration") or "")
        for e in edited
    )


def _length(scene: dict[str, Any]) -> float:
    if scene.get("duration_seconds") is not None:
        return float(scene["duration_seconds"])
    return float(scene.get("end_seconds") or 0.0) - float(scene.get("start_seconds") or 0.0)


MIN_SCENE_SECONDS = 1.0


def retime(edited: list[dict[str, Any]], audio_seconds: float) -> list[dict[str, Any]]:
    """New start and end times (user, 2026-12-23; D-106). A scene whose words did not change keeps
    its own length and only moves, picture and voice together. Scenes with new words share what
    is left of the new voice, in proportion to their letters, each at least MIN_SCENE_SECONDS.
    When no words changed (an animation change, a scene removed or moved), every scene keeps its
    length, so an animation-only edit keeps every time exactly."""
    new_words = [bool(s.get("words_changed")) for s in edited]
    letters = [len(_squash(str(s.get("narration") or ""))) or 1 for s in edited]
    kept = sum(_length(s) for s, changed in zip(edited, new_words, strict=True) if not changed)
    changed_letters = sum(n for n, changed in zip(letters, new_words, strict=True) if changed)
    share = max(0.0, audio_seconds - kept)
    out: list[dict[str, Any]] = []
    cursor = 0.0
    for scene, count, changed in zip(edited, letters, new_words, strict=True):
        if changed:
            length = max(MIN_SCENE_SECONDS, share * count / changed_letters)
        else:
            length = _length(scene)
        start, cursor = cursor, cursor + length
        out.append(
            {
                **scene,
                "start_seconds": round(start, 3),
                "end_seconds": round(cursor, 3),
                "duration_seconds": round(length, 3),
            }
        )
    return out
