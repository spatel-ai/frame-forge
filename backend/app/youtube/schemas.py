"""Pydantic request and response schemas for the YouTube video pipeline."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

YouTubeTier = Literal["standard", "premium"]
YouTubePipeline = Literal["animated-explainer", "documentary-montage", "cinematic"]
# How the video is made (D-098): standard = one Claude call writes the animated page; studio =
# Claude Code runs OpenMontage's full pipeline (agent mode, D-093); cinematic = 3D film-like video,
# not built yet (needs a GPU). Separate from `tier` (premium is charged on failure) and from
# `pipeline` (the requested style).
YouTubeMode = Literal["standard", "studio", "cinematic"]
YouTubeStatus = Literal[
    "queued",
    "planning",
    "assets_ready",
    "rendering",
    "uploading",
    "completed",
    "failed",
    "cancelled",
]


class YouTubeTierOut(BaseModel):
    id: YouTubeTier
    label: str
    description: str
    credits_per_30s: int


class YouTubePipelineOut(BaseModel):
    id: YouTubePipeline
    label: str
    description: str


class YouTubeModeOut(BaseModel):
    id: YouTubeMode
    label: str
    description: str
    available: bool


class LongVideoConfigOut(BaseModel):
    """What the form needs to check a script and show its price before sending it."""

    min_script_chars: int
    max_script_chars: int
    # The price is for the script's estimated speaking time: characters / this, in seconds,
    # rounded up to 30.
    chars_per_second: int


class YouTubeConfigOut(BaseModel):
    enabled: bool
    languages: list[str]
    modes: list[YouTubeModeOut]
    tiers: list[YouTubeTierOut]
    pipelines: list[YouTubePipelineOut]
    min_duration_seconds: int
    max_duration_seconds: int
    render_runtime: str
    min_workers: int
    max_workers: int
    # Long videos (D-111); None while the feature is off.
    long_video: LongVideoConfigOut | None = None


class CreateYouTubeJobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=10, max_length=4000)
    language: str = Field(default="English", min_length=1, max_length=32)
    pipeline: YouTubePipeline = "animated-explainer"
    tier: YouTubeTier = "standard"
    mode: YouTubeMode = "standard"
    target_duration_seconds: int = Field(default=30, ge=15, le=180)

    @field_validator("prompt")
    @classmethod
    def _validate_prompt(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 10 or len(cleaned.split()) < 2:
            raise ValueError(
                "Describe your YouTube video idea in at least 10 characters and 2 words."
            )
        return cleaned

    @field_validator("language")
    @classmethod
    def _strip_language(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class CreateLongVideoIn(BaseModel):
    """A long video from a finished script (D-111). The script is spoken as it is written; its
    length decides the video's. Line breaks are kept: they tell the planner where a part ends."""

    model_config = ConfigDict(extra="forbid")

    script: str = Field(min_length=1, max_length=60_000)
    language: str = Field(default="English", min_length=1, max_length=32)

    @field_validator("script")
    @classmethod
    def _clean_script(cls, value: str) -> str:
        lines = (" ".join(line.split()) for line in value.splitlines())
        return "\n".join(line for line in lines if line)

    @field_validator("language")
    @classmethod
    def _strip_language(cls, value: str) -> str:
        return value.strip()


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


class SceneEditIn(BaseModel):
    """One scene of an edited video (D-106), in its new place. `narration` None keeps the
    scene's words; `instruction` asks for a change to the scene's animation."""

    model_config = ConfigDict(extra="forbid")

    source_index: int = Field(ge=1)
    narration: str | None = Field(default=None, max_length=1000)
    instruction: str | None = Field(default=None, max_length=500)

    @field_validator("narration", "instruction")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class EditYouTubeJobIn(BaseModel):
    """The scenes of the edited video, in their order (a scene cannot be moved); a scene left
    out is removed. `video_instruction` is one change for the whole video (D-106)."""

    model_config = ConfigDict(extra="forbid")

    scenes: list[SceneEditIn] = Field(min_length=1, max_length=40)
    video_instruction: str | None = Field(default=None, max_length=500)

    @field_validator("video_instruction")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class YouTubeSceneOut(BaseModel):
    index: int
    start_seconds: float
    end_seconds: float
    description: str
    narration: str
    # The scene's still picture for the edit page (D-106), served only to the video's owner.
    picture_url: str


