"""Scene-by-scene edits of a finished YouTube video (D-106): its scene list and edit checks.

The worker stores each editable video's scenes in `plan_json["scenes"]`, every scene with
`start_seconds`, `end_seconds`, `description` and `narration`, and sets `plan_json["editable"]`.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..core.errors import ApiError
from .db import COMPLETED
from .schemas import EditYouTubeJobIn


def _when(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        return datetime.fromisoformat(value)
    return None


def is_editable(job: dict[str, Any], now: datetime | None = None) -> bool:
    """A completed, not archived video whose recipe is still kept and whose scene list passed
    the worker's checks. Not a Character Studio video: an edit makes the page again without the
    character's pictures."""
    expires = _when(job.get("recipe_expires_at"))
    plan = job.get("plan_json") or {}
    return (
        job.get("status") == COMPLETED
        and not job.get("archived_at")
        and expires is not None
        and expires > (now or datetime.now(timezone.utc))
        and isinstance(plan, dict)
        and plan.get("editable") is True
        and not plan.get("character")
    )


def scenes_from_plan(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The scenes the customer sees, numbered from 1, in the video's order."""
    out: list[dict[str, Any]] = []
    for index, scene in enumerate((plan or {}).get("scenes") or [], start=1):
        out.append(
            {
                "index": index,
                "start_seconds": round(float(scene.get("start_seconds") or 0.0), 3),
                "end_seconds": round(float(scene.get("end_seconds") or 0.0), 3),
                "description": str(scene.get("description") or f"Scene {index}"),
                "narration": str(scene.get("narration") or ""),
            }
        )
    return out


def _refuse(message: str) -> ApiError:
    return ApiError(422, message, "validation_error", {"scenes": message})


# The worker's voice speaks at most this many characters of narration (openmontage_worker
# atelier.prepare_voiceover_sync); keep the two equal. An edit past it is refused (D-106).
VOICE_MAX_CHARS = 800


def validate_edit(
    scenes: list[dict[str, Any]], edit: EditYouTubeJobIn, *, has_narration: bool
) -> dict[str, Any]:
    """The edit to store, `{"scenes": [{source_index, narration, instruction}],
    "video_instruction"}`, or a 422 naming the `scenes` field. A scene left out is removed;
    scenes keep their order, since their words follow each other and a moved scene would break
    the story."""
    count = len(scenes)
    seen: set[int] = set()
    stored: list[dict[str, Any]] = []
    changed = False
    for item in edit.scenes:
        if item.source_index > count:
            raise _refuse(f"Scene {item.source_index} does not exist; this video has {count}.")
        if item.source_index in seen:
            raise _refuse(f"Scene {item.source_index} is listed twice.")
        if stored and item.source_index < stored[-1]["source_index"]:
            raise _refuse(
                "Scenes can't be moved, because the story would no longer fit together. "
                "You can remove a scene."
            )
        seen.add(item.source_index)
        narration = item.narration
        if narration is not None:
            if not has_narration:
                raise _refuse("This video has no voice, so its narration cannot be changed.")
            if narration == scenes[item.source_index - 1]["narration"].strip():
                narration = None
        if narration is not None or item.instruction is not None:
            changed = True
        stored.append(
            {
                "source_index": item.source_index,
                "narration": narration,
                "instruction": item.instruction,
            }
        )
    if len(stored) != count or edit.video_instruction is not None:
        changed = True
    if not changed:
        raise _refuse(
            "Nothing was changed. Change a scene, remove one, or describe a change for the whole "
            "video first."
        )
    if has_narration:
        spoken = " ".join(
            (s["narration"] or scenes[s["source_index"] - 1]["narration"]).strip() for s in stored
        ).strip()
        if len(spoken) > VOICE_MAX_CHARS:
            raise _refuse(
                f"The narration is too long for the voice: at most {VOICE_MAX_CHARS} characters "
                "in all. Shorten some scenes' words."
            )
    return {"scenes": stored, "video_instruction": edit.video_instruction}
