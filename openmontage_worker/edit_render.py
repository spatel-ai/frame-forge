"""The edit run (D-106): make an edited copy of a finished video from its recipe.

The customer's edit list gives the new scenes; the voice is made again with Mithi when words
changed or scenes were removed or moved; each scene gets its new times; then only the marked
scenes are changed: by one Claude call on the kept page (Standard) or by the agent in its kept
project (Studio, Cinematic). The edit keeps its own recipe, so it can be edited again.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from .agent_render import AgentEdit, make_video_with_agent, project_id_for
from .atelier import (
    _ATELIER_PROMPT,
    _HTML_FENCE_RE,
    atelier_cuts,
    call_claude_sync,
    media_duration_seconds,
    prepare_voiceover_sync,
    write_workspace,
)
from .config import WorkerSettings
from .progress import ProgressFn, no_progress
from .recipe import (
    EXPIRED_MESSAGE,
    RECIPE_DIR,
    RecipeMissing,
    apply_edits,
    edit_parts,
    needs_new_voice,
    recipe_dir,
    retime,
)
from .runner import (
    RenderCheckFailed,
    RenderOutcome,
    _checked_agent_recipe,
    _invoke_openmontage_compose,
    lock_data_dir,
)
from .style_guide import (
    atelier_style_system_text,
    character_page_problems,
    repair_request,
    strip_cartoon_kit,
    uses_cartoon_kit,
)

log = logging.getLogger("openmontage_worker")

_EDIT_RULES = (
    "Edit this existing HyperFrames page into the new version of the video. Keep the same "
    'technical contract. Change only the scenes marked "changed": true, as their instruction '
    "and narration say. Keep every other scene's drawing and animation exactly as it is, only "
    "moved to its new start time and length. Scenes not in the list are removed; follow the new "
    'order. Each scene in the list becomes <section id="scene-N"> in that order, with its '
    "data-start and data-duration set to the new times, and its timeline entries moved to match."
)


def _voice(
    job: dict[str, Any],
    scenes: list[dict[str, Any]],
    edited: list[dict[str, Any]],
    kept_voice: Path | None,
    work_dir: Path,
    settings: WorkerSettings,
    progress: ProgressFn,
) -> Path | None:
    """The edited video's voice: the kept one when no words moved, else made again with Mithi
    (never fal: an edit makes no paid call). None for a video told without a voice."""
    narration = " ".join(str(s["narration"]).strip() for s in edited).strip()
    if not narration:
        return None
    if not needs_new_voice(scenes, edited) and kept_voice is not None and kept_voice.is_file():
        work_dir.mkdir(parents=True, exist_ok=True)
        voice = work_dir / kept_voice.name
        shutil.copyfile(kept_voice, voice)
        return voice
    progress("Recording the voice")
    voice, _cost = prepare_voiceover_sync(
        narration=narration,
        language=str(job.get("language") or "English"),
        work_dir=work_dir,
        duration_seconds=sum(float(s.get("duration_seconds") or 0.0) for s in edited) or 30.0,
        fal_key="",
        voice_preference=settings.voice,
        voice_engine="mithi",
        mithi_model_dir=settings.mithi_model_dir,
        mithi_threads=settings.mithi_threads,
    )
    return voice


def _scene_brief(timed: list[dict[str, Any]]) -> str:
    keep = ("source_index", "start_seconds", "end_seconds", "description", "on_screen_text")
    rows = [
        {
            "scene": n,
            **{k: s[k] for k in keep if k in s},
            "narration": s["narration"],
            "changed": bool(s["changed"]),
            **({"instruction": s["instruction"]} if s.get("instruction") else {}),
        }
        for n, s in enumerate(timed, start=1)
    ]
    return json.dumps(rows, indent=2, ensure_ascii=False)


def edit_page_sync(
    *,
    old_html: str,
    scenes: list[dict[str, Any]],
    audio_rel_src: str,
    audio_seconds: float,
    claude_cli: str,
    model: str,
    timeout_seconds: float,
    problems: list[str] | None = None,
    previous_answer: str = "",
    video_instruction: str | None = None,
) -> str:
    """One Claude call that edits the kept page; the answer passes the same page checks as a new
    page, with one repair round."""
    if not claude_cli:
        raise RuntimeError("Claude is off, so this video cannot be edited")
    total = round(sum(float(s["duration_seconds"]) for s in scenes), 3)
    messages: list[dict[str, str]] = [
        {
            "role": "user",
            "content": (
                f"{_EDIT_RULES}\n\n"
                f"- Total Duration Seconds: {total:g}\n"
                f'- Audio Element: <audio id="nar-0" data-start="0" '
                f'data-duration="{min(audio_seconds, total) if audio_seconds else total:g}" '
                f'data-track-index="2" src="{audio_rel_src}" data-volume="1"></audio>\n'
                + (
                    f"- Change for the whole video: {video_instruction}\n"
                    "  Apply it to every scene, together with each scene's own instruction. "
                    "Keep each scene's narration, times and order.\n"
                    if video_instruction
                    else ""
                )
                + f"- New scene list:\n<scenes>\n{_scene_brief(scenes)}\n</scenes>\n\n"
                f"The page to edit:\n<page>\n{old_html}\n</page>\n\n"
                "Return ONLY the complete edited HTML document."
            ),
        }
    ]
    if problems:
        messages += [
            {"role": "assistant", "content": previous_answer},
            {"role": "user", "content": repair_request(problems)},
        ]
    for attempt in (1, 2):
        raw, _cost = call_claude_sync(
            claude_cli=claude_cli,
            timeout_seconds=timeout_seconds,
            model=model,
            system_text=_ATELIER_PROMPT + "\n\n" + atelier_style_system_text(),
            user_message="",
            messages=messages,
            max_tokens=4096,
        )
        page = raw.strip()
        fenced = _HTML_FENCE_RE.match(page)
        if fenced:
            page = fenced.group(1).strip()
        found = character_page_problems(
            page, audio_rel_src, len(scenes), kit=uses_cartoon_kit(old_html)
        )
        if not found:
            return page
        if attempt == 2:
            raise RuntimeError("the edited page failed the checks: " + "; ".join(found[:5]))
        messages = [
            *messages,
            {"role": "assistant", "content": page},
            {"role": "user", "content": repair_request(found)},
        ]
    raise AssertionError("unreachable")


def _edit_standard(
    job: dict[str, Any],
    original: dict[str, Any],
    source: Path,
    work_dir: Path,
    settings: WorkerSettings,
    output_path: Path,
    progress: ProgressFn,
) -> RenderOutcome:
    plan = original.get("plan_json") or {}
    page_file = source / "index.html"
    if not page_file.is_file():
        raise RecipeMissing(EXPIRED_MESSAGE)
    scenes = list(plan.get("scenes") or [])
    scene_edits, video_instruction = edit_parts(job.get("edit_request"))
    edited = apply_edits(scenes, scene_edits, video_instruction=video_instruction)
    kept_voice = source / str(plan.get("voice_file") or "")
    voice = _voice(job, scenes, edited, kept_voice, work_dir, settings, progress)
    if voice is None:
        raise RuntimeError("a Standard video always has a voice")
    audio_seconds = media_duration_seconds(voice)
    timed = retime(edited, audio_seconds)
    audio_rel_src = f"assets/{voice.name}"
    old_html = strip_cartoon_kit(page_file.read_text(encoding="utf-8"))
    problems: list[str] = []
    page = ""
    for render_try in (1, 2):
        progress("Editing the scenes" if render_try == 1 else "Improving the animation")
        page = edit_page_sync(
            old_html=old_html,
            scenes=timed,
            audio_rel_src=audio_rel_src,
            audio_seconds=audio_seconds,
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_atelier_timeout_seconds,
            problems=problems or None,
            previous_answer=page,
            video_instruction=video_instruction,
        )
        write_workspace(work_dir, voice, page)
        progress("Rendering the video")
        try:
            _invoke_openmontage_compose(
                repo_dir=settings.openmontage_repo_dir,
                work_dir=work_dir,
                edit_decisions={
                    "version": "1.0",
                    "project_id": job["id"],
                    "render_runtime": "hyperframes",
                    "composition_mode": "atelier",
                    "renderer_family": "Explainer",
                    "cuts": atelier_cuts(timed),
                    "metadata": {"proposal_render_runtime": "hyperframes", "edit": True},
                },
                asset_manifest={
                    "version": "1.0",
                    "assets": [{"id": "narration_audio", "type": "audio", "path": str(voice)}],
                },
                output_path=output_path,
                audio_path=voice,
                budget_cap_usd=0.0,
                cache_max_gb=settings.cache_max_gb,
            )
            break
        except RenderCheckFailed as exc:
            if render_try == 2:
                raise
            problems = exc.problems
    shutil.rmtree(work_dir / RECIPE_DIR, ignore_errors=True)
    (work_dir / "hyperframes").rename(work_dir / RECIPE_DIR)
    clean = [
        {k: v for k, v in s.items() if k not in ("changed", "instruction", "source_index")}
        for s in timed
    ]
    return RenderOutcome(
        output_path=output_path,
        actual_cost_usd=0.0,
        render_runtime="hyperframes",
        plan_json={
            "title": plan.get("title", ""),
            "narration": " ".join(str(s["narration"]) for s in timed).strip(),
            "scenes": clean,
            "editable": True,
            "edited": True,
            "voice_file": f"assets/{voice.name}",
        },
        recipe_saved=True,
    )


def render_edit(
    job: dict[str, Any],
    original: dict[str, Any] | None,
    work_dir: Path,
    settings: WorkerSettings,
    progress: ProgressFn = no_progress,
) -> RenderOutcome:
    """Make the edited video `job` from `original`'s recipe (D-106)."""
    if original is None:
        raise RecipeMissing(EXPIRED_MESSAGE)
    source = recipe_dir(settings.youtube_dir, str(original["id"]))
    if not source.is_dir():
        raise RecipeMissing(EXPIRED_MESSAGE)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / "final.mp4"
    mode = str(original.get("mode") or "standard")
    log.info("youtube %s | edit of %s (%s mode)", job.get("id"), original["id"], mode)
    if mode == "standard":
        return _edit_standard(job, original, source, work_dir, settings, output_path, progress)
    if mode in ("studio", "cinematic"):
        return _edit_with_agent(
            job, original, source, work_dir, settings, output_path, mode, progress
        )
    raise RuntimeError(f"editing a {mode} video is not available")