class YouTubeScenesOut(BaseModel):
    scenes: list[YouTubeSceneOut]
    # False for a video told without a voice: its narration cannot be edited.
    has_narration: bool


class YouTubeProgressStepOut(BaseModel):
    """One step message for the customer (D-101): a fixed text, never a log line."""

    at: str
    text: str


LongStage = Literal[
    "waiting",
    "planning",
    "rendering",
    "needs_attention",
    "merging",
    "completed",
    "failed",
    "cancelled",
]


class LongVideoSummaryOut(BaseModel):
    """How far a long video is (D-111). `needs_attention`: a segment failed for good and waits
    to be regenerated; the other segments go on."""

    stage: LongStage
    segments_total: int
    segments_completed: int
    segments_failed: int
    progress_percent: int
    can_cancel: bool


class LongSegmentOut(BaseModel):
    index: int
    title: str
    status: Literal["waiting", "rendering", "completed", "failed", "cancelled"]
    attempts: int
    start_seconds: float
    duration_seconds: float
    error: str | None = None
    can_regenerate: bool


class YouTubeJobOut(BaseModel):
    id: str
    status: YouTubeStatus
    tier: YouTubeTier
    pipeline: YouTubePipeline
    mode: YouTubeMode
    language: str
    prompt: str
    target_duration_seconds: int
    credits_held: int
    credits_captured: bool
    queue_position: int | None = None
    video_url: str | None = None
    error: str | None = None
    needs_review: bool = False
    # The newest step message, in every job (D-101).
    progress_latest: YouTubeProgressStepOut | None = None
    # When the worker started on the job, to show how long it has been working.
    progress_started_at: str | None = None
    # Every step, only in the single-job answer (GET /youtube/jobs/{id}).
    progress: list[YouTubeProgressStepOut] | None = None
    # When the customer archived the video; archived videos are never deleted (D-105).
    archived_at: str | None = None
    # Scene-by-scene edits (D-106): the video this one edits, and whether this one can be edited.
    edited_from_id: str | None = None
    editable: bool = False
    # Set for a long video only (D-111): this row is then the group of its segments.
    long_video: LongVideoSummaryOut | None = None
    created_at: str
    updated_at: str


class LongVideoOut(BaseModel):
    """One long video with its segments, in the story's order (empty until it is planned)."""

    job: YouTubeJobOut
    segments: list[LongSegmentOut]


class YouTubeJobListOut(BaseModel):
    items: list[YouTubeJobOut]


class YouTubeQueueStatsOut(BaseModel):
    queued: int
    active: int
    desired_workers: int
    min_workers: int
    max_workers: int


YouTubeScheduleStatus = Literal["active", "completed", "failed"]


class CreateYouTubeScheduleIn(CreateYouTubeJobIn):
    """A YouTube job request plus when to run it (D-089)."""

    run_at: datetime = Field(
        description="When to run, ISO 8601 with a time zone, e.g. 2026-12-18T09:00:00+05:30."
    )
    repeat_every_minutes: int | None = Field(
        default=None,
        ge=15,
        le=60 * 24 * 365,
        description="Repeat interval in minutes (15 or more). Omit for a one-time run.",
    )

    @field_validator("run_at")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Include a time zone, for example 2026-12-18T09:00:00+05:30.")
        return value


class YouTubeScheduleOut(BaseModel):
    id: str
    status: YouTubeScheduleStatus
    prompt: str
    language: str
    pipeline: YouTubePipeline
    tier: YouTubeTier
    mode: YouTubeMode
    target_duration_seconds: int
    next_run_at: str
    repeat_every_minutes: int | None = None
    runs_count: int
    last_run_at: str | None = None
    last_job_id: str | None = None
    last_error: str | None = None
    created_at: str
    updated_at: str


class YouTubeScheduleListOut(BaseModel):
    items: list[YouTubeScheduleOut]
