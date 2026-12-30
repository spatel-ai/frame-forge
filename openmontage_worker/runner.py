"""Headless OpenMontage composition runner.

Bridges a Frameforge `youtube_jobs` record (`plan_json` + prepared audio) into
OpenMontage's `tools/video/video_compose.py` (`hyperframes`, `ffmpeg`, or `remotion`)
inside an isolated subprocess using OpenMontage's own Python environment, keeping
the AGPL-3.0 runtime decoupled from Frameforge's API container.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agent_render import make_video_with_agent, project_id_for, write_narration_sync
from .atelier import (
    build_atelier_workspace_sync,
    media_duration_seconds,
    plan_scenes_sync,
    prepare_voiceover_sync,
    scale_scenes_to_audio,
)
from .config import WorkerSettings
from .live_process import run_live
from .progress import ProgressFn, no_progress
from .recipe import RECIPE_DIR, SCENES_FILE, scene_list_problems, timed_scenes
from .style_guide import check_report_problems

log = logging.getLogger("openmontage_worker")


class RenderCheckFailed(RuntimeError):
    """`hyperframes check` rejected the authored page; `problems` are its error findings."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("HyperFrames quality check failed: " + "; ".join(problems[:5]))
        self.problems = problems


# Minimal valid ftyp+moov stub used in unit tests when ffmpeg is unavailable.
_FALLBACK_MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00\x00\x08free"


@dataclass(frozen=True)
class RenderOutcome:
    output_path: Path
    actual_cost_usd: float
    render_runtime: str
    paid_step_attempted: bool = False
    plan_json: dict[str, Any] | None = None
    # A recipe was left in work_dir/recipe for later edits (D-106).
    recipe_saved: bool = False


