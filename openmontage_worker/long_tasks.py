"""The worker's side of long videos (D-111): claiming, doing and finishing `youtube_tasks`.

    plan task     script -> manifest and the voice of every segment -> segment tasks
    segment task  manifest + voice -> one page -> one silent video file (any worker, any order)
    merge task    all segment files -> one video on the parent job -> the parent's credits taken

A claim is the worker id and the attempt number, as for single videos (D-108): a worker that lost
its task changes nothing. Tasks never touch the wallet; only the end of the parent does, once.
Lock order: the parent row first, then its tasks.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, text

from .atelier import media_duration_seconds, prepare_voiceover_sync
from .claude_cli import STOP_CALLS, ClaudeLimitError
from .config import WorkerSettings
from .live_process import ProcessStopped
from .long_merge import (
    MergeError,
    Part,
    SegmentsUnusable,
    ffmpeg,
    file_sha256,
    finish_segment,
    fit_voice,
    merge,
)
from .long_story import (
    build_manifest,
    frames_for,
    offline_plan,
    page_length_check,
    plan_story,
    segment_brief,
    set_timing,
)
from .runner import author_and_render_page

log = logging.getLogger("openmontage_worker")

_HELD = "id = :task_id AND worker_id = :worker_id AND attempts = :attempt AND status = 'running'"

SEGMENT_ERROR = "We could not make this part of the video."
GROUP_ERROR = "We could not make this video. Your credits were returned. Please try again."

# (connection, parent job, "capture" or "release"): settles the parent's hold once.
Settle = Callable[[Connection, dict[str, Any], str], None]
# (parent job, file, folder name): puts the video where customers get it; (file, S3 key).
Store = Callable[[dict[str, Any], Path, str], tuple[str | None, str | None]]


# A long limit is asked about again after this time: the owner may have got more usage.
_LONGEST_PAUSE = timedelta(hours=1)

# How soon a worker notices that the customer cancelled its video, and stops Claude.
_HEARTBEAT_SECONDS = 10.0


class ClaudePause:
    """Claude's usage limit holds for every worker of this process, so one refusal pauses that
    kind of task for them all (D-114). Plans and segments use different models with limits of
    their own (D-115), so each kind is paused alone; merges need no Claude and are never paused."""

    def __init__(self) -> None:
        self.until: dict[str, datetime] = {}

    def start(self, kind: str, resets_at: datetime) -> datetime:
        now = _now()
        # A minute after the reset, and never at once: the clocks can differ.
        until = min(max(resets_at, now) + timedelta(minutes=1), now + _LONGEST_PAUSE)
        self.until[kind] = until
        return until

    def kinds(self) -> list[str]:
        now = _now()
        return [kind for kind in ("plan", "segment") if now < self.until.get(kind, now)]


CLAUDE_PAUSE = ClaudePause()


class TaskLost(Exception):
    """This claim no longer holds the task: its lease was taken over, or the video was ended."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class LongVideoTasks:
    def __init__(
        self,
        engine: Engine,
        settings: WorkerSettings,
        worker_id: str,
        *,
        settle: Settle,
        store: Store,
        discard: Callable[[str | None], None],
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.worker_id = worker_id
        self._settle = settle
        self._store = store
        self._discard = discard

    # ---- the queue ----------------------------------------------------------------------------

    def claim_next(self) -> dict[str, Any] | None:
        """Take the oldest queued task. Two workers never get the same one, and none waits."""
        now = _now()
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                        WITH next_task AS (
                            SELECT id FROM youtube_tasks
                            WHERE status = 'queued' AND kind <> ALL(CAST(:paused AS text[]))
                            ORDER BY created_at, segment_index, id
                            LIMIT 1
                            FOR UPDATE SKIP LOCKED
                        )
                        UPDATE youtube_tasks t
                        SET status = 'running', worker_id = :worker_id, attempts = t.attempts + 1,
                            lease_expires_at = :lease_until, started_at = :now, updated_at = :now
                        FROM next_task WHERE t.id = next_task.id
                        RETURNING t.*
                        """
                    ),
                    {
                        "worker_id": self.worker_id,
                        "paused": CLAUDE_PAUSE.kinds(),
                        "now": now,
                        "lease_until": now + timedelta(seconds=self.settings.lease_seconds),
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def _held(self, task: dict[str, Any]) -> dict[str, Any]:
        return {"task_id": task["id"], "worker_id": self.worker_id, "attempt": task["attempts"]}

    def renew_lease(self, task: dict[str, Any]) -> bool:
        now = _now()
        with self.engine.begin() as conn:
            done = conn.execute(
                text(
                    f"UPDATE youtube_tasks SET lease_expires_at = :until, updated_at = :now "
                    f"WHERE {_HELD}"
                ),
                {
                    "until": now + timedelta(seconds=self.settings.lease_seconds),
                    "now": now,
                    **self._held(task),
                },
            )
        return bool(done.rowcount)

    def _lock_parent(self, conn: Connection, job_id: str) -> dict[str, Any]:
        row = (
            conn.execute(
                text("SELECT * FROM youtube_jobs WHERE id = :id FOR UPDATE"), {"id": job_id}
            )
            .mappings()
            .first()
        )
        if row is None:
            raise TaskLost
        return dict(row)

    def _finish(
        self,
        conn: Connection,
        task: dict[str, Any],
        *,
        output_path: str | None = None,
        checksum: str | None = None,
        result: dict[str, Any] | None = None,
        cost_usd: float = 0.0,
    ) -> None:
        """Mark this claim's task completed, or raise TaskLost."""
        done = conn.execute(
            text(
                f"""
                UPDATE youtube_tasks
                SET status = 'completed', worker_id = NULL, lease_expires_at = NULL,
                    output_path = :output_path, checksum = :checksum,
                    result_json = CAST(:result AS json), cost_usd = cost_usd + :cost,
                    error = NULL, error_detail = NULL, finished_at = :now, updated_at = :now
                WHERE {_HELD}
                """
            ),
            {
                "output_path": output_path,
                "checksum": checksum,
                "result": _json(result) if result is not None else None,
                "cost": round(cost_usd, 4),
                "now": _now(),
                **self._held(task),
            },
        )
        if not done.rowcount:
            raise TaskLost

    def _move_parent(self, conn: Connection, job_id: str, old: tuple[str, ...], new: str) -> bool:
        done = conn.execute(
            text(
                "UPDATE youtube_jobs SET status = :new, updated_at = :now "
                "WHERE id = :id AND status = ANY(:old)"
            ),
            {"new": new, "now": _now(), "id": job_id, "old": list(old)},
        )
        return bool(done.rowcount)

    def _add_task(self, conn: Connection, job_id: str, kind: str, index: int | None = None) -> None:
        conn.execute(
            text(
                "INSERT INTO youtube_tasks (id, job_id, kind, segment_index, created_at, "
                "updated_at) VALUES (:id, :job_id, :kind, :index, :now, :now)"
            ),
            {
                "id": uuid.uuid4().hex,
                "job_id": job_id,
                "kind": kind,
                "index": index,
                "now": _now(),
            },
        )

    # ---- one task -----------------------------------------------------------------------------

    def run_once(self) -> bool:
        """Claim and do one task. False when none is waiting."""
        task = self.claim_next()
        if task is None:
            return False
        tag = f"youtube {task['job_id']} | {task['kind']}"
        if task["segment_index"]:
            tag += f" {task['segment_index']}"
        done, lost = threading.Event(), threading.Event()

        def heartbeat() -> None:
            while not done.wait(_HEARTBEAT_SECONDS):
                try:
                    if not self.renew_lease(task):
                        log.warning("%s | this attempt no longer holds the task", tag)
                        lost.set()
                        return
                except Exception:
                    log.exception("%s | could not renew the lease", tag)

        beat = threading.Thread(target=heartbeat, daemon=True)
        beat.start()
        started = time.monotonic()
        folder = self._folder(task)
        log.info("%s | attempt %d started", tag, task["attempts"])
        spent: list[float] = []
        stop = STOP_CALLS.set(lost)
        try:
            with self.engine.connect() as conn:
                row = conn.execute(
                    text("SELECT * FROM youtube_jobs WHERE id = :id"), {"id": task["job_id"]}
                )
                job = dict(row.mappings().one())
            # A folder of this name can only be left from an attempt that was never recorded.
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            step = {"plan": self._plan, "segment": self._segment, "merge": self._merge}
            step[task["kind"]](task, job, folder, spent)
            log.info("%s | completed in %.0fs", tag, time.monotonic() - started)
        except (TaskLost, ProcessStopped):
            log.warning("%s | attempt %d is no longer needed", tag, task["attempts"])
            shutil.rmtree(folder, ignore_errors=True)
        except SegmentsUnusable as exc:
            log.warning("%s | sending segments back: %s", tag, exc)
            shutil.rmtree(folder, ignore_errors=True)
            self._send_back(task, exc.reasons)
        except ClaudeLimitError as exc:
            until = CLAUDE_PAUSE.start(task["kind"], exc.resets_at)
            log.warning(
                "%s | PAUSED, not failed: %s The limit resets at %s; next try at %s",
                tag,
                exc,
                exc.resets_at.astimezone().strftime("%Y-%m-%d %H:%M"),
                until.astimezone().strftime("%Y-%m-%d %H:%M"),
            )
            shutil.rmtree(folder, ignore_errors=True)
            self._put_back(task, exc, sum(spent))
        except Exception as exc:
            log.exception("%s | FAILED after %.0fs: %s", tag, time.monotonic() - started, exc)
            shutil.rmtree(folder, ignore_errors=True)
            self._fail(task, exc, sum(spent))
        finally:
            STOP_CALLS.reset(stop)
            done.set()
            beat.join(timeout=2)
        return True

    def _job_dir(self, job_id: str) -> Path:
        return self.settings.youtube_dir / job_id

    def _folder(self, task: dict[str, Any]) -> Path:
        """Every attempt writes in its own folder, so a late worker never touches a good file."""
        part = f"segments/{task['segment_index']:03d}" if task["segment_index"] else task["kind"]
        return self._job_dir(task["job_id"]) / part / f"attempt-{task['attempts']}"

    def _plan(
        self, task: dict[str, Any], job: dict[str, Any], folder: Path, spent: list[float]
    ) -> None:
        with self.engine.begin() as conn:
            self._lock_parent(conn, job["id"])
            self._move_parent(conn, job["id"], ("queued",), "planning")
        mock = self.settings.worker_mode == "mock"
        script, language = str(job["prompt"]), str(job["language"])
        manifest = job.get("plan_json")  # a former attempt's plan, already paid for
        if not manifest:
            if mock:
                manifest = build_manifest(script, language, offline_plan(script), planner="offline")
            else:
                manifest, cost = plan_story(
                    script=script,
                    language=language,
                    pipeline=str(job["pipeline"]),
                    claude_cli=self.settings.claude_cli,
                    model=self.settings.claude_planner_model,
                    timeout_seconds=self.settings.claude_atelier_timeout_seconds,
                )
                spent.append(cost)
            self._save_plan(task, manifest)

        # The voices come first: their lengths fix every segment's frames before any is rendered.
        voices = folder / "voice"
        frame_counts, checksums = [], []
        for segment in manifest["segments"]:
            index = segment["index"]
            if mock:
                raw = _test_tone(voices / "raw" / f"{index:03d}.wav", index)
            else:
                raw, cost = prepare_voiceover_sync(
                    narration=segment["narration"],
                    language=language,
                    work_dir=voices / "raw" / f"{index:03d}",
                    duration_seconds=len(segment["narration"]) / 14,
                    fal_key=self.settings.fal_key,
                    voice_preference=self.settings.voice,
                    voice_engine=self.settings.voice_engine,
                    mithi_model_dir=self.settings.mithi_model_dir,
                    mithi_threads=self.settings.mithi_threads,
                )
                spent.append(cost)
            seconds = media_duration_seconds(raw)
            if seconds <= 0:
                raise RuntimeError(f"the voice of segment {index} has no length")
            count = frames_for(seconds)
            voice = fit_voice(raw, voices / f"{index:03d}.wav", count, manifest["fps"])
            frame_counts.append(count)
            checksums.append(file_sha256(voice))
        shutil.rmtree(voices / "raw", ignore_errors=True)
        manifest = set_timing(manifest, frame_counts)

        with self.engine.begin() as conn:
            self._lock_parent(conn, job["id"])
            self._finish(
                conn,
                task,
                output_path=voices.relative_to(self._job_dir(job["id"])).as_posix(),
                checksum=manifest["sha256"],
                result={"voice_sha256": checksums, "total_frames": manifest["total_frames"]},
                cost_usd=sum(spent),
            )
            if not self._move_parent(conn, job["id"], ("queued", "planning"), "rendering"):
                raise TaskLost
            conn.execute(
                text("UPDATE youtube_jobs SET plan_json = CAST(:plan AS json) WHERE id = :id"),
                {"plan": _json(manifest), "id": job["id"]},
            )
            for segment in manifest["segments"]:
                self._add_task(conn, job["id"], "segment", segment["index"])

    def _save_plan(self, task: dict[str, Any], manifest: dict[str, Any]) -> None:
        """Keep Claude's plan at once, so that a failed voice never pays for it again."""
        with self.engine.begin() as conn:
            self._lock_parent(conn, task["job_id"])
            if not conn.execute(
                text(f"SELECT 1 FROM youtube_tasks WHERE {_HELD}"), self._held(task)
            ).first():
                raise TaskLost
            conn.execute(
                text("UPDATE youtube_jobs SET plan_json = CAST(:plan AS json) WHERE id = :id"),
                {"plan": _json(manifest), "id": task["job_id"]},
            )

    def _voice(self, job_id: str, index: int) -> Path:
        """The voice the plan task made for a segment, unchanged."""
        with self.engine.connect() as conn:
            plan = conn.execute(
                text(
                    "SELECT output_path, result_json FROM youtube_tasks WHERE job_id = :id "
                    "AND kind = 'plan' AND status = 'completed'"
                ),
                {"id": job_id},
            ).first()
        if plan is None:
            raise TaskLost
        voice = self._job_dir(job_id) / plan.output_path / f"{index:03d}.wav"
        if not voice.is_file() or file_sha256(voice) != plan.result_json["voice_sha256"][index - 1]:
            raise MergeError(f"the voice file of segment {index} is missing or damaged")
        return voice

    def _segment(
        self, task: dict[str, Any], job: dict[str, Any], folder: Path, spent: list[float]
    ) -> None:
        manifest, index = job["plan_json"], int(task["segment_index"])
        segment, fps = manifest["segments"][index - 1], manifest["fps"]
        voice = self._voice(job["id"], index)
        rendered = folder / "rendered.mp4"
        seconds = segment["frame_count"] / fps
        if self.settings.worker_mode == "mock":
            _test_picture(rendered, segment["start_frame"], segment["frame_count"], fps)
        else:
            _, render_cost = author_and_render_page(
                job={
                    **job,
                    "prompt": segment_brief(manifest, index),
                    # The same style references for every segment.
                    "reference_prompt": f"{manifest['title']} {manifest['art_direction']}",
                },
                plan=segment,
                scenes=segment["scenes"],
                audio_path=voice,
                audio_duration=seconds,
                work_dir=folder,
                output_path=rendered,
                settings=self.settings,
                tag=f"youtube {job['id']} segment {index}",
                page_check=page_length_check(seconds),
                extra_env=self.settings.segment_render_env,
                costs=spent,
            )
            spent.append(render_cost)
        final = folder / "segment.mp4"
        measured = finish_segment(rendered, final, segment["frame_count"], fps)
        _keep_only(folder, final.name)

        with self.engine.begin() as conn:
            self._lock_parent(conn, job["id"])
            self._finish(
                conn,
                task,
                output_path=final.relative_to(self._job_dir(job["id"])).as_posix(),
                checksum=file_sha256(final),
                result=measured,
                cost_usd=sum(spent),
            )
            missing = conn.execute(
                text(
                    "SELECT count(*) FROM youtube_tasks WHERE job_id = :id AND kind = 'segment' "
                    "AND status <> 'completed'"
                ),
                {"id": job["id"]},
            ).scalar_one()
            # The parent is locked, so exactly one segment is the last one.
            if not missing:
                if not self._move_parent(conn, job["id"], ("rendering",), "uploading"):
                    raise TaskLost
                self._add_task(conn, job["id"], "merge")

    def _merge(
        self, task: dict[str, Any], job: dict[str, Any], folder: Path, spent: list[float]
    ) -> None:
        del spent  # joining is free
        manifest, job_dir = job["plan_json"], self._job_dir(job["id"])
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT segment_index, status, output_path, checksum, result_json "
                    "FROM youtube_tasks WHERE job_id = :id AND kind = 'segment' "
                    "ORDER BY segment_index"
                ),
                {"id": job["id"]},
            ).all()
        if any(r.status != "completed" for r in rows) or len(rows) != len(manifest["segments"]):
            raise TaskLost
        parts = [
            Part(
                index=r.segment_index,
                video=job_dir / r.output_path,
                checksum=r.checksum,
                frame_count=manifest["segments"][r.segment_index - 1]["frame_count"],
                format=r.result_json["format"],
                frames_sha256=r.result_json["frames_sha256"],
                voice=self._voice(job["id"], r.segment_index),
            )
            for r in rows
        ]
        final, report = merge(parts, folder, manifest["fps"])
        checksum = file_sha256(final)
        if not self.renew_lease(task):
            raise TaskLost
        output_file, output_key = self._store(job, final, f"merge-{task['attempts']}")
        try:
            with self.engine.begin() as conn:
                parent = self._lock_parent(conn, job["id"])
                self._finish(
                    conn,
                    task,
                    output_path=output_key or output_file,
                    checksum=checksum,
                    result=report,
                )
                if not self._move_parent(conn, job["id"], ("uploading",), "completed"):
                    raise TaskLost
                conn.execute(
                    text(
                        """
                        UPDATE youtube_jobs
                        SET output_file = :file, output_key = :key, credits_captured = true,
                            error = NULL,
                            actual_cost_usd = (SELECT sum(cost_usd) FROM youtube_tasks
                                               WHERE job_id = :id)
                        WHERE id = :id
                        """
                    ),
                    {"file": output_file, "key": output_key, "id": job["id"]},
                )
                self._settle(conn, parent, "capture")
                if output_file:
                    # Last, while the row is locked: an error here undoes the end and the charge.
                    final.replace(job_dir / output_file)
        except BaseException:
            self._discard(output_key)
            raise
        # The parts are not needed any more. A leftover is only disk.
        if output_file:
            _keep_only(job_dir, output_file)
        else:
            shutil.rmtree(job_dir, ignore_errors=True)

    # ---- when it goes wrong -------------------------------------------------------------------

    def _put_back(self, task: dict[str, Any], exc: Exception, cost_usd: float) -> None:
        """Queue the task again without using one of its tries. A video without a plan is waiting
        again, so the customer can cancel it."""
        with self.engine.begin() as conn:
            self._lock_parent(conn, task["job_id"])
            done = conn.execute(
                text(
                    f"""
                    UPDATE youtube_tasks
                    SET status = 'queued', worker_id = NULL, lease_expires_at = NULL,
                        attempts = attempts - 1, error_detail = :detail,
                        cost_usd = cost_usd + :cost, updated_at = :now
                    WHERE {_HELD}
                    """
                ),
                {
                    "detail": f"{type(exc).__name__}: {exc}"[:1000],
                    "cost": round(cost_usd, 4),
                    "now": _now(),
                    **self._held(task),
                },
            )
            if done.rowcount and task["kind"] == "plan":
                self._move_parent(conn, task["job_id"], ("planning",), "queued")

    def _fail(self, task: dict[str, Any], exc: Exception, cost_usd: float) -> None:
        """Queue the task again, or, after its last try, fail it. A segment that failed for good
        waits for the customer and stops no other segment; without a plan or a merge there is no
        video, so the parent fails and its credits go back."""
        again = task["attempts"] < task["max_attempts"]
        now = _now()
        with self.engine.begin() as conn:
            parent = self._lock_parent(conn, task["job_id"])
            done = conn.execute(
                text(
                    f"""
                    UPDATE youtube_tasks
                    SET status = :status, worker_id = NULL, lease_expires_at = NULL,
                        error = :error, error_detail = :detail, cost_usd = cost_usd + :cost,
                        finished_at = :finished, updated_at = :now
                    WHERE {_HELD}
                    """
                ),
                {
                    "status": "queued" if again else "failed",
                    "error": None if again else SEGMENT_ERROR,
                    "detail": f"{type(exc).__name__}: {exc}"[:1000],
                    "cost": round(cost_usd, 4),
                    "finished": None if again else now,
                    "now": now,
                    **self._held(task),
                },
            )
            if not done.rowcount or again or task["kind"] == "segment":
                return
            if not self._move_parent(
                conn, task["job_id"], ("queued", "planning", "rendering", "uploading"), "failed"
            ):
                return
            conn.execute(
                text("UPDATE youtube_jobs SET error = :error WHERE id = :id"),
                {"error": GROUP_ERROR, "id": task["job_id"]},
            )
            self._settle(conn, parent, "release")
        shutil.rmtree(self._job_dir(task["job_id"]), ignore_errors=True)

    def _send_back(self, task: dict[str, Any], reasons: dict[int, str]) -> None:
        """The merge found segments it cannot use: only these are made again, and the merge comes
        back when they are ready."""
        now = _now()
        with self.engine.begin() as conn:
            self._lock_parent(conn, task["job_id"])
            gone = conn.execute(text(f"DELETE FROM youtube_tasks WHERE {_HELD}"), self._held(task))
            if not gone.rowcount:
                return
            self._move_parent(conn, task["job_id"], ("uploading",), "rendering")
            for index, reason in reasons.items():
                conn.execute(
                    text(
                        """
                        UPDATE youtube_tasks
                        SET status = CASE WHEN attempts < max_attempts THEN 'queued'
                                          ELSE 'failed' END,
                            error = CASE WHEN attempts < max_attempts THEN NULL ELSE :error END,
                            finished_at = CASE WHEN attempts < max_attempts THEN NULL
                                               ELSE CAST(:now AS timestamptz) END,
                            error_detail = :detail, output_path = NULL, checksum = NULL,
                            result_json = NULL, updated_at = :now
                        WHERE job_id = :id AND kind = 'segment' AND segment_index = :index
                        """
                    ),
                    {
                        "error": SEGMENT_ERROR,
                        "detail": f"merge: {reason}"[:1000],
                        "now": now,
                        "id": task["job_id"],
                        "index": index,
                    },
                )


def _keep_only(folder: Path, name: str) -> None:
    for child in folder.iterdir():
        if child.name == name:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not delete %s", child)


# ---- mock mode: small, free and always the same --------------------------------------------------


def _test_tone(target: Path, index: int) -> Path:
    """Two seconds or a little more, with another pitch for every segment."""
    target.parent.mkdir(parents=True, exist_ok=True)
    seconds = 2 + 0.07 * (index % 5)
    ffmpeg(
        ["-f", "lavfi", "-i", f"sine=frequency={200 + 90 * index}:duration={seconds}"]
        + ["-ar", "24000", "-ac", "1", str(target)]
    )
    return target


def _test_picture(target: Path, start_frame: int, frame_count: int, fps: int) -> None:
    """A test pattern whose every frame of the whole video is different."""
    ffmpeg(
        ["-f", "lavfi", "-i", f"testsrc2=size=640x360:rate={fps}"]
        + ["-vf", f"trim=start_frame={start_frame},setpts=PTS-STARTPTS"]
        + ["-frames:v", str(frame_count), "-c:v", "libx264", "-preset", "ultrafast"]
        + ["-pix_fmt", "yuv420p", "-video_track_timescale", "15360", str(target)]
    )
