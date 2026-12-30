"""Agent mode (D-093): Claude Code runs OpenMontage's own pipeline, as in a local run.

A local OpenMontage run is Claude Code working in the OpenMontage repository: it reads
AGENT_GUIDE.md and the stage skills, then goes stage by stage (research, proposal, script,
character design, rig plan, scene plan, assets, edit, compose), rendering with Remotion in atelier
mode and reviewing its own output. This module runs that same agent unattended:

1. Claude writes the narration words (one short call, no style rules).
2. Frameforge makes the voice from those words (voice sources unchanged).
3. The agent runs OpenMontage's character-animation pipeline around that narration, with every
   approval gate pre-authorized (OpenMontage's `approval_policy` decision), and renders
   projects/<id>/renders/final.mp4.
4. The worker lays the Frameforge narration onto that video, so the voice is always the one
   Frameforge made, and holds the last frame if the video is shorter than the voice.

The agent gets a minimal environment (claude_cli.agent_env) and, in the worker image, runs as a
separate user with no access to /data.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .claude_agent import ClaudeAgentResult, run_claude_agent
from .claude_auth import PAID_CLAUDE_ENV_KEYS
from .claude_cli import run_claude_print
from .kit import kit_layer, kit_symbols, studio_kit_files
from .progress import ProgressFn, no_progress

log = logging.getLogger("openmontage_worker")

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
_MAX_REASON = 300

NARRATION_SYSTEM_PROMPT = (
    "You write the spoken narration for one short video. Return strict JSON only: "
    '{"title": "<short title>", "narration": "<the words the narrator speaks>"}. '
    "Write in the requested language. Tell the request as a story or explanation that suits it, "
    "sized to the target duration at a natural speaking pace (about 2.3 words per second in "
    "English). Only the spoken words: no stage directions, scene labels, speaker names or "
    "markdown. If the request asks for no narration, no voice or no spoken words, return "
    '"narration": "" (an empty string) and still give a title.'
)


def _first_json_object(text: str) -> Any:
    """The JSON answer in Claude's reply: the whole reply, a ```json block, or the first JSON
    object inside a reply that has a sentence around it. None when there is no JSON."""
    cleaned = text.strip()
    fenced = _JSON_FENCE_RE.match(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    start = cleaned.find("{")
    while start != -1:
        try:
            value, _end = decoder.raw_decode(cleaned, start)
        except ValueError:
            start = cleaned.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = cleaned.find("{", start + 1)
    return None


class AgentRenderError(RuntimeError):
    """The agent run did not produce a usable video. The message is for logs, not customers."""


def project_id_for(job_id: str) -> str:
    """OpenMontage project id for a job: kebab-case, unique, and matched by the image's sudoers."""
    safe = re.sub(r"[^a-z0-9-]", "-", str(job_id).lower()).strip("-")
    if not safe:
        raise AgentRenderError("job has no id")
    return f"ff-{safe}"


def write_narration_sync(
    *,
    prompt: str,
    language: str,
    target_duration_seconds: int,
    claude_cli: str,
    model: str,
    timeout_seconds: float,
) -> tuple[dict[str, Any], float]:
    """Claude writes the narration words. Returns ({"title", "narration", ...}, cost in USD).

    An empty narration is valid: the customer asked for a video told without a voice (D-093).
    """
    if not claude_cli:
        raise AgentRenderError(
            "Claude is off (AVATAR_CLAUDE_MODE=mock or the Claude CLI was not found), so this "
            "video cannot be made"
        )
    res = run_claude_print(
        cli=claude_cli,
        model=model,
        system_prompt=NARRATION_SYSTEM_PROMPT,
        user_prompt=(
            f"Language: {language}\nTarget duration seconds: {target_duration_seconds}\n"
            f"<customer_request>\n{prompt}\n</customer_request>\nReturn strict JSON only."
        ),
        timeout_seconds=timeout_seconds,
        drop_env=PAID_CLAUDE_ENV_KEYS,
        label="claude narration",
    )
    parsed = _first_json_object(res.text)
    if parsed is None:
        raise AgentRenderError("Claude's narration was not valid JSON")
    if not isinstance(parsed, dict):
        raise AgentRenderError("Claude's narration was not a JSON object")
    narration = parsed.get("narration")
    if narration is None:
        narration = ""
    if not isinstance(narration, str):
        raise AgentRenderError("Claude's narration was not text")
    plan = {
        "title": str(parsed.get("title") or "").strip(),
        "narration": narration.strip(),
        "language": language,
        "author_mode": "agent",
    }
    return plan, res.cost_usd


