"""YouTube video job service: enqueue, credit hold/capture, planning, and local/dev runner."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import shutil
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine

from ..core.config import Settings
from ..core.errors import ApiError
from ..core.live_process import run_live
from ..media.storage import VideoStorage, build_video_storage
from ..providers import Provider
from ..scripts.generator import ScriptLlmClient, is_live_claude_client
from ..scripts.policy import PolicyViolationError, check_content_policy
from ..wallet import ledger
from . import scene_pictures
from .atelier import (
    AtelierError,
    generate_atelier_workspace,
)
from .db import (
    ASSETS_READY,
    COMPLETED,
    FAILED,
    LONG,
    PLANNING,
    RENDERING,
    UPLOADING,
    YouTubeJobConflict,
    YouTubeJobStore,
)
from .edits import is_editable, scenes_from_plan, validate_edit
from .long_video import (
    CHARS_PER_SECOND,
    LongVideoStore,
    estimated_seconds,
    segments_out,
    summary_out,
)
from .planner import build_youtube_plan
from .renderer import (
    build_openmontage_atelier_payload,
    build_openmontage_compose_payload,
    encode_scene_slideshow_mp4,
    media_duration_seconds,
    render_scene_cards,
    scale_scenes_to_audio,
    with_node22_path,
    write_silent_wav,
)
from .schemas import (
    CreateLongVideoIn,
    CreateYouTubeJobIn,
    EditYouTubeJobIn,
    LongVideoConfigOut,
    LongVideoOut,
    YouTubeConfigOut,
    YouTubeJobOut,
    YouTubeModeOut,
    YouTubePipelineOut,
    YouTubeProgressStepOut,
    YouTubeQueueStatsOut,
    YouTubeSceneOut,
    YouTubeScenesOut,
    YouTubeTierOut,
)
from .style_guide import check_report_problems

log = logging.getLogger("avatar")


class RenderCheckFailed(RuntimeError):
    """`hyperframes check` rejected the authored page; `problems` are its error findings."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("HyperFrames quality check failed: " + "; ".join(problems[:5]))
        self.problems = problems


class _JobTakenOver(Exception):
    """This claim no longer holds the job (its lease was taken over)."""


def _publish(source: Path, target: Path) -> None:
    """Move an attempt's files into the job's folder, replacing leftovers there."""
    for child in list(source.iterdir()):
        destination = target / child.name
        if destination.is_dir():
            shutil.rmtree(destination)
        child.replace(destination)
    source.rmdir()


def _check_problems_from_file(path: Path) -> list[str]:
    """Error findings the render script saved (kept out of the terminal: they quote page text)."""
    if not path.is_file():
        return []
    try:
        return check_report_problems(json.loads(path.read_text(encoding="utf-8")))
    except ValueError:
        return []
    finally:
        path.unlink(missing_ok=True)


_RENDER_FAILED_MESSAGE = (
    "We could not render this video. Your credits were returned. Please try again."
)

# A long video starts at about a minute; a shorter script is what a normal video is for (D-111).
_LONG_MIN_CHARS = 60 * CHARS_PER_SECOND

_TIERS: tuple[tuple[str, str, str], ...] = (
    (
        "standard",
        "Standard (Templates & Free Stock)",
        "Programmatic motion templates and free stock visuals with Kokoro/Gemini voiceover.",
    ),
    (
        "premium",
        "Premium (AI Video Clips)",
        "Adds AI-generated video clips for hero scenes via OpenMontage video_selector.",
    ),
)

# The three ways to make a video (D-098). Labels and descriptions are what the customer reads.
_MODES: tuple[tuple[str, str, str], ...] = (
    ("standard", "Standard", "A quick animated video from one creative pass."),
    ("studio", "Studio", "Full creative process for richer animation."),
    ("cinematic", "Cinematic", "Film-like 3D video."),
)

_PIPELINES: tuple[tuple[str, str, str], ...] = (
    (
        "animated-explainer",
        "Explainer Video",
        "Structured educational or product explainer with motion cards and captions.",
    ),
    (
        "documentary-montage",
        "Documentary Montage",
        "Retrieval-first visual montage using stock footage and narrative pacing.",
    ),
    (
        "cinematic",
        "Cinematic Story",
        "Mood-driven short film or dramatic narrative edit.",
    ),
)


@dataclass(frozen=True)
class RenderResult:
    output_path: Path
    actual_cost_usd: float
    paid_step_attempted: bool = False