def build_edit_decisions(
    *,
    job_id: str,
    plan: dict[str, Any],
    runtime: str,
    work_dir: Path,
    audio_path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build OpenMontage-compatible `edit_decisions` and `asset_manifest` from `plan_json`."""
    scenes = plan.get("scenes") or []
    if not scenes:
        raise ValueError(f"Job {job_id} has no scenes in plan_json.")

    assets: list[dict[str, Any]] = []
    cuts: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, scene in enumerate(scenes, start=1):
        duration = float(scene.get("duration_seconds") or 5.0)
        asset_id = f"scene_{idx}_visual"
        asset_path = scene.get("asset_path") or str(work_dir / f"scene_{idx}.png")
        asset_type = scene.get("asset_type", "image")
        in_s = round(cursor, 3)
        out_s = round(cursor + duration, 3)
        assets.append(
            {
                "id": asset_id,
                "type": asset_type,
                "path": asset_path,
                "scene_id": f"scene_{idx}",
            }
        )
        cuts.append(
            {
                "id": f"cut_{idx}",
                "scene_id": f"scene_{idx}",
                "type": asset_type,
                "source": asset_id,
                "in_seconds": in_s,
                "out_seconds": out_s,
                "start": in_s,
                "duration": round(duration, 3),
                "text": scene.get("on_screen_text", ""),
                "narration": scene.get("narration", ""),
                "transition": scene.get("transition", "cut"),
            }
        )
        cursor = out_s

    audio_block: dict[str, Any] = {}
    if audio_path is not None:
        assets.append({"id": "narration_audio", "type": "audio", "path": str(audio_path)})
        audio_block = {
            "narration": {
                "segments": [
                    {
                        "asset_id": "narration_audio",
                        "start_seconds": 0.0,
                        "end_seconds": round(cursor, 3),
                    }
                ]
            }
        }

    edit_decisions: dict[str, Any] = {
        "version": "1.0",
        "project_id": job_id,
        "render_runtime": runtime,
        "renderer_family": "CinematicRenderer"
        if plan.get("pipeline") == "cinematic"
        else "Explainer",
        "cuts": cuts,
        "audio": audio_block,
        "metadata": {
            "proposal_render_runtime": runtime,
            "language": plan.get("language", "English"),
            "pipeline": plan.get("pipeline", "animated-explainer"),
            "tier": plan.get("tier", "standard"),
            "audio_path": str(audio_path) if audio_path else None,
        },
    }
    asset_manifest: dict[str, Any] = {"version": "1.0", "assets": assets}
    return edit_decisions, asset_manifest


def _render_mock_video(output_path: Path, duration_seconds: float) -> None:
    """Create a valid playable MP4 in mock mode without calling any external provider."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        output_path.write_bytes(_FALLBACK_MP4_BYTES)
        return
    clipped = max(1.0, min(duration_seconds, 8.0))
    vf = (
        f"color=c=0x0f172a:s=1280x720:d={clipped}:r=15,"
        "drawbox=x=0:y=0:w=iw:h=8:color=0x6366f1@1.0:t=fill,"
        "drawbox=x=72:y=120:w=1136:h=440:color=0x1e293b@1.0:t=fill,"
        "drawbox=x=72:y=660:w=1136:h=12:color=0xf97316@1.0:t=fill"
    )
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        vf,
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=channel_layout=stereo:sample_rate=48000:d={clipped}",
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "stillimage",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(output_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if res.returncode != 0 or not output_path.is_file():
        output_path.write_bytes(_FALLBACK_MP4_BYTES)


# OpenMontage checks that HyperFrames starts before it renders, with limits of 5 to 20 seconds. A
# machine short of memory can miss them once and pass a moment later (seen 2026-12-29). Nothing is
# rendered by then, so only the check is tried again and Claude's page is kept.
_RUNTIME_NOT_READY = "HyperFrames runtime is not available"
_RUNTIME_TRIES = 4
_RUNTIME_WAIT_SECONDS = 20.0

# A worker may write several pages at once (`--parallel`), but a render needs a browser and most of
# a small machine's memory, so one process renders one video at a time.
_RENDER_TURN = threading.Lock()


def _openmontage_python(repo_dir: Path) -> str:
    for venv_py in (
        repo_dir / ".venv" / "bin" / "python",
        repo_dir / ".venv" / "Scripts" / "python.exe",  # a developer's Windows machine
    ):
        if venv_py.is_file():
            return str(venv_py)
    return shutil.which("python3") or "python3"


def _with_node22_path(env: dict[str, str]) -> dict[str, str]:
    updated = dict(env)
    node_bin = shutil.which("node", path=updated.get("PATH"))
    if node_bin:
        probe = subprocess.run(
            [node_bin, "-p", "process.versions.node.split('.')[0]"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip().isdigit():
            if int(probe.stdout.strip()) >= 22:
                return updated

    nvm_root = Path.home() / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        for bin_dir in sorted(
            (p / "bin" for p in nvm_root.glob("v2*") if (p / "bin" / "node").is_file()),
            reverse=True,
        ):
            major_str = bin_dir.parent.name.lstrip("v").split(".")[0]
            if major_str.isdigit() and int(major_str) >= 22:
                updated["PATH"] = f"{bin_dir}:{updated.get('PATH', '')}"
                return updated
    return updated


def _invoke_openmontage_compose(
    *,
    repo_dir: Path,
    work_dir: Path,
    edit_decisions: dict[str, Any],
    asset_manifest: dict[str, Any],
    output_path: Path,
    audio_path: Path | None,
    budget_cap_usd: float,
    cache_max_gb: int,
    extra_env: dict[str, str] | None = None,
) -> float:
    """Run OpenMontage `VideoCompose` + `CostTracker` inside OpenMontage's isolated process."""
    if not repo_dir.is_dir():
        raise RuntimeError(f"OpenMontage repository not found at {repo_dir}")

    manifest_file = work_dir / "compose_inputs.json"
    manifest_file.write_text(
        json.dumps(
            {
                "edit_decisions": edit_decisions,
                "asset_manifest": asset_manifest,
                "output_path": str(output_path),
                "audio_path": str(audio_path) if audio_path else None,
                "budget_cap_usd": budget_cap_usd,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    inline_script = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from tools.cost_tracker import CostTracker\n"
        "from lib.config_model import BudgetMode\n"
        "from tools.video.video_compose import VideoCompose\n"
        "payload = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))\n"
        "cap = float(payload['budget_cap_usd'])\n"
        "tracker = CostTracker(budget_total_usd=cap, mode=BudgetMode.CAP)\n"
        "compose_inputs = {\n"
        "    'operation': 'render',\n"
        f"    'workspace_path': {json.dumps(str(work_dir / 'hyperframes'))},\n"
        "    'edit_decisions': payload['edit_decisions'],\n"
        "    'asset_manifest': payload['asset_manifest'],\n"
        "    'output_path': payload['output_path'],\n"
        "}\n"
        "if payload.get('audio_path'):\n"
        "    compose_inputs['audio_path'] = payload['audio_path']\n"
        "res = VideoCompose().execute(compose_inputs)\n"
        "if not res.success:\n"
        "    c = (((res.data or {}).get('steps') or {}).get('check') or {}).get('report')\n"
        "    if c is not None:\n"
        "        Path(sys.argv[1]).with_name('check_report.json').write_text(json.dumps(c))\n"
        "    raise SystemExit(res.error or 'video_compose failed')\n"
        "print(json.dumps({'actual_cost_usd': tracker.budget_spent_usd}))\n"
    )
    env = _with_node22_path(
        {
            **os.environ,
            "PYTHONPATH": str(repo_dir),
            "OPENMONTAGE_CACHE_MAX_GB": str(cache_max_gb),
            **(extra_env or {}),
        }
    )
    for attempt in range(1, _RUNTIME_TRIES + 1):
        # Streamed live to the terminal (D-091); stdout is still parsed for the cost line below.
        with _RENDER_TURN:
            proc = run_live(
                [_openmontage_python(repo_dir), "-c", inline_script, str(manifest_file)],
                label=f"youtube {work_dir.parent.name} {work_dir.name} | openmontage",
                logger=log,
                cwd=repo_dir,
                env=env,
                timeout_seconds=900,
                heartbeat_seconds=15,
            )
        not_ready = proc.returncode != 0 and _RUNTIME_NOT_READY in f"{proc.stderr}{proc.stdout}"
        if not not_ready or attempt == _RUNTIME_TRIES:
            break
        log.warning(
            "HyperFrames did not answer in time (try %d of %d); trying the render again",
            attempt,
            _RUNTIME_TRIES,
        )
        time.sleep(_RUNTIME_WAIT_SECONDS)
    if proc.returncode != 0:
        report_file = manifest_file.with_name("check_report.json")
        if report_file.is_file():
            # Kept out of the terminal: the findings quote page text (D-092).
            try:
                problems = check_report_problems(json.loads(report_file.read_text("utf-8")))
            except ValueError:
                problems = []
            report_file.unlink(missing_ok=True)
            if problems:
                raise RenderCheckFailed(problems)
        raise RuntimeError(f"OpenMontage render failed: {(proc.stderr or proc.stdout)[-1000:]}")
    if not output_path.is_file():
        raise RuntimeError(f"OpenMontage completed without producing {output_path}")
    for line in reversed(proc.stdout.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            data = json.loads(line)
            return float(data.get("actual_cost_usd", 0.0))
    return 0.0


def author_and_render_page(
    *,
    job: dict[str, Any],
    plan: dict[str, Any],
    scenes: list[dict[str, Any]],
    audio_path: Path,
    audio_duration: float,
    work_dir: Path,
    output_path: Path,
    settings: WorkerSettings,
    tag: str,
    progress: ProgressFn = no_progress,
    page_check: Callable[[str], list[str]] | None = None,
    extra_env: dict[str, str] | None = None,
    costs: list[float] | None = None,
) -> tuple[float, float]:
    """Standard's animation step, for a whole short video or one segment of a long one (D-111):
    (Claude's cost, the render's cost). `costs` gets each Claude cost as it is spent,
    so that a failed render still counts."""
    # Claude authors the character animation; a page the quality check rejects goes back to
    # Claude once with the findings. No template fallback (D-092).
    llm_cost = 0.0
    repair: tuple[str, list[str]] | None = None
    for render_try in (1, 2):
        log.info(
            "%s | animation: Claude is %s the character animation",
            tag,
            "writing" if repair is None else "fixing",
        )
        progress("Animating the scenes" if repair is None else "Improving the animation")
        atelier = build_atelier_workspace_sync(
            job=job,
            plan=plan,
            scenes=scenes,
            audio_path=audio_path,
            audio_duration=audio_duration,
            work_dir=work_dir,
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_atelier_timeout_seconds,
            repair=repair,
            max_attempts=2 if repair is None else 1,
            page_check=page_check,
        )
        llm_cost += atelier.llm_cost_usd
        if costs is not None:
            costs.append(atelier.llm_cost_usd)
        ed = {
            "version": "1.0",
            "project_id": job["id"],
            "render_runtime": "hyperframes",
            "composition_mode": "atelier",
            "renderer_family": (
                "CinematicRenderer" if job.get("pipeline") == "cinematic" else "Explainer"
            ),
            "cuts": atelier.cuts,
            "metadata": {"proposal_render_runtime": "hyperframes"},
        }
        manifest = {"version": "1.0", "assets": atelier.assets}
        progress("Rendering the video")
        try:
            spent = _invoke_openmontage_compose(
                repo_dir=settings.openmontage_repo_dir,
                work_dir=work_dir,
                edit_decisions=ed,
                asset_manifest=manifest,
                output_path=output_path,
                audio_path=audio_path,
                budget_cap_usd=float(job.get("estimated_cost_usd") or 1.0),
                cache_max_gb=settings.cache_max_gb,
                **({"extra_env": extra_env} if extra_env else {}),
            )
            return llm_cost, spent
        except RenderCheckFailed as exc:
            if render_try == 2:
                raise
            log.warning(
                "%s | quality check rejected Claude's page (%d problems); sending it back: %s",
                tag,
                len(exc.problems),
                "; ".join(exc.problems[:3]),
            )
            repair = (atelier.index_html, exc.problems)
    raise AssertionError("unreachable")


def render_youtube_job(
    job: dict[str, Any],
    work_dir: Path,
    settings: WorkerSettings,
    progress: ProgressFn = no_progress,
) -> RenderOutcome:
    """Render a queued YouTube job using mock FFmpeg output or OpenMontage's full pipeline.
    `progress` gets the customer's step messages (D-101)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    output_path = work_dir / "final.mp4"
    existing_plan = job.get("plan_json")
    target_duration = float(job.get("target_duration_seconds") or 30.0)
    paid_step = job.get("tier") == "premium"
    tag = f"youtube {job.get('id')}"
    # How the customer chose to make it (D-098): studio = agent mode (D-093), standard = the
    # single-call page (D-092). Rows from before the mode column count as standard.
    mode = str(job.get("mode") or "standard")
    log.info(
        "%s | [1/5] starting: %s mode, %s, %s, %s, %ss (worker mode %s)",
        tag,
        mode,
        job.get("pipeline"),
        job.get("tier"),
        job.get("language"),
        int(target_duration),
        settings.worker_mode,
    )

    if settings.worker_mode == "mock":
        progress("Rendering the video")
        _render_mock_video(output_path, target_duration)
        return RenderOutcome(
            output_path=output_path,
            actual_cost_usd=0.0,
            render_runtime=settings.render_runtime,
            paid_step_attempted=paid_step,
            plan_json=existing_plan,
        )

    if job.get("edited_from_id"):
        from .edit_render import render_edit  # imports this module

        return render_edit(job, job.get("edit_source"), work_dir, settings, progress)

    if mode == "studio":
        return _render_with_agent(
            job, work_dir, settings, output_path, target_duration, tag, progress=progress
        )
    if mode == "cinematic":
        if not settings.render_gl:
            # The shader scene needs a GPU: never fall back to the CPU (about 400 s a frame) or
            # to another mode (D-099, D-100).
            raise RuntimeError("Cinematic needs a GPU, and YT_RENDER_GL is not set on this worker")
        return _render_with_agent(
            job, work_dir, settings, output_path, target_duration, tag,
            cinematic_gl=settings.render_gl, progress=progress,
        )  # fmt: skip
    if mode != "standard":
        raise RuntimeError(f"video mode {mode!r} is not available on this worker")

    if not (existing_plan and existing_plan.get("scenes")):
        progress("Writing the script")
    plan, plan_cost = (
        (existing_plan, 0.0)
        if existing_plan and existing_plan.get("scenes")
        else plan_scenes_sync(
            prompt=str(job.get("prompt") or ""),
            language=str(job.get("language") or "English"),
            pipeline=str(job.get("pipeline") or "animated-explainer"),
            tier=str(job.get("tier") or "standard"),
            target_duration_seconds=int(target_duration),
            claude_cli=settings.claude_cli,
            model=settings.claude_planner_model,
            timeout_seconds=settings.claude_cli_timeout_seconds,
        )
    )

    log.info(
        "%s | [2/5] voiceover: %d scenes planned (%s)",
        tag,
        len(plan.get("scenes") or []),
        "Claude" if plan_cost > 0 else "saved plan",
    )
    narration = str(plan.get("narration") or job.get("prompt") or "").strip()
    progress(f"Recording the voice for {len(plan.get('scenes') or [])} scenes")
    audio_path, tts_cost = prepare_voiceover_sync(
        narration=narration,
        language=str(job.get("language") or "English"),
        work_dir=work_dir,
        duration_seconds=target_duration,
        fal_key=settings.fal_key,
        voice_preference=settings.voice,
        voice_engine=settings.voice_engine,
        mithi_model_dir=settings.mithi_model_dir,
        mithi_threads=settings.mithi_threads,
    )
    audio_dur = media_duration_seconds(audio_path)
    log.info(
        "%s | [3/5] rendering: %.1fs of audio, runtime %s", tag, audio_dur, settings.render_runtime
    )
    scenes = scale_scenes_to_audio(list(plan.get("scenes") or []), audio_dur)
    budget_cap = float(job.get("estimated_cost_usd") or 1.0)

    if settings.render_runtime == "hyperframes":
        llm_cost, spent = author_and_render_page(
            job=job,
            plan=plan,
            scenes=scenes,
            audio_path=audio_path,
            audio_duration=audio_dur,
            work_dir=work_dir,
            output_path=output_path,
            settings=settings,
            tag=tag,
            progress=progress,
        )
        total_cost = round(plan_cost + llm_cost + tts_cost + spent, 4)
        # Keep the page and its voice as the recipe for later edits (D-106).
        shutil.rmtree(work_dir / RECIPE_DIR, ignore_errors=True)
        (work_dir / "hyperframes").rename(work_dir / RECIPE_DIR)
        return RenderOutcome(
            output_path=output_path,
            actual_cost_usd=total_cost,
            render_runtime=settings.render_runtime,
            paid_step_attempted=paid_step,
            plan_json={
                **plan,
                "scenes": timed_scenes(scenes),
                "editable": True,
                "voice_file": f"assets/{audio_path.name}",
            },
            recipe_saved=True,
        )

    edit_decisions, asset_manifest = build_edit_decisions(
        job_id=job["id"],
        plan={**plan, "scenes": scenes},
        runtime=settings.render_runtime,
        work_dir=work_dir,
        audio_path=audio_path,
    )
    progress("Rendering the video")
    spent = _invoke_openmontage_compose(
        repo_dir=settings.openmontage_repo_dir,
        work_dir=work_dir,
        edit_decisions=edit_decisions,
        asset_manifest=asset_manifest,
        output_path=output_path,
        audio_path=audio_path,
        budget_cap_usd=budget_cap,
        cache_max_gb=settings.cache_max_gb,
    )
    return RenderOutcome(
        output_path=output_path,
        actual_cost_usd=round(plan_cost + tts_cost + spent, 4),
        render_runtime=settings.render_runtime,
        paid_step_attempted=paid_step,
        plan_json=plan,
    )


def lock_data_dir(data_dir: Path) -> None:
    """Make /data private to the worker before an agent runs as another user (D-093).

    /data is shared with the backend (same uid) and holds every customer's files. Fails closed:
    if it cannot be made private, the agent does not start.
    """
    try:
        os.chmod(data_dir, 0o700)
        mode = data_dir.stat().st_mode & 0o777
    except OSError as exc:
        raise RuntimeError(f"cannot make {data_dir} private, so the agent was not started") from exc
    if mode & 0o077:
        raise RuntimeError(f"{data_dir} is still readable by others, so the agent was not started")


def _render_with_agent(
    job: dict[str, Any],
    work_dir: Path,
    settings: WorkerSettings,
    output_path: Path,
    target_duration: float,
    tag: str,
    *,
    cinematic_gl: str = "",
    progress: ProgressFn = no_progress,
) -> RenderOutcome:
    """Agent mode (D-093): narration, Frameforge voice, then OpenMontage's own pipeline.
    Studio, or Cinematic when cinematic_gl names the GPU renderer: a GLSL scene filmed with a
    three.js camera (D-099, D-100)."""
    if settings.agent_user:
        lock_data_dir(settings.data_dir)
    existing_plan = job.get("plan_json")
    if (
        isinstance(existing_plan, dict)
        and existing_plan.get("author_mode") == "agent"
        and isinstance(existing_plan.get("narration"), str)
    ):
        plan, narration_cost = existing_plan, 0.0
    else:
        progress("Writing the story")
        plan, narration_cost = write_narration_sync(
            prompt=str(job.get("prompt") or ""),
            language=str(job.get("language") or "English"),
            target_duration_seconds=int(target_duration),
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_cli_timeout_seconds,
        )
    narration = str(plan.get("narration") or "").strip()
    audio_path: Path | None = None
    tts_cost = 0.0
    if narration:
        log.info("%s | [2/5] voiceover: Frameforge voice for the narration", tag)
        progress("Recording the voice")
        audio_path, tts_cost = prepare_voiceover_sync(
            narration=narration,
            language=str(job.get("language") or "English"),
            work_dir=work_dir,
            duration_seconds=target_duration,
            fal_key=settings.fal_key,
            voice_preference=settings.voice,
            voice_engine=settings.voice_engine,
            mithi_model_dir=settings.mithi_model_dir,
            mithi_threads=settings.mithi_threads,
        )
        seconds = media_duration_seconds(audio_path)
        if seconds <= 0:
            raise RuntimeError("the voiceover has no length")
    else:
        # The customer asked for a story told without a voice (D-093).
        log.info("%s | [2/5] voiceover: none, the request asks for no narration", tag)
        seconds = target_duration
    log.info(
        "%s | [3/5] Claude agent is making the video with OpenMontage (%.1fs%s%s)",
        tag,
        seconds,
        " of narration" if narration else ", no narration",
        f", cinematic 3D (shader scene, three.js camera) on the GPU, --gl={cinematic_gl}"
        if cinematic_gl
        else "",
    )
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
        audio_path=audio_path,
        seconds=seconds,
        output_path=output_path,
        remotion_cache_max_gb=settings.remotion_cache_max_gb,
        cinematic_gl=cinematic_gl,
        progress=progress,
        recipe_dir=work_dir / RECIPE_DIR,
    )
    plan, recipe_saved = _checked_agent_recipe(
        # The kept project's files use this id; an edit has to replace it (D-108).
        {**plan, "project_id": project_id_for(str(job["id"]), int(job.get("attempts") or 1))},
        work_dir / RECIPE_DIR,
        narration,
        seconds,
        tag,
    )
    return RenderOutcome(
        output_path=output_path,
        actual_cost_usd=round(narration_cost + tts_cost + agent.cost_usd, 4),
        render_runtime="remotion",
        paid_step_attempted=job.get("tier") == "premium",
        plan_json=plan,
        recipe_saved=recipe_saved,
    )


def _checked_agent_recipe(
    plan: dict[str, Any], recipe: Path, narration: str, seconds: float, tag: str
) -> tuple[dict[str, Any], bool]:
    """Read the agent's scene list from the recipe. A good one makes the video editable; a
    missing or wrong one never fails the video, it only drops the recipe (D-106)."""
    try:
        scenes = json.loads((recipe / "project" / SCENES_FILE).read_text(encoding="utf-8"))
        problems = scene_list_problems(scenes, narration=narration, video_seconds=seconds)
    except (OSError, ValueError) as exc:
        scenes, problems = None, [f"no readable {SCENES_FILE} ({type(exc).__name__})"]
    if problems:
        log.warning("%s | not editable, the scene list is not usable: %s", tag, "; ".join(problems))
        shutil.rmtree(recipe, ignore_errors=True)
        return {**plan, "editable": False}, False
    return {**plan, "scenes": scenes, "editable": True}, True