# Cinematic (D-100): the shader draws the world, three.js moves the camera; both run in Remotion.
THREE_PACKAGES = ("three", "@react-three/fiber", "@remotion/three")


def check_three_installed(repo_dir: Path) -> None:
    """Cinematic needs three.js in OpenMontage's Remotion; stop with a clear reason if it is not."""
    composer = repo_dir / "remotion-composer"
    missing = [
        pkg
        for pkg in THREE_PACKAGES
        if not (composer / "node_modules" / pkg / "package.json").is_file()
    ]
    if missing:
        raise AgentRenderError(
            "Cinematic needs three.js in OpenMontage's remotion-composer; missing: "
            + ", ".join(missing)
        )


def kit_files(kit: str, *, cinematic: bool) -> dict[str, str]:
    """The files a part of a long video hands its agent (D-108): Cinematic's 3D world, or the
    drawing kit as a Remotion module."""
    return {"world.glsl": kit} if cinematic else studio_kit_files(kit)


def kit_section(kit: str, folder: str, *, cinematic: bool) -> str:
    """What the agent is told about the long video's shared world or drawing kit."""
    if cinematic:
        return f"""
LONG VIDEO WORLD: this video is one part of a longer film, and every part films the same
3D world and characters. {folder}/world.glsl holds them: sdWorld (every place), one function per
character and vehicle with pose controls, and worldMaterial (the colours); its first comment maps
the world. Paste it unchanged into your fragment shader and build your scene only from it: never
model your own version of a place, character or vehicle and never change its shapes or colours.
Your work is the camera, the characters' positions and poses over time, the light (time of day,
weather) and effects.
"""
    names = "\n".join(
        f"- {ident} ({kit_layer(ident)}): {desc or ident}" for ident, desc, _box in kit_symbols(kit)
    )
    return f"""
LONG VIDEO DRAWING KIT: this video is one part of a longer film, and every part uses the same
drawings. Copy {folder}/FrameforgeKit.tsx into your composition's source and use it:
render <KitDefs /> once at the top of the composition, build every scene's picture with
<Stage sky=... world=... vehicles=... front=... people=... effects=... /> (it always paints the
layers in that order, back to front), and place every character, vehicle, place, crowd person and
prop ONLY with <Kit id="..." x={{...}} y={{...}} height={{...}} flip /> from this list, never
as your own drawing. A world (kit-world-<name>-back and -front) is one place drawn as a wide
strip of 1920-wide views: place both pieces at x 0 and show a view with <Stage camera={{...}}>
set to the view's x (camera moves only the world and front layers; for people standing in the
world, subtract camera from their x); its sky is transparent, so paint the sky in the sky layer.
Put the scenes inside <SceneChanges scenes={{[{{ durationInFrames, content }}, ...]}} />: each
scene fades in over the one before, so never animate the change between scenes yourself and never
fade to black, white or a plain colour. JOURNEYS: when someone travels from one place to another
(a bus driving from the hill road to the market), show the trip as one scene: keep the traveller
near the middle and moving while camera moves from the first place's view to the next, starting
gently and slowing to a stop on arrival. Never jump from one place to the next.
Feet and wheels stand on the world's ground line or on something under them; nobody floats.
Your work is the staging, the motion, the camera, the light and the effects.
The drawings (id, layer, what it is):
{names}
"""


