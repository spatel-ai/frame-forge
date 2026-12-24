"""Configuration for the isolated OpenMontage worker and threshold scaler."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .claude_cli import resolve_claude_cli

# The only Claude model the worker runs (D-090, D-103: Claude Fable 5.2). Keep equal to
# backend app/core/config.py.
CLAUDE_MODEL = "claude-fable-5-2"


# Remotion's WebGL renderers that use a GPU (Remotion 4.0.484; checked in the installed package,
# 2026-12-22). swangle and swiftshader render on the CPU and are not allowed for Cinematic.
GPU_GL_RENDERERS = ("angle", "angle-egl", "egl", "vulkan")


def _int_env(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    value = int(raw)
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


@dataclass(frozen=True)
class WorkerSettings:
    """Environment-driven settings for `openmontage-worker` and `worker-scaler`."""

    database_url: str = field(
        default_factory=lambda: os.getenv(
            "DATABASE_URL", "postgresql+psycopg://avatar:avatar_dev@127.0.0.1:5432/avatar"
        )
    )
    data_dir: Path = field(
        default_factory=lambda: Path(os.getenv("AVATAR_DATA_DIR", "/data")).resolve()
    )
    openmontage_repo_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("OPENMONTAGE_REPO_DIR", "/home/sama/Desktop/OpenMontage")
        ).resolve()
    )
    worker_mode: str = field(
        default_factory=lambda: os.getenv("YT_WORKER_MODE", "mock").strip().lower()
    )
    render_runtime: str = field(
        default_factory=lambda: os.getenv("YT_RENDER_RUNTIME", "hyperframes").strip().lower()
    )
    # One character's PNG poses for Standard videos (R&D, character_images.py); empty = off.
    character_images_dir: Path | None = field(
        default_factory=lambda: (
            Path(folder).resolve()
            if (folder := os.getenv("YT_CHARACTER_IMAGES_DIR", "").strip())
            else None
        )
    )
    min_workers: int = field(default_factory=lambda: _int_env("YT_MIN_WORKERS", 1, minimum=0))
    max_workers: int = field(default_factory=lambda: _int_env("YT_MAX_WORKERS", 3, minimum=1))
    max_concurrent_per_worker: int = field(
        default_factory=lambda: _int_env("YT_MAX_CONCURRENT_PER_WORKER", 1, minimum=1)
    )
    scale_down_idle_seconds: int = field(
        default_factory=lambda: _int_env("YT_SCALE_DOWN_IDLE_SECONDS", 300, minimum=10)
    )
    poll_interval_seconds: float = field(
        default_factory=lambda: float(os.getenv("YT_POLL_INTERVAL_SECONDS", "2.0"))
    )
    lease_seconds: int = field(
        default_factory=lambda: _int_env("YT_LEASE_SECONDS", 180, minimum=30)
    )
    s3_bucket: str = field(default_factory=lambda: os.getenv("AVATAR_S3_BUCKET", "").strip())
    s3_region: str = field(
        default_factory=lambda: os.getenv("AWS_REGION", "ap-south-1").strip() or "ap-south-1"
    )
    s3_prefix: str = field(
        default_factory=lambda: os.getenv("AVATAR_S3_PREFIX", "videos").strip().strip("/")
    )
    cache_max_gb: int = field(
        default_factory=lambda: _int_env("OPENMONTAGE_CACHE_MAX_GB", 20, minimum=1)
    )
    # Remotion's build cache in agent mode (D-097): cleared before a job once it passes this size.
    remotion_cache_max_gb: int = field(
        default_factory=lambda: _int_env("YT_REMOTION_CACHE_MAX_GB", 2, minimum=1)
    )
    # AVATAR_PROVIDER is not read here (D-102): it belongs to the talking-head backend, and the
    # YouTube voice depends only on YT_VOICE_ENGINE.
    fal_key: str = field(default_factory=lambda: os.getenv("FAL_KEY", "").strip(), repr=False)
    voice: str = field(default_factory=lambda: os.getenv("AVATAR_VOICE", "minimax").strip().lower())
    # YouTube narration voice (D-094): "mithi" (free, on this CPU) or "fal" (the fal.ai voices
    # above). Worker-only on purpose: AVATAR_VOICE is shared with the talking-head backend, which
    # keeps its fal.ai voice and refuses any other value.
    voice_engine: str = field(
        default_factory=lambda: os.getenv("YT_VOICE_ENGINE", "mithi").strip().lower()
    )
    mithi_model_dir: Path = field(
        default_factory=lambda: Path(os.getenv("YT_MITHI_MODEL_DIR", "/opt/mithi").strip())
    )
    mithi_threads: int = field(default_factory=lambda: _int_env("YT_MITHI_THREADS", 4, minimum=1))
    # Claude runs through Claude Code's CLI (`claude -p`, D-089). AVATAR_CLAUDE_MODE: "cli" or
    # "mock"; empty means on when the CLI is found (D-092). The CLI reads its own
    # credential from the environment (ANTHROPIC_API_KEY, CLAUDE_CODE_OAUTH_TOKEN, Bedrock, ...).
    claude_mode_setting: str = field(
        default_factory=lambda: os.getenv("AVATAR_CLAUDE_MODE", "").strip().lower()
    )
    claude_cli_path: str = field(
        default_factory=lambda: os.getenv("CLAUDE_CLI_PATH", "claude").strip() or "claude"
    )
    claude_cli_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("CLAUDE_CLI_TIMEOUT_SECONDS", "600"))
    )
    # The Atelier call writes the whole animated page in one answer; on Opus 5.5 it took 1062 s
    # for a 30 s video and exceeded 1200 s for another (2026-12-18), so it gets its own, longer
    # limit (D-095). The planner and other calls keep CLAUDE_CLI_TIMEOUT_SECONDS.
    claude_atelier_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("CLAUDE_ATELIER_TIMEOUT_SECONDS", "2400"))
    )
    # Fixed to Claude Fable 5.2 (owner, 2026-12-23, D-103); not read from the environment.
    claude_model: str = CLAUDE_MODEL
    # Cinematic (D-099, D-100): the WebGL renderer Remotion uses on this worker's GPU. Empty
    # means no GPU, and a Cinematic job fails at once instead of rendering on the CPU (about 400 s
    # a frame).
    render_gl: str = field(default_factory=lambda: os.getenv("YT_RENDER_GL", "").strip().lower())
    # A Cinematic run also builds and renders 3D, so it gets its own, longer limit.
    cinematic_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("YT_CINEMATIC_TIMEOUT_SECONDS", "7200"))
    )
    # One agent run may take long: it plans, designs, builds, renders, reviews and fixes.
    agent_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("YT_AGENT_TIMEOUT_SECONDS", "3600"))
    )
    # The user the agent runs as (through sudo). The worker image sets "agent", a user with no
    # access to /data; empty runs the agent as the worker's own user (a developer machine).
    agent_user: str = field(default_factory=lambda: os.getenv("YT_AGENT_USER", "").strip())

    # Scene-by-scene edits (D-106): how long a finished video keeps its recipe, and the most
    # disk all recipes together may use (the ones that expire first go when it is passed).
    recipe_days: int = field(default_factory=lambda: int(os.getenv("YT_RECIPE_DAYS", "15")))
    recipe_max_gb: float = field(default_factory=lambda: float(os.getenv("YT_RECIPE_MAX_GB", "20")))

    def __post_init__(self) -> None:
        if self.min_workers > self.max_workers:
            raise ValueError("YT_MIN_WORKERS cannot exceed YT_MAX_WORKERS.")
        if self.render_runtime not in ("hyperframes", "ffmpeg", "remotion"):
            raise ValueError(
                "YT_RENDER_RUNTIME must be 'hyperframes', 'ffmpeg', or 'remotion', "
                f"got {self.render_runtime!r}"
            )
        if self.claude_model != CLAUDE_MODEL:
            raise ValueError(f"claude_model must be {CLAUDE_MODEL!r} (D-090, D-103).")
        if self.claude_mode_setting not in ("", "cli", "mock"):
            raise ValueError(
                f"AVATAR_CLAUDE_MODE must be 'cli' or 'mock', got {self.claude_mode_setting!r}"
            )
        if self.agent_timeout_seconds <= 0:
            raise ValueError("YT_AGENT_TIMEOUT_SECONDS must be greater than 0.")
        if self.cinematic_timeout_seconds <= 0:
            raise ValueError("YT_CINEMATIC_TIMEOUT_SECONDS must be greater than 0.")
        if self.render_gl not in GPU_GL_RENDERERS and self.render_gl != "":
            raise ValueError(
                "YT_RENDER_GL must be empty or a GPU renderer ("
                + ", ".join(GPU_GL_RENDERERS)
                + f"), got {self.render_gl!r}"
            )
        if self.claude_cli_timeout_seconds <= 0 or self.claude_atelier_timeout_seconds <= 0:
            raise ValueError(
                "CLAUDE_CLI_TIMEOUT_SECONDS and CLAUDE_ATELIER_TIMEOUT_SECONDS must be above 0."
            )
        if self.voice_engine not in ("mithi", "fal"):
            raise ValueError(f"YT_VOICE_ENGINE must be 'mithi' or 'fal', got {self.voice_engine!r}")
        if self.worker_mode not in ("mock", "openmontage"):
            raise ValueError(
                f"YT_WORKER_MODE must be 'mock' or 'openmontage', got {self.worker_mode!r}"
            )

    @property
    def claude_mode(self) -> str:
        if self.claude_mode_setting:
            return self.claude_mode_setting
        # Claude is on unless switched off; the voice/video provider no longer decides it (D-092).
        return "cli"

    @property
    def claude_cli(self) -> str:
        """Resolved `claude` executable when Claude is on and installed, else ""."""
        if self.claude_mode != "cli":
            return ""
        return resolve_claude_cli(self.claude_cli_path) or ""

    @property
    def youtube_dir(self) -> Path:
        return self.data_dir / "youtube"

    @property
    def clip_cache_dir(self) -> Path:
        return self.data_dir / "om-cache"
