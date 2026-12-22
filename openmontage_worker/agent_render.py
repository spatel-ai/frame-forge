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
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .claude_agent import ClaudeAgentResult, run_claude_agent
from .claude_cli import run_claude_print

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
        label="claude narration",
    )
    cleaned = res.text.strip()
    fenced = _JSON_FENCE_RE.match(cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    try:
        parsed = json.loads(cleaned)
    except ValueError as exc:
        raise AgentRenderError("Claude's narration was not valid JSON") from exc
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


def build_agent_prompt(
    *,
    project_id: str,
    prompt: str,
    language: str,
    style_hint: str,
    narration: str,
    audio_path: Path | None,
    seconds: float,
) -> str:
    """The task for the agent: OpenMontage's own process, with the requester's standing choices.

    The choices are the ones the local runs made (character-animation, Remotion, atelier, no
    music, full-run pre-authorization); nothing here sets a visual style.
    """
    length = f"{seconds:.1f}"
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
7. Do not open the Backlot board or a browser for review; review renders and frames yourself.

Project id: {project_id} (initialize the project with exactly this id).
Deliverable: projects/{project_id}/renders/final.mp4, 1920x1080 landscape, at least {length}
seconds long, {deliverable_sound}.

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
) -> ClaudeAgentResult:
    """Run the agent and leave the finished video at output_path: with the Frameforge narration
    when there is one, else as the agent made it (the customer asked for no voice)."""
    if not claude_cli:
        raise AgentRenderError("Claude is off, so this video cannot be made")
    project_id = project_id_for(str(job.get("id") or ""))
    # A job retried after a worker crash starts clean.
    _remove_project(repo_dir, project_id, run_as_user)
    inbox = Path(tempfile.mkdtemp(prefix="ff-agent-"))
    try:
        # The agent may run as another user, which cannot read /data: hand it a readable copy.
        inbox.chmod(0o755)
        shared_audio: Path | None = None
        if narration and audio_path is not None:
            shared_audio = inbox / f"narration{audio_path.suffix or '.wav'}"
            shutil.copyfile(audio_path, shared_audio)
            shared_audio.chmod(0o644)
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
            ),
            cwd=repo_dir,
            timeout_seconds=timeout_seconds,
            run_as_user=run_as_user,
            label=f"youtube {job.get('id')} agent",
        )
        last_line = (result.final_message.splitlines() or [""])[-1].strip()
        if last_line.upper().startswith("FAILED"):
            raise AgentRenderError(f"the agent could not finish: {last_line[:_MAX_REASON]}")
        produced = repo_dir / "projects" / project_id / "renders" / "final.mp4"
        if not produced.is_file():
            raise AgentRenderError(f"the agent finished without {produced}")
        if shared_audio is not None and audio_path is not None:
            finish_video(produced, audio_path, output_path, seconds)
        else:
            finish_silent_video(produced, output_path)
    finally:
        shutil.rmtree(inbox, ignore_errors=True)
        # Success or failure, the project folder goes: the log line holds the reason.
        _remove_project(repo_dir, project_id, run_as_user)
    return result