def build_agent_prompt(
    *,
    project_id: str,
    prompt: str,
    language: str,
    style_hint: str,
    narration: str,
    audio_path: Path | None,
    seconds: float,
    cinematic_gl: str = "",
    time_limit_minutes: int = 60,
    long_video_section: str = "",
) -> str:
    """The task for the agent: OpenMontage's own process, with the requester's standing choices.

    The choices are the ones the local runs made (character-animation, Remotion, atelier, no
    music, full-run pre-authorization). Studio sets no visual style. Cinematic (cinematic_gl set,
    D-099, D-100): the true-3D look of the local Moon video, drawn by a GLSL shader, with the camera
    moved by three.js, rendered on the GPU.
    """
    length = f"{seconds:.1f}"
    look = ""
    if cinematic_gl:
        look = f"""
8. look: cinematic true 3D, made of two parts.
   - The world and the characters: one distance-field (ray-marched) scene in GLSL, traced per
     pixel: tactile forms lit like a feature film (a warm key light, a rim light, soft fill, real
     soft shadows and occlusion), depth of field and gentle bloom. No downloaded models, textures
     or stock components. Characters are original; never a known character, brand or franchise.
   - The camera: three.js (three, @react-three/fiber and @remotion/three are installed in
     remotion-composer). Draw the GLSL scene on one full-screen quad (a ShaderMaterial with
     toneMapped={{false}}) inside @remotion/three's ThreeCanvas with flat and linear set, so the
     colours are not corrected twice. Move a three.js PerspectiveCamera like a film camera: smooth
     eased paths (for example THREE.CatmullRomCurve3), lookAt targets that follow the
     characters, dolly-ins, orbits, tracking and crane moves, across several shots. Every frame,
     pass the camera's position, matrixWorld and projectionMatrixInverse to the shader as uniforms
     and build each ray from them, so the shader draws exactly what the three.js camera sees.
   - Drive every motion and camera move from the frame number, never from the clock.
9. GPU rendering: this machine renders WebGL on its GPU. Pass --gl={cinematic_gl} to every
   Remotion still and render command. Never use swangle or swiftshader: they render on the CPU,
   far too slowly. The whole run must finish within {time_limit_minutes} minutes, so time one
   1080p still early and keep the scene light enough for the full render to fit."""
    if narration and audio_path is not None:
        sound = f"""4. Narration: already recorded by the requester's voice service. It is the only
   narration. Do not generate speech and do not change or re-time the audio.
   - Audio file: {audio_path} ({length} seconds). Copy it into the project's assets/audio/.
   - Its words: <narration>{narration}</narration>
   Time the scenes and the characters' actions to these words across the full {length} seconds."""
        deliverable_sound = "with the narration audio"
    else:
        sound = f"""4. No narration: the requester wants the story told visually, without a voice.
   Do not generate speech. The video runs {length} seconds."""
        deliverable_sound = "with no narration"
    unit = (
        "a scene is a shot: a stretch of time with its own camera move and what is in view"
        if cinematic_gl
        else "a scene is one part of the story with its own staging and action"
    )
    scene_list = f"""Also write projects/{project_id}/frameforge_scenes.json, the video's scene list
(here {unit}): a JSON list, in order, covering the whole video from 0 to its end, each item
{{"start_seconds": number, "end_seconds": number, "description": "one short line", "narration":
"the exact words spoken in it"}}. The narrations joined must be the whole narration word for word
(empty strings when there is no narration). A later edit changes the video scene by scene from it.
"""
    review_and_look = (
        "7. Do not open the Backlot board or a browser for review; review renders and frames"
        " yourself." + look
    )
    return f"""Make one finished video with OpenMontage, in this repository, from start to finish.

Read AGENT_GUIDE.md first, then follow it and the skills it points to, exactly as you would for a
person at the keyboard, with these standing decisions from the requester. Log each one in the
project's decision_log when the run starts.

1. approval_policy: full_run_preauth. The requester pre-authorizes the full run. At every gated
   stage do your own review, then write the checkpoint as completed with human_approved=True and
   continue. Never stop to wait for approval.
2. pipeline_selection: character-animation.
3. render_runtime_selection: remotion. composition_mode: atelier (hand-authored, bespoke).
   HyperFrames is also installed; record it under options_considered.
{sound}
5. music_source: none.
6. Use only OpenMontage's local tools. Do not call paid providers and do not look for API keys.
{review_and_look}
{long_video_section}
Project id: {project_id} (initialize the project with exactly this id).
Deliverable: projects/{project_id}/renders/final.mp4, 1920x1080 landscape, at least {length}
seconds long, {deliverable_sound}.
{scene_list}

The video request (language: {language}; requested style: {style_hint}):
<customer_request>
{prompt}
</customer_request>

When final.mp4 is rendered and you have reviewed it, reply with exactly one line:
DONE projects/{project_id}/renders/final.mp4
If you cannot produce it, reply with one line that starts with FAILED: and the reason.
"""