def progress_steps(raw: Any) -> list[YouTubeProgressStepOut]:
    """The worker's step messages as stored (D-101): well-formed ones only, each step once at
    the time it first started (older jobs stored every back-and-forth), at most 40, and always
    the first, which is the job's start time."""
    if not isinstance(raw, list):
        return []
    steps: list[YouTubeProgressStepOut] = []
    seen: set[str] = set()
    for item in raw:
        if not (
            isinstance(item, dict)
            and isinstance(item.get("at"), str)
            and isinstance(item.get("text"), str)
        ):
            continue
        step_text = item["text"][:120]
        if step_text in seen:
            continue
        seen.add(step_text)
        steps.append(YouTubeProgressStepOut(at=item["at"], text=step_text))
    return steps[:1] + steps[1:][-39:] if len(steps) > 40 else steps


class YouTubeService:
    """Manages YouTube video jobs, PostgreSQL queue metrics, and optional dev worker loop."""

    def __init__(
        self,
        settings: Settings,
        engine: Engine,
        provider: Provider,
        *,
        script_client: ScriptLlmClient | None = None,
        storage: VideoStorage | None = None,
    ) -> None:
        self.settings = settings
        self.store = YouTubeJobStore(engine)
        self.long = LongVideoStore(self.store)
        self.provider = provider
        self.script_client = script_client
        self.storage = storage if storage is not None else build_video_storage(settings)
        self._worker_id = f"api-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._inflight: set[asyncio.Task[None]] = set()
        self._slots = asyncio.Semaphore(max(1, settings.youtube_max_concurrent_per_worker))

    def job_dir(self, job_id: str) -> Path:
        return self.settings.youtube_dir / job_id

    def config(self) -> YouTubeConfigOut:
        return YouTubeConfigOut(
            enabled=self.settings.youtube_enabled,
            languages=list(self.settings.languages),
            modes=[
                YouTubeModeOut(
                    id=mid,  # type: ignore[arg-type]
                    label=label,
                    description=desc if self.mode_available(mid) else f"{desc} Coming soon.",
                    available=self.mode_available(mid),
                )
                for mid, label, desc in _MODES
            ],
            tiers=[
                YouTubeTierOut(
                    id=tid,  # type: ignore[arg-type]
                    label=label,
                    description=desc,
                    credits_per_30s=(
                        self.settings.youtube_premium_credits_per_30s
                        if tid == "premium"
                        else self.settings.youtube_standard_credits_per_30s
                    ),
                )
                for tid, label, desc in _TIERS
            ],
            pipelines=[
                YouTubePipelineOut(id=pid, label=label, description=desc)  # type: ignore[arg-type]
                for pid, label, desc in _PIPELINES
            ],
            min_duration_seconds=15,
            max_duration_seconds=180,
            render_runtime=self.settings.youtube_render_runtime,
            min_workers=self.settings.youtube_min_workers,
            max_workers=self.settings.youtube_max_workers,
            long_video=(
                LongVideoConfigOut(
                    min_script_chars=_LONG_MIN_CHARS,
                    max_script_chars=self._long_max_chars,
                    chars_per_second=CHARS_PER_SECOND,
                )
                if self.long_enabled
                else None
            ),
        )

    @property
    def long_enabled(self) -> bool:
        return self.settings.youtube_enabled and self.settings.youtube_long_enabled

    @property
    def _long_max_chars(self) -> int:
        return self.settings.youtube_long_max_seconds * CHARS_PER_SECOND

    def mode_available(self, mode: str) -> bool:
        """Standard always. Studio and Cinematic only where the OpenMontage worker makes the
        video (the in-process worker has no agent mode), or in mock mode. Cinematic also needs
        YT_CINEMATIC_ENABLED, set once a worker has a GPU (D-099)."""
        if mode == "standard":
            return True
        on_worker = (
            not self.settings.youtube_in_process_worker
            or self.settings.youtube_worker_mode == "mock"
        )
        if mode == "studio":
            return on_worker
        if mode == "cinematic":
            return on_worker and self.settings.youtube_cinematic_enabled
        return False

    def check_mode(self, mode: str) -> None:
        """Refuse a mode that cannot be made here, before any credits are held."""
        if not self.mode_available(mode):
            raise ApiError(
                422,
                "This video option is not available yet. Choose Standard or Studio.",
                "validation_error",
                {"mode": "This option is not available yet."},
            )

    def credit_price(self, tier: str, target_duration_seconds: int) -> int:
        units = max(1, math.ceil(target_duration_seconds / 30))
        rate = (
            self.settings.youtube_premium_credits_per_30s
            if tier == "premium"
            else self.settings.youtube_standard_credits_per_30s
        )
        return units * rate

    def queue_stats(self) -> YouTubeQueueStatsOut:
        queued, active = self.store.queue_metrics()
        demand = queued + active
        per_worker = max(1, self.settings.youtube_max_concurrent_per_worker)
        needed = (demand + per_worker - 1) // per_worker if demand > 0 else 0
        desired = max(
            self.settings.youtube_min_workers, min(self.settings.youtube_max_workers, needed)
        )
        return YouTubeQueueStatsOut(
            queued=queued,
            active=active,
            desired_workers=desired,
            min_workers=self.settings.youtube_min_workers,
            max_workers=self.settings.youtube_max_workers,
        )

    def enqueue(
        self,
        user_id: str,
        payload: CreateYouTubeJobIn,
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if not self.settings.youtube_enabled:
            raise ApiError(404, "YouTube video creation is not enabled.", "youtube_disabled")
        if (
            self.settings.youtube_in_process_worker
            and self.settings.youtube_worker_mode != "mock"
            and not is_live_claude_client(self.script_client)
        ):
            # Refuse up front instead of reserving credits for a job that cannot succeed (D-092).
            raise ApiError(
                503,
                "YouTube videos can't be made right now. Please try again later.",
                "youtube_unavailable",
            )
        if idempotency_key is not None:
            existing = self.store.get_by_idempotency_key(user_id, idempotency_key)
            if existing is not None:
                return existing
        if payload.language not in self.settings.languages:
            raise ApiError(
                422,
                f"Language must be one of: {', '.join(self.settings.languages)}.",
                "validation_error",
                {"language": "Unsupported language."},
            )
        self.check_prompt(payload.prompt)
        self.check_mode(payload.mode)

        credits_held = self.credit_price(payload.tier, payload.target_duration_seconds)
        estimated_cost_usd = 2.00 if payload.tier == "premium" else 0.15
        job_id = uuid.uuid4().hex
        try:
            job = self.store.create_with_hold(
                job_id=job_id,
                user_id=user_id,
                tier=payload.tier,
                pipeline=payload.pipeline,
                mode=payload.mode,
                language=payload.language,
                prompt=payload.prompt,
                target_duration_seconds=payload.target_duration_seconds,
                credits_held=credits_held,
                estimated_cost_usd=estimated_cost_usd,
                plan_json=None,
                idempotency_key=idempotency_key,
                hold_step=lambda conn: ledger.youtube_hold(
                    conn, user_id, job_id, credits_held, attempt=1
                ),
            )
        except ledger.InsufficientCredits as exc:
            raise ApiError(
                402,
                f"This YouTube video costs {exc.required} credits. You have {exc.available}.",
                "insufficient_credits",
            ) from None
        return job

    def enqueue_long(
        self, user_id: str, payload: CreateLongVideoIn, *, idempotency_key: str | None = None
    ) -> LongVideoOut:
        """Queue a long video (D-111): one parent job, one credit hold at the normal price, and
        its planning task. The planner makes the segment tasks; they never cost credits."""
        if not self.long_enabled:
            raise ApiError(404, "Long videos are not available yet.", "long_video_disabled")
        if idempotency_key is not None:
            existing = self.store.get_by_idempotency_key(user_id, idempotency_key)
            if existing is not None:
                if existing["kind"] != LONG:
                    raise ApiError(
                        422,
                        "This Idempotency-Key was used for another video.",
                        "validation_error",
                        {"idempotency_key": "Already used."},
                    )
                return self._long_out(existing)
        if payload.language not in self.settings.languages:
            raise ApiError(
                422,
                f"Language must be one of: {', '.join(self.settings.languages)}.",
                "validation_error",
                {"language": "Unsupported language."},
            )
        chars = len(payload.script)
        if not _LONG_MIN_CHARS <= chars <= self._long_max_chars:
            message = (
                f"Your script has {chars} characters. A long video needs {_LONG_MIN_CHARS} to "
                f"{self._long_max_chars}."
            )
            raise ApiError(422, message, "validation_error", {"script": message})
        self.check_prompt(payload.script, field="script")
        seconds = estimated_seconds(payload.script)
        credits_held = self.credit_price("standard", seconds)
        job_id = uuid.uuid4().hex
        try:
            job = self.store.create_with_hold(
                job_id=job_id,
                user_id=user_id,
                kind=LONG,
                tier="standard",
                pipeline="animated-explainer",
                mode="standard",
                language=payload.language,
                prompt=payload.script,
                target_duration_seconds=seconds,
                credits_held=credits_held,
                estimated_cost_usd=round(0.15 * seconds / 30, 4),
                plan_json=None,
                idempotency_key=idempotency_key,
                hold_step=lambda conn: ledger.youtube_hold(
                    conn, user_id, job_id, credits_held, attempt=1
                ),
            )
        except ledger.InsufficientCredits as exc:
            raise ApiError(
                402,
                f"This YouTube video costs {exc.required} credits. You have {exc.available}.",
                "insufficient_credits",
            ) from None
        return self._long_out(job)

    def _long_out(self, job: dict[str, Any]) -> LongVideoOut:
        tasks = self.long.tasks(job["id"])
        return LongVideoOut(job=self.to_out(job, tasks=tasks), segments=segments_out(job, tasks))

    def long_video(self, user_id: str, job_id: str) -> LongVideoOut:
        """A long video and its segments. Also with the feature off: it only stops new ones."""
        job = self.store.get_owned(job_id, user_id)
        if job is None or job["kind"] != LONG:
            raise ApiError(404, "We could not find that long video.", "job_not_found")
        return self._long_out(job)

    def regenerate_segment(self, user_id: str, job_id: str, index: int) -> LongVideoOut:
        """Make one failed segment of a long video again (D-111)."""
        try:
            found = self.long.regenerate(job_id, user_id, index)
        except YouTubeJobConflict as exc:
            raise ApiError(409, str(exc), "segment_not_failed") from None
        if not found:
            raise ApiError(404, "We could not find that part of the video.", "segment_not_found")
        return self.long_video(user_id, job_id)

    def _release_step_for(self, job: dict[str, Any]) -> Callable[[Connection], object]:
        return lambda conn: ledger.youtube_release(conn, job["user_id"], job["id"], attempt=1)

    def check_prompt(self, prompt: str, *, field: str = "prompt") -> None:
        """Content policy for a YouTube prompt (used by enqueue and by schedules)."""
        try:
            check_content_policy(prompt)
        except PolicyViolationError as exc:
            raise ApiError(
                422,
                str(exc),
                "content_policy_rejected",
                {field: str(exc)},
            ) from None

    def archive_job(self, user_id: str, job_id: str) -> YouTubeJobOut:
        """Hide a finished video from the main list; nothing is deleted (D-105)."""
        return self._set_archived(user_id, job_id, True)

    def restore_job(self, user_id: str, job_id: str) -> YouTubeJobOut:
        """Bring an archived video back to the main list (D-105)."""
        return self._set_archived(user_id, job_id, False)

    def _set_archived(self, user_id: str, job_id: str, archived: bool) -> YouTubeJobOut:
        try:
            job = self.store.set_archived(job_id, user_id, archived)
        except YouTubeJobConflict as exc:
            raise ApiError(409, str(exc), "job_not_finished") from None
        if job is None:
            raise ApiError(404, "We could not find that YouTube video job.", "job_not_found")
        return self.to_out(job)

    def cancel_job(self, user_id: str, job_id: str) -> YouTubeJobOut:
        """Cancel a video that has not started and return its held credits (D-105). A long video
        can be cancelled until it is finished (D-116)."""
        owned = self.store.get_owned(job_id, user_id)
        try:
            if owned is not None and owned["kind"] == LONG:
                job = self.long.cancel(job_id, user_id, self._release_step_for)
                self._remove_parts([job_id])
            else:
                job = self.store.cancel_owned(
                    job_id,
                    user_id,
                    release_step=lambda conn: ledger.youtube_release(
                        conn, user_id, job_id, attempt=1
                    ),
                )
        except YouTubeJobConflict as exc:
            raise ApiError(409, str(exc), "job_not_queued") from None
        if job is None:
            raise ApiError(404, "We could not find that YouTube video job.", "job_not_found")
        return self.to_out(job)

    def _remove_parts(self, job_ids: list[str]) -> None:
        """Delete the files of long videos that ended without a video. A leftover is only disk."""
        for job_id in job_ids:
            shutil.rmtree(self.job_dir(job_id), ignore_errors=True)

    def _editable_job(self, user_id: str, job_id: str) -> dict[str, Any]:
        job = self.store.get_owned(job_id, user_id)
        if job is None:
            raise ApiError(404, "We could not find that YouTube video job.", "job_not_found")
        if not is_editable(job):
            raise ApiError(
                409,
                "This video can't be edited. Only finished videos from the last 15 days can.",
                "job_not_editable",
            )
        return job

    def list_scenes(self, user_id: str, job_id: str) -> YouTubeScenesOut:
        """The scenes of an editable video (D-106)."""
        job = self._editable_job(user_id, job_id)
        plan = job.get("plan_json") or {}
        return YouTubeScenesOut(
            scenes=[
                YouTubeSceneOut(
                    **s, picture_url=f"/api/v1/youtube/jobs/{job_id}/scenes/{s['index']}/picture"
                )
                for s in scenes_from_plan(plan)
            ],
            has_narration=bool(str(plan.get("narration") or "").strip()),
        )

    def scene_picture(self, user_id: str, job_id: str, index: int) -> Path:
        """The still picture of one scene of an editable video (D-106 edit page): a frame from
        the middle of the scene, made once and saved next to the video."""
        job = self._editable_job(user_id, job_id)
        scenes = scenes_from_plan(job.get("plan_json"))
        if not 1 <= index <= len(scenes):
            raise ApiError(404, "That scene does not exist in this video.", "scene_not_found")
        out = self.job_dir(job_id) / "scene-pictures" / f"{index}.jpg"
        if out.is_file():
            return out
        source: str | None = None
        if job.get("output_key") and self.storage is not None:
            source = self.storage.url(job["output_key"])
        elif job.get("output_file"):
            local = self.job_dir(job_id) / job["output_file"]
            source = str(local) if local.is_file() else None
        scene = scenes[index - 1]
        middle = (scene["start_seconds"] + scene["end_seconds"]) / 2
        if source is None or not scene_pictures.make_scene_picture(source, middle, out):
            raise ApiError(
                404, "The picture of this scene is not available.", "scene_picture_unavailable"
            )
        return out

    def edit_job(self, user_id: str, job_id: str, payload: EditYouTubeJobIn) -> dict[str, Any]:
        """Queue a free edit of a finished video (D-106). The original stays as it is."""
        job = self._editable_job(user_id, job_id)
        if self.settings.youtube_in_process_worker:
            raise ApiError(
                409,
                "Editing videos isn't available on this server yet.",
                "edit_unavailable",
            )
        plan = job.get("plan_json") or {}
        edit_request = validate_edit(
            scenes_from_plan(plan),
            payload,
            has_narration=bool(str(plan.get("narration") or "").strip()),
        )
        try:
            return self.store.create_edit(
                job_id=uuid.uuid4().hex, original=job, user_id=user_id, edit_request=edit_request
            )
        except YouTubeJobConflict as exc:
            raise ApiError(409, str(exc), "edit_in_progress") from None

    def to_out(
        self,
        job: dict[str, Any],
        *,
        full_progress: bool = False,
        tasks: list[dict[str, Any]] | None = None,
    ) -> YouTubeJobOut:
        prompt, long_video = job["prompt"], None
        if job["kind"] == LONG:
            long_video = summary_out(job, self.long.tasks(job["id"]) if tasks is None else tasks)
            # The script can be thousands of characters; the title or its beginning is enough.
            prompt = str((job.get("plan_json") or {}).get("title") or "").strip() or (
                prompt if len(prompt) <= 160 else prompt[:160].rstrip() + "…"
            )
        video_url: str | None = None
        if job["status"] == COMPLETED:
            if job.get("output_key") and self.storage is not None:
                video_url = self.storage.url(job["output_key"])
            elif job.get("output_file"):
                video_url = f"/api/v1/youtube/jobs/{job['id']}/video"
        steps = progress_steps(job.get("progress"))
        return YouTubeJobOut(
            id=job["id"],
            status=job["status"],
            tier=job["tier"],
            pipeline=job["pipeline"],
            mode=job.get("mode") or "standard",
            language=job["language"],
            prompt=prompt,
            long_video=long_video,
            target_duration_seconds=job["target_duration_seconds"],
            credits_held=job["credits_held"],
            credits_captured=job["credits_captured"],
            queue_position=self.store.queue_position(job),
            video_url=video_url,
            error=job.get("error"),
            needs_review=bool(job.get("needs_review", False)),
            progress_latest=steps[-1] if steps else None,
            progress_started_at=steps[0].at if steps else None,
            progress=steps if full_progress else None,
            archived_at=job.get("archived_at"),
            edited_from_id=job.get("edited_from_id"),
            editable=is_editable(job),
            created_at=job["created_at"],
            updated_at=job["updated_at"],
        )

    def recover_expired_leases(self) -> int:
        """Take back single videos and long-video tasks whose worker died, and end long videos
        that waited too long for a failed segment. Returns how many leases were taken back."""
        recovered = self.long.recover_expired_tasks(self._release_step_for)
        self._remove_parts(
            self.long.expire_waiting_groups(
                self.settings.youtube_long_wait_hours, self._release_step_for
            )
        )
        return recovered + self.store.recover_expired_leases(
            capture_step_for=lambda job: (
                lambda conn: ledger.youtube_capture(conn, job["user_id"], job["id"], attempt=1)
            ),
            release_step_for=lambda job: (
                lambda conn: ledger.youtube_release(conn, job["user_id"], job["id"], attempt=1)
            ),
        )

    async def process_one_queued(self) -> bool:
        """Claim and execute a single queued job (used in dev/test in-process mode)."""
        job = self.store.claim_next_queued(self._worker_id, self.settings.youtube_lease_seconds)
        if job is None:
            return False
        await self._execute_claimed(job)
        return True

    async def _execute_claimed(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        # Each attempt works in its own folder and has its own S3 key; the attempt that completes
        # the job moves its files up to the job's folder.
        attempt = f"attempt-{job['attempts']}"
        work_dir = self.job_dir(job_id) / attempt
        work_dir.mkdir(parents=True, exist_ok=True)
        paid_started = False
        started = time.monotonic()
        tag = f"youtube {job_id}"
        log.info(
            "%s | [1/5] planning scenes: %s, %s, %s, %ss",
            tag,
            job["pipeline"],
            job["tier"],
            job["language"],
            job["target_duration_seconds"],
        )

        def advance(from_status: str, to_status: str, **fields: Any) -> None:
            if not self.store.transition(job_id, from_status, to_status, owner=job, **fields):
                raise _JobTakenOver

        def deliver(conn: Connection) -> None:
            ledger.youtube_capture(conn, job["user_id"], job_id, attempt=1)
            # Last, while the job row is locked: an error undoes the completion and the charge.
            _publish(work_dir, self.job_dir(job_id))

        try:
            # OpenMontage mode always needs Claude: no offline planner, no template (D-092).
            # Only YT_WORKER_MODE=mock (tests, local slideshow) plans without Claude.
            use_llm = None
            if self.settings.youtube_worker_mode != "mock":
                if not is_live_claude_client(self.script_client):
                    raise AtelierError(
                        "Claude is off (AVATAR_CLAUDE_MODE=mock or the Claude CLI was not "
                        "found), so this video cannot be planned or animated"
                    )
                use_llm = self.script_client
            plan = await build_youtube_plan(
                prompt=job["prompt"],
                language=job["language"],
                pipeline=job["pipeline"],
                tier=job["tier"],
                target_duration_seconds=job["target_duration_seconds"],
                llm_client=use_llm,
                model=self.settings.youtube_planner_model,
            )
            plan_cost_usd = float(plan.get("_llm_cost_usd") or 0.0)
            advance(PLANNING, ASSETS_READY, plan_json=plan)
            log.info(
                "%s | [2/5] voiceover: %d scenes planned (%s)",
                tag,
                len(plan.get("scenes") or []),
                "Claude" if use_llm is not None else "offline planner",
            )

            # Prepare voiceover via existing Frameforge Voice Adapter (silent WAV in local mock).
            narration = str(plan.get("narration") or job["prompt"]).strip()
            target_dur = float(job.get("target_duration_seconds") or 15.0)
            audio_path, tts_cost_usd = await self._prepare_voiceover(
                narration, job["language"], work_dir, target_dur
            )
            audio_dur = await asyncio.to_thread(media_duration_seconds, audio_path)
            scenes = scale_scenes_to_audio(list(plan.get("scenes") or []), audio_dur)
            advance(ASSETS_READY, RENDERING)
            log.info("%s | [3/5] rendering: %.1fs of audio", tag, audio_dur)

            paid_started = job["tier"] == "premium"
            if (
                self.settings.youtube_worker_mode != "mock"
                and self.settings.youtube_render_runtime == "hyperframes"
            ):
                result = await self._author_and_render(
                    job=job,
                    plan=plan,
                    scenes=scenes,
                    work_dir=work_dir,
                    audio_path=audio_path,
                    audio_duration=audio_dur,
                    llm_client=use_llm,
                    base_cost_usd=plan_cost_usd + tts_cost_usd,
                    tag=tag,
                )
            else:
                result = await asyncio.to_thread(
                    self._render_local,
                    job,
                    {**plan, "scenes": scenes},
                    work_dir,
                    audio_path,
                    base_cost_usd=plan_cost_usd + tts_cost_usd,
                )

            advance(RENDERING, UPLOADING)
            log.info("%s | [4/5] saving the video", tag)
            storage_fields: dict[str, Any] = {
                "actual_cost_usd": Decimal(str(round(result.actual_cost_usd, 4))),
                "credits_captured": True,
                "worker_id": None,
                "lease_expires_at": None,
            }
            if self.storage is not None:
                prefix = self.settings.s3_prefix
                name = f"youtube/{job_id}/{attempt}/final.mp4"
                key = f"{prefix}/{name}" if prefix else name
                await asyncio.to_thread(self.storage.put, result.output_path, key)
                storage_fields["output_key"] = key
            else:
                storage_fields["output_file"] = result.output_path.name

            try:
                advance(UPLOADING, COMPLETED, ledger_step=deliver, **storage_fields)
            except _JobTakenOver:
                if self.storage is not None:  # this attempt's own upload, which nothing uses
                    await asyncio.to_thread(self.storage.delete, storage_fields["output_key"])
                raise
            log.info(
                "%s | [5/5] completed in %.0fs, cost $%.4f",
                tag,
                time.monotonic() - started,
                result.actual_cost_usd,
            )
        except _JobTakenOver:
            log.warning("%s | %s no longer holds this job; nothing was changed", tag, attempt)
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception as exc:
            log.exception("%s | FAILED after %.0fs: %s", tag, time.monotonic() - started, exc)
            if paid_started:
                failed = self.store.transition(
                    job_id,
                    (PLANNING, ASSETS_READY, RENDERING, UPLOADING),
                    FAILED,
                    owner=job,
                    ledger_step=lambda conn: ledger.youtube_capture(
                        conn, job["user_id"], job_id, attempt=1
                    ),
                    credits_captured=True,
                    needs_review=True,
                    worker_id=None,
                    lease_expires_at=None,
                    error=(
                        "A paid media step was interrupted or failed; not retried to avoid a "
                        "double charge. Flagged for staff review."
                    ),
                )
            else:
                failed = self.store.transition(
                    job_id,
                    (PLANNING, ASSETS_READY, RENDERING, UPLOADING),
                    FAILED,
                    owner=job,
                    ledger_step=lambda conn: ledger.youtube_release(
                        conn, job["user_id"], job_id, attempt=1
                    ),
                    worker_id=None,
                    lease_expires_at=None,
                    # The reason is in the FAILED log line above; customers never see raw
                    # render or provider output (customer-protection rule 3).
                    error=_RENDER_FAILED_MESSAGE,
                )
            if not failed:  # completed already, or another attempt has the job
                shutil.rmtree(work_dir, ignore_errors=True)

    async def _prepare_voiceover(
        self, narration: str, language: str, work_dir: Path, duration_seconds: float
    ) -> tuple[Path, float]:
        if self.settings.provider != "mock":
            clipped = narration[:800]
            speech = await self.provider.synthesize_speech(clipped, language)
            audio_path = work_dir / f"voiceover.{speech.extension}"
            audio_path.write_bytes(speech.data)
            per_char = 0.00005 if language in self.settings.gemini_voices else 0.00002
            return audio_path, round(len(clipped) * per_char, 5)
        wav_path = work_dir / "voiceover.wav"
        await asyncio.to_thread(write_silent_wav, wav_path, duration_seconds)
        return wav_path, 0.0

    def _run_openmontage_compose(
        self, work_dir: Path, payload: dict[str, Any], output_path: Path
    ) -> None:
        repo_dir = self.settings.openmontage_repo_dir
        if not repo_dir.is_dir():
            raise RuntimeError(f"OpenMontage repository not found at {repo_dir}")
        payload_path = work_dir / "compose_inputs.json"
        payload_path.write_text(json.dumps(payload), encoding="utf-8")
        venv_py = repo_dir / ".venv" / "bin" / "python"
        py_bin = str(venv_py) if venv_py.is_file() else (shutil.which("python3") or "python3")
        script = (
            "import json, sys; from pathlib import Path; "
            "from tools.video.video_compose import VideoCompose; "
            "p = json.loads(Path(sys.argv[1]).read_text()); "
            "r = VideoCompose().execute({'operation':'render', **p}); "
            "c = (((r.data or {}).get('steps') or {}).get('check') or {}).get('report'); "
            "r.success or c is None or "
            "Path(sys.argv[1]).with_name('check_report.json').write_text(json.dumps(c)); "
            "raise SystemExit(0 if r.success else (r.error or 'compose failed'))"
        )
        # Streamed live to the terminal (D-091); the output is still returned for the error text.
        proc = run_live(
            [py_bin, "-c", script, str(payload_path)],
            label=f"youtube {work_dir.parent.name} {work_dir.name} | openmontage",
            logger=log,
            cwd=repo_dir,
            env=with_node22_path({**os.environ, "PYTHONPATH": str(repo_dir)}),
            timeout_seconds=900,
            heartbeat_seconds=15,
        )
        if proc.returncode != 0 or not output_path.is_file():
            problems = _check_problems_from_file(work_dir / "check_report.json")
            if problems:
                raise RenderCheckFailed(problems)
            raise RuntimeError(f"OpenMontage render failed: {(proc.stderr or proc.stdout)[-800:]}")

    async def _author_and_render(
        self,
        *,
        job: dict[str, Any],
        plan: dict[str, Any],
        scenes: list[dict[str, Any]],
        work_dir: Path,
        audio_path: Path,
        audio_duration: float,
        llm_client: Any,
        base_cost_usd: float,
        tag: str,
    ) -> RenderResult:
        """Claude authors the character animation; a page the HyperFrames quality check rejects
        goes back to Claude once with the findings. No template fallback (D-092)."""
        output_path = work_dir / "final.mp4"
        llm_cost = 0.0
        repair: tuple[str, list[str]] | None = None
        for render_try in (1, 2):
            log.info(
                "%s | animation: Claude is %s the character animation",
                tag,
                "writing" if repair is None else "fixing",
            )
            atelier = await generate_atelier_workspace(
                job=job,
                plan=plan,
                scenes=scenes,
                audio_path=audio_path,
                audio_duration=audio_duration,
                work_dir=work_dir,
                llm_client=llm_client,
                model=self.settings.script_draft_model,
                repair=repair,
                max_attempts=2 if repair is None else 1,
            )
            llm_cost += atelier.llm_cost_usd
            payload = build_openmontage_atelier_payload(
                job_id=job["id"],
                pipeline=job["pipeline"],
                workspace_dir=atelier.workspace_dir,
                cuts=atelier.cuts,
                assets=atelier.assets,
                audio_path=audio_path,
                output_path=output_path,
            )
            try:
                await asyncio.to_thread(
                    self._run_openmontage_compose, work_dir, payload, output_path
                )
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
                continue
            return RenderResult(
                output_path=output_path,
                actual_cost_usd=round(base_cost_usd + llm_cost, 4),
                paid_step_attempted=(job["tier"] == "premium"),
            )
        raise AssertionError("unreachable")  # pragma: no cover

    def _render_local(
        self,
        job: dict[str, Any],
        plan: dict[str, Any],
        work_dir: Path,
        audio_path: Path,
        *,
        base_cost_usd: float = 0.0,
    ) -> RenderResult:
        output_path = work_dir / "final.mp4"
        cards = render_scene_cards(job=job, plan=plan, work_dir=work_dir)
        if self.settings.youtube_worker_mode == "mock":
            encode_scene_slideshow_mp4(cards=cards, audio_path=audio_path, output_path=output_path)
            return RenderResult(output_path=output_path, actual_cost_usd=round(base_cost_usd, 4))

        payload = build_openmontage_compose_payload(
            job=job,
            plan=plan,
            cards=cards,
            work_dir=work_dir,
            audio_path=audio_path,
            output_path=output_path,
            render_runtime=self.settings.youtube_render_runtime,
        )
        self._run_openmontage_compose(work_dir, payload, output_path)
        return RenderResult(
            output_path=output_path,
            actual_cost_usd=round(base_cost_usd, 4),
            paid_step_attempted=(job["tier"] == "premium"),
        )

    async def run_poller(self) -> None:
        """Background loop recovering expired leases and (in dev) draining queued jobs."""
        while True:
            try:
                self.recover_expired_leases()
                if self.settings.youtube_in_process_worker:
                    async with self._slots:
                        await self.process_one_queued()
            except Exception:
                log.exception("youtube poller tick failed")
            await asyncio.sleep(self.settings.poll_interval_seconds)