def previous_project_id(original: dict[str, Any]) -> str:
    """The OpenMontage project id in the original's kept files. Videos made before D-108 did not
    save it; they always used the plain id, also when they were retried."""
    saved = (original.get("plan_json") or {}).get("project_id")
    return str(saved) if saved else project_id_for(str(original["id"]))


def _edit_with_agent(
    job: dict[str, Any],
    original: dict[str, Any],
    source: Path,
    work_dir: Path,
    settings: WorkerSettings,
    output_path: Path,
    mode: str,
    progress: ProgressFn,
) -> RenderOutcome:
    """Studio and Cinematic: the agent starts from its kept project and changes only the marked
    scenes (in Cinematic a scene is a shot)."""
    cinematic_gl = ""
    if mode == "cinematic":
        if not settings.render_gl:
            raise RuntimeError("Cinematic needs a GPU, and YT_RENDER_GL is not set on this worker")
        cinematic_gl = settings.render_gl
    project = source / "project"
    if not project.is_dir():
        raise RecipeMissing(EXPIRED_MESSAGE)
    if settings.agent_user:
        lock_data_dir(settings.data_dir)
    plan = original.get("plan_json") or {}
    scenes = list(plan.get("scenes") or [])
    scene_edits, video_instruction = edit_parts(job.get("edit_request"))
    edited = apply_edits(scenes, scene_edits, video_instruction=video_instruction)
    kept_voice = next(iter(sorted(source.glob("narration.*"))), None)
    voice = _voice(job, scenes, edited, kept_voice, work_dir, settings, progress)
    seconds = media_duration_seconds(voice) if voice is not None else 0.0
    if voice is not None and seconds <= 0:
        raise RuntimeError("the voiceover has no length")
    timed = retime(edited, seconds) if voice is not None else retime(edited, 0.0)
    if voice is None:
        seconds = timed[-1]["end_seconds"] if timed else 0.0
    narration = " ".join(str(s["narration"]).strip() for s in timed).strip()
    composer = source / "composer"
    tag = f"youtube {job.get('id')}"
    progress("Editing the scenes")
    agent = make_video_with_agent(
        job=job,
        repo_dir=settings.openmontage_repo_dir,
        claude_cli=settings.claude_cli,
        model=settings.claude_model,
        timeout_seconds=(
            settings.cinematic_timeout_seconds if cinematic_gl else settings.agent_timeout_seconds
        ),
        run_as_user=settings.agent_user,
        narration=narration,
        audio_path=voice,
        seconds=seconds,
        output_path=output_path,
        remotion_cache_max_gb=settings.remotion_cache_max_gb,
        cinematic_gl=cinematic_gl,
        progress=progress,
        recipe_dir=work_dir / RECIPE_DIR,
        edit=AgentEdit(
            previous_project=project,
            previous_composer=composer if composer.is_dir() else None,
            previous_project_id=previous_project_id(original),
            scenes=timed,
            video_instruction=video_instruction,
        ),
    )
    new_plan, recipe_saved = _checked_agent_recipe(
        {
            "title": plan.get("title", ""),
            "narration": narration,
            "language": plan.get("language", job.get("language")),
            "author_mode": "agent",
            "project_id": project_id_for(str(job["id"]), int(job.get("attempts") or 1)),
            "edited": True,
        },
        work_dir / RECIPE_DIR,
        narration,
        seconds,
        tag,
    )
    return RenderOutcome(
        output_path=output_path,
        actual_cost_usd=round(agent.cost_usd, 4),
        render_runtime="remotion",
        plan_json=new_plan,
        recipe_saved=recipe_saved,
    )