def _probe(path: Path) -> tuple[bool, float]:
    """(has a video stream, duration in seconds) by ffprobe."""
    proc = subprocess.run(  # noqa: S603 - argument list, no shell
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0:
        return False, 0.0
    try:
        data = json.loads(proc.stdout or "{}")
    except ValueError:
        return False, 0.0
    has_video = any(s.get("codec_type") == "video" for s in data.get("streams") or [])
    try:
        duration = float((data.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return has_video, duration


def finish_video(
    video_path: Path, audio_path: Path, output_path: Path, audio_seconds: float
) -> None:
    """Put the Frameforge narration on the agent's video. A video shorter than the narration holds
    its last frame so no words are cut; a longer one keeps its ending after the voice stops."""
    has_video, video_seconds = _probe(video_path)
    if not has_video or video_seconds <= 0:
        raise AgentRenderError("the agent's final.mp4 has no playable video")
    hold = round(audio_seconds - video_seconds + 0.2, 2)
    args = ["ffmpeg", "-y", "-v", "error", "-i", str(video_path), "-i", str(audio_path)]
    if hold > 0:
        args += [
            "-vf",
            f"tpad=stop_mode=clone:stop_duration={hold}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
        ]
    else:
        args += ["-c:v", "copy"]
    args += [
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    proc = subprocess.run(args, capture_output=True, text=True, timeout=900, check=False)  # noqa: S603
    if proc.returncode != 0 or not output_path.is_file():
        raise AgentRenderError(f"adding the narration failed: {(proc.stderr or '')[-_MAX_REASON:]}")
    log.info(
        "agent | narration added: video %.1fs, voice %.1fs%s",
        video_seconds,
        audio_seconds,
        f", last frame held {hold:.1f}s" if hold > 0 else "",
    )


def finish_silent_video(video_path: Path, output_path: Path) -> None:
    """No narration was asked for: keep the agent's video as it is, once it is playable."""
    has_video, video_seconds = _probe(video_path)
    if not has_video or video_seconds <= 0:
        raise AgentRenderError("the agent's final.mp4 has no playable video")
    shutil.copyfile(video_path, output_path)
    log.info("agent | video kept as made (no narration asked for): %.1fs", video_seconds)


@dataclass(frozen=True)
class AgentEdit:
    """An edit run (D-106): the kept project to start from and the new scene list."""

    previous_project: Path
    previous_composer: Path | None
    previous_project_id: str
    scenes: list[dict[str, Any]]
    # One change for the whole video (D-106), applied to every scene.
    video_instruction: str | None = None


def build_agent_edit_section(
    *,
    previous_project: Path,
    previous_composer: Path | None,
    previous_project_id: str,
    scenes: list[dict[str, Any]],
    video_instruction: str | None = None,
) -> str:
    """The part of the brief that turns a new run into an edit of a finished video (D-106)."""
    keep = ("source_index", "start_seconds", "end_seconds", "description")
    rows = [
        {
            "scene": n,
            **{k: s[k] for k in keep if k in s},
            "narration": s.get("narration", ""),
            "changed": bool(s.get("changed")),
            **({"instruction": s["instruction"]} if s.get("instruction") else {}),
        }
        for n, s in enumerate(scenes, start=1)
    ]
    composer = (
        f" and {previous_composer} to remotion-composer/projects/<the new project id>"
        if previous_composer is not None
        else ""
    )
    whole_video = (
        f"""- Change for the whole video: {video_instruction}
  Apply it to every scene, together with each scene's own instruction. Keep each scene's
  narration, times and order.
"""
        if video_instruction
        else ""
    )
    return f"""
THIS RUN EDITS A FINISHED VIDEO. Do not start from nothing.
- Start from the previous project: copy {previous_project} to
  projects/<the new project id>{composer}.
  Replace the old project id {previous_project_id} with the new one in paths and code. Keep its
  decisions, characters, look and code; do not redo the earlier stages.
- The new scene list, in order, with each scene's new times:
<scenes>
{json.dumps(rows, indent=2, ensure_ascii=False)}
</scenes>
- Change only the scenes marked "changed": true, as their instruction and narration say. Keep
  every other scene's code, camera path and look exactly as they are, only moved to their new
  start time and length. Scenes not in the list are removed; follow the new order.
{whole_video}- Write the new frameforge_scenes.json for the edited video, then render and review as before.
"""


# Render outputs and installed packages are not part of a recipe: they can be gigabytes and an
# edit makes them again (D-106).
_RECIPE_IGNORE = shutil.ignore_patterns(
    "renders", "node_modules", "frames", "out", "*.mp4", "*.mov", "*.webm"
)


def save_agent_recipe(
    repo_dir: Path, project_id: str, audio_path: Path | None, recipe_dir: Path
) -> None:
    """Keep the agent's project (and its Remotion composer folder) without renders, and the
    voice, as the recipe a later edit starts from (D-106)."""
    shutil.rmtree(recipe_dir, ignore_errors=True)
    recipe_dir.mkdir(parents=True)
    shutil.copytree(
        repo_dir / "projects" / project_id, recipe_dir / "project", ignore=_RECIPE_IGNORE
    )
    composer = repo_dir / "remotion-composer" / "projects" / project_id
    if composer.is_dir():
        shutil.copytree(composer, recipe_dir / "composer", ignore=_RECIPE_IGNORE)
    if audio_path is not None and audio_path.is_file():
        shutil.copyfile(audio_path, recipe_dir / f"narration{audio_path.suffix or '.wav'}")


def _remove_project(repo_dir: Path, project_id: str, run_as_user: str) -> None:
    """Delete the agent's project folders. Under a separate user they belong to that user, so the
    worker removes them through the two rm commands the image's sudoers allows."""
    targets = [
        repo_dir / "projects" / project_id,
        repo_dir / "remotion-composer" / "projects" / project_id,
    ]
    for target in targets:
        if not target.exists() and not target.is_symlink():
            continue
        if run_as_user:
            subprocess.run(  # noqa: S603 - argument list, no shell
                ["sudo", "-n", "-u", run_as_user, "/usr/bin/rm", "-rf", "--", str(target)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        elif target.is_symlink() or target.is_file():
            target.unlink(missing_ok=True)
        else:
            shutil.rmtree(target, ignore_errors=True)


# Remotion's webpack build cache. It only speeds up the next bundle, so clearing it never changes a
# video. node_modules/.remotion (the headless browser) is a different folder and is never touched.
REMOTION_CACHE_PARTS = ("remotion-composer", "node_modules", ".cache")


def _folder_bytes(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).lstat().st_size
            except OSError:
                continue
    return total


def trim_remotion_cache(repo_dir: Path, run_as_user: str, max_gb: int) -> bool:
    """Clear Remotion's build cache when it is over max_gb (D-097). Called only before a job
    starts, never during a render; each worker container has its own OpenMontage copy. Never
    fails the job: a cache left in place only uses disk. True when it was cleared."""
    cache = repo_dir.joinpath(*REMOTION_CACHE_PARTS)
    try:
        if not cache.is_dir() or cache.is_symlink():
            return False
        size = _folder_bytes(cache)
        if size <= max_gb * 1024**3:
            return False
        log.info(
            "Remotion cache is %.1f GB, over the %d GB limit; clearing it before this job",
            size / 1024**3,
            max_gb,
        )
        if run_as_user:
            # The agent made these files; the image's sudoers allows exactly this one command.
            subprocess.run(  # noqa: S603 - argument list, no shell
                ["sudo", "-n", "-u", run_as_user, "/usr/bin/rm", "-rf", "--", str(cache)],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        else:
            shutil.rmtree(cache, ignore_errors=True)
        return True
    except (OSError, subprocess.SubprocessError):
        log.warning("Could not clear the Remotion cache at %s", cache)
        return False


def make_video_with_agent(
    *,
    job: dict[str, Any],
    repo_dir: Path,
    claude_cli: str,
    model: str,
    timeout_seconds: float,
    run_as_user: str,
    narration: str,
    audio_path: Path | None,
    seconds: float,
    output_path: Path,
    remotion_cache_max_gb: int = 2,
    cinematic_gl: str = "",
    progress: ProgressFn = no_progress,
    recipe_dir: Path | None = None,
    edit: AgentEdit | None = None,
    long_video_kit: str = "",
) -> ClaudeAgentResult:
    """Run the agent and leave the finished video at output_path: with the Frameforge narration
    when there is one, else as the agent made it (the customer asked for no voice)."""
    if not claude_cli:
        raise AgentRenderError("Claude is off, so this video cannot be made")
    project_id = project_id_for(str(job.get("id") or ""))
    # A job retried after a worker crash starts clean.
    _remove_project(repo_dir, project_id, run_as_user)
    trim_remotion_cache(repo_dir, run_as_user, remotion_cache_max_gb)
    if cinematic_gl:
        check_three_installed(repo_dir)
    inbox = Path(tempfile.mkdtemp(prefix="ff-agent-"))
    try:
        # The agent may run as another user, which cannot read /data: hand it a readable copy.
        inbox.chmod(0o755)
        shared_audio: Path | None = None
        if narration and audio_path is not None:
            shared_audio = inbox / f"narration{audio_path.suffix or '.wav'}"
            shutil.copyfile(audio_path, shared_audio)
            shared_audio.chmod(0o644)
        long_video_section = ""
        if long_video_kit:
            # A part of a long video (D-108): readable copies of the shared world or kit.
            kit_dir = inbox / "kit"
            kit_dir.mkdir()
            kit_dir.chmod(0o755)
            for name, text in kit_files(long_video_kit, cinematic=bool(cinematic_gl)).items():
                (kit_dir / name).write_text(text, encoding="utf-8")
                (kit_dir / name).chmod(0o644)
            long_video_section = kit_section(
                long_video_kit, str(kit_dir), cinematic=bool(cinematic_gl)
            )
        edit_section = ""
        if edit is not None:
            # The agent may run as another user: hand it readable copies of the kept project.
            handed = inbox / "previous_project"
            shutil.copytree(edit.previous_project, handed)
            handed_composer: Path | None = None
            if edit.previous_composer is not None and edit.previous_composer.is_dir():
                handed_composer = inbox / "previous_composer"
                shutil.copytree(edit.previous_composer, handed_composer)
            for path in inbox.rglob("*"):
                path.chmod(0o755 if path.is_dir() else 0o644)
            edit_section = build_agent_edit_section(
                previous_project=handed,
                previous_composer=handed_composer,
                previous_project_id=edit.previous_project_id,
                scenes=edit.scenes,
                video_instruction=edit.video_instruction,
            )
        result = run_claude_agent(
            cli=claude_cli,
            model=model,
            prompt=build_agent_prompt(
                project_id=project_id,
                prompt=str(job.get("prompt") or ""),
                language=str(job.get("language") or "English"),
                style_hint=str(job.get("pipeline") or "animated-explainer"),
                narration=narration,
                audio_path=shared_audio,
                seconds=seconds,
                cinematic_gl=cinematic_gl,
                time_limit_minutes=max(1, int(timeout_seconds // 60)),
                long_video_section=long_video_section,
            )
            + edit_section,
            cwd=repo_dir,
            timeout_seconds=timeout_seconds,
            run_as_user=run_as_user,
            label=f"youtube {job.get('id')} agent",
            progress=progress,
        )
        last_line = (result.final_message.splitlines() or [""])[-1].strip()
        if last_line.upper().startswith("FAILED"):
            raise AgentRenderError(f"the agent could not finish: {last_line[:_MAX_REASON]}")
        produced = repo_dir / "projects" / project_id / "renders" / "final.mp4"
        if not produced.is_file():
            raise AgentRenderError(f"the agent finished without {produced}")
        progress("Adding the voice to the video" if shared_audio is not None else "Finishing")
        if shared_audio is not None and audio_path is not None:
            finish_video(produced, audio_path, output_path, seconds)
        else:
            finish_silent_video(produced, output_path)
        if recipe_dir is not None:
            try:
                save_agent_recipe(repo_dir, project_id, audio_path, recipe_dir)
            except OSError as exc:
                # The recipe is extra: the video is still delivered, only not editable (D-106).
                log.warning("agent | could not keep the project for edits: %s", exc)
                shutil.rmtree(recipe_dir, ignore_errors=True)
    finally:
        shutil.rmtree(inbox, ignore_errors=True)
        # Success or failure, the project folder goes: the log line holds the reason.
        _remove_project(repo_dir, project_id, run_as_user)
    return result
