"""Runtime settings, read once from environment variables."""

import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv_if_not_testing() -> None:
    """Populate unset env vars from `backend/.env` when running outside pytest."""
    if "pytest" in sys.modules:
        return
    env_file = _BACKEND_DIR / ".env"
    if not env_file.is_file():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if not key:
            continue
        val = val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


_load_dotenv_if_not_testing()


# Frameforge's two Claude models, one for each kind of work (owner, D-103, D-115). Keep equal to
# openmontage_worker/config.py. Fable writes the scripts and animates the pages; Opus plans a
# YouTube story and breaks it into scenes.
CLAUDE_MODEL = "claude-fable-5-2"
CLAUDE_PLANNER_MODEL = "claude-opus-5-6"


def _pinned_claude_model(env_name: str) -> str:
    """Always CLAUDE_MODEL; warn when an old environment variable asks for another model."""
    requested = os.getenv(env_name, "").strip()
    if requested and requested != CLAUDE_MODEL:
        logging.getLogger("avatar").warning(
            "%s=%s is ignored: scripts use %s only (D-090).", env_name, requested, CLAUDE_MODEL
        )
    return CLAUDE_MODEL


def _psycopg_url(url: str) -> str:
    """Point a plain PostgreSQL URL at the psycopg 3 driver. Hosts such as Render hand out
    `postgresql://` (or `postgres://`), which SQLAlchemy would read as psycopg2, not installed."""
    for scheme in ("postgresql://", "postgres://"):
        if url.startswith(scheme):
            return "postgresql+psycopg://" + url[len(scheme) :]
    return url


@dataclass(frozen=True)
class VoicePreset:
    """One preset voice the customer can pick (M5.6, R-89). `provider_voice` is Gemini's name,
    case-sensitive; `style` is Google's one-word description of the voice ("Firm", "Upbeat")."""

    id: str
    name: str
    gender: str  # "female" or "male"
    provider_voice: str
    style: str = ""


# All 30 voices of `fal-ai/gemini-3.1-flash-tts`: 14 female, 16 male. Checked on 2026-12-04:
# the 30 names against the `voice` options on https://fal.ai/models/fal-ai/gemini-3.1-flash-tts
# (llms.txt), each gender against Google Cloud's Gemini-TTS page, and each style word against
# Google's Gemini API speech-generation page. Not run live (D-076). The first ten are the
# original M5.6 presets, in their original order; their ids must never change (jobs store them).
_VOICE_PRESETS = (
    VoicePreset("kore", "Kore", "female", "Kore", "Firm"),
    VoicePreset("zephyr", "Zephyr", "female", "Zephyr", "Bright"),
    VoicePreset("aoede", "Aoede", "female", "Aoede", "Breezy"),
    VoicePreset("leda", "Leda", "female", "Leda", "Youthful"),
    VoicePreset("despina", "Despina", "female", "Despina", "Smooth"),
    VoicePreset("puck", "Puck", "male", "Puck", "Upbeat"),
    VoicePreset("charon", "Charon", "male", "Charon", "Informative"),
    VoicePreset("fenrir", "Fenrir", "male", "Fenrir", "Excitable"),
    VoicePreset("orus", "Orus", "male", "Orus", "Firm"),
    VoicePreset("achird", "Achird", "male", "Achird", "Friendly"),
    VoicePreset("achernar", "Achernar", "female", "Achernar", "Soft"),
    VoicePreset("autonoe", "Autonoe", "female", "Autonoe", "Bright"),
    VoicePreset("callirrhoe", "Callirrhoe", "female", "Callirrhoe", "Easy-going"),
    VoicePreset("erinome", "Erinome", "female", "Erinome", "Clear"),
    VoicePreset("gacrux", "Gacrux", "female", "Gacrux", "Mature"),
    VoicePreset("laomedeia", "Laomedeia", "female", "Laomedeia", "Upbeat"),
    VoicePreset("pulcherrima", "Pulcherrima", "female", "Pulcherrima", "Forward"),
    VoicePreset("sulafat", "Sulafat", "female", "Sulafat", "Warm"),
    VoicePreset("vindemiatrix", "Vindemiatrix", "female", "Vindemiatrix", "Gentle"),
    VoicePreset("algenib", "Algenib", "male", "Algenib", "Gravelly"),
    VoicePreset("algieba", "Algieba", "male", "Algieba", "Smooth"),
    VoicePreset("alnilam", "Alnilam", "male", "Alnilam", "Firm"),
    VoicePreset("enceladus", "Enceladus", "male", "Enceladus", "Breathy"),
    VoicePreset("iapetus", "Iapetus", "male", "Iapetus", "Clear"),
    VoicePreset("rasalgethi", "Rasalgethi", "male", "Rasalgethi", "Informative"),
    VoicePreset("sadachbia", "Sadachbia", "male", "Sadachbia", "Lively"),
    VoicePreset("sadaltager", "Sadaltager", "male", "Sadaltager", "Knowledgeable"),
    VoicePreset("schedar", "Schedar", "male", "Schedar", "Even"),
    VoicePreset("umbriel", "Umbriel", "male", "Umbriel", "Easy-going"),
    VoicePreset("zubenelgenubi", "Zubenelgenubi", "male", "Zubenelgenubi", "Casual"),
)


def _cloning_enabled_from_env() -> bool:
    """AVATAR_CLONING_ENABLED as "true" or "false". Unset (or empty): True only when the
    provider (AVATAR_PROVIDER, default "mock") is the mock."""
    value = os.getenv("AVATAR_CLONING_ENABLED", "").strip().lower()
    if not value:
        return os.getenv("AVATAR_PROVIDER", "mock") == "mock"
    if value not in ("true", "false"):
        raise ValueError(f"AVATAR_CLONING_ENABLED must be 'true' or 'false', not {value!r}.")
    return value == "true"


def _allow_unverified_voice_cloning_local_from_env() -> bool:
    """ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL as "true" or "false" (defaults to False)."""
    value = os.getenv("ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL", "").strip().lower()
    if not value:
        return False
    if value not in ("true", "false"):
        raise ValueError(
            f"ALLOW_UNVERIFIED_VOICE_CLONING_LOCAL must be 'true' or 'false', not {value!r}."
        )
    return value == "true"


def _data_dir_from_env() -> Path:
    """Resolve AVATAR_DATA_DIR; relative paths (including default "data") anchor to backend/
    so stored assets like voice-samples resolve consistently from any working directory."""
    raw = os.getenv("AVATAR_DATA_DIR", "").strip() or "data"
    path = Path(raw)
    return path.resolve() if path.is_absolute() else (_BACKEND_DIR / path).resolve()


def _voice_verified_languages_from_env() -> tuple[str, ...]:
    raw = os.getenv("AVATAR_VOICE_VERIFIED_LANGUAGES", "English")
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned and cleaned not in items:
            items.append(cleaned)
    if "English" not in items:
        items.insert(0, "English")
    return tuple(items)


@dataclass(frozen=True)
class Settings:
    # "mock" makes no network calls and costs nothing; "fal" makes paid calls.
    provider: str = field(default_factory=lambda: os.getenv("AVATAR_PROVIDER", "mock"))
    # Claude runs through Claude Code's CLI (`claude -p`), not the HTTP API (D-089).
    # AVATAR_CLAUDE_MODE: "cli" calls Claude, "mock" uses the free offline generator. Empty
    # (the default) means "cli" unless AVATAR_PROVIDER=mock, so mock stays free (D-021).
    claude_mode_setting: str = field(
        default_factory=lambda: os.getenv("AVATAR_CLAUDE_MODE", "").strip().lower()
    )
    # Executable name on PATH or a full path; `claude` finds claude.exe / claude.cmd on Windows.
    claude_cli_path: str = field(
        default_factory=lambda: os.getenv("CLAUDE_CLI_PATH", "claude").strip() or "claude"
    )
    claude_cli_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("CLAUDE_CLI_TIMEOUT_SECONDS", "600"))
    )
    # Optional. When set it is passed to the CLI's environment as its credential; the CLI can
    # also use CLAUDE_CODE_OAUTH_TOKEN, `claude auth login`, Bedrock or Vertex instead.
    # Server-only; never exposed to the browser.
    anthropic_api_key: str = field(
        default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", "").strip(), repr=False
    )
    # Fixed (D-115); not read from the environment.
    youtube_planner_model: str = CLAUDE_PLANNER_MODEL
    # Every script call uses CLAUDE_MODEL (owner, 2026-12-17, D-090). The old
    # AVATAR_SCRIPT_*_MODEL variables are ignored with a warning if they name another model.
    script_draft_model: str = field(
        default_factory=lambda: _pinned_claude_model("AVATAR_SCRIPT_DRAFT_MODEL")
    )
    script_final_model: str = field(
        default_factory=lambda: _pinned_claude_model("AVATAR_SCRIPT_FINAL_MODEL")
    )
    # US-049 AC 6: English required; Hindi/Punjabi enabled when voice checks pass.
    voice_verified_languages: tuple[str, ...] = field(
        default_factory=_voice_verified_languages_from_env
    )
    # OpenMontage YouTube Video pipeline + threshold worker queue settings
    youtube_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("AVATAR_YOUTUBE_ENABLED", "true").strip().lower() != "false"
        )
    )
    openmontage_repo_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("OPENMONTAGE_REPO_DIR", "/home/sama/Desktop/OpenMontage")
        ).resolve()
    )
    youtube_worker_mode: str = field(
        default_factory=lambda: os.getenv("YT_WORKER_MODE", "mock").strip().lower()
    )
    youtube_render_runtime: str = field(
        default_factory=lambda: os.getenv("YT_RENDER_RUNTIME", "hyperframes").strip().lower()
    )
    youtube_min_workers: int = field(default_factory=lambda: int(os.getenv("YT_MIN_WORKERS", "1")))
    youtube_max_workers: int = field(default_factory=lambda: int(os.getenv("YT_MAX_WORKERS", "3")))
    youtube_max_concurrent_per_worker: int = field(
        default_factory=lambda: int(os.getenv("YT_MAX_CONCURRENT_PER_WORKER", "1"))
    )
    youtube_scale_down_idle_seconds: int = field(
        default_factory=lambda: int(os.getenv("YT_SCALE_DOWN_IDLE_SECONDS", "300"))
    )
    youtube_lease_seconds: int = field(
        default_factory=lambda: int(os.getenv("YT_LEASE_SECONDS", "180"))
    )
    youtube_standard_credits_per_30s: int = field(
        default_factory=lambda: int(os.getenv("YT_STANDARD_CREDITS_PER_30S", "25"))
    )
    youtube_premium_credits_per_30s: int = field(
        default_factory=lambda: int(os.getenv("YT_PREMIUM_CREDITS_PER_30S", "150"))
    )
    youtube_in_process_worker: bool = field(
        default_factory=lambda: (
            os.getenv(
                "YT_IN_PROCESS_WORKER",
                "true" if os.getenv("AVATAR_ENV", "development") != "production" else "false",
            )
            .strip()
            .lower()
            == "true"
        )
    )
    # The Cinematic option (D-099): film-like 3D made on a GPU. Off until a worker with a GPU
    # (YT_RENDER_GL) exists; the page then shows it as "Coming soon".
    youtube_cinematic_enabled: bool = field(
        default_factory=lambda: os.getenv("YT_CINEMATIC_ENABLED", "false").strip().lower() == "true"
    )
    # Scheduled YouTube prompts (D-089): a backend loop enqueues due schedules.
    # Long videos made of separately rendered segments (D-111). Off until the workers that know
    # their tasks are deployed and tested with Docker: an older worker would take a long video's
    # row for a single video.
    youtube_long_enabled: bool = field(
        default_factory=lambda: (
            os.getenv("YT_LONG_VIDEO_ENABLED", "false").strip().lower() == "true"
        )
    )
    youtube_long_max_seconds: int = field(
        default_factory=lambda: int(os.getenv("YT_LONG_VIDEO_MAX_SECONDS", "600"))
    )
    # A long video with a failed segment nobody regenerates ends, and returns its credits, after
    # this many hours.
    youtube_long_wait_hours: float = field(
        default_factory=lambda: float(os.getenv("YT_LONG_VIDEO_WAIT_HOURS", "24"))
    )
    youtube_scheduler_enabled: bool = field(
        default_factory=lambda: os.getenv("YT_SCHEDULER_ENABLED", "true").strip().lower() != "false"
    )
    youtube_scheduler_interval_seconds: float = field(
        default_factory=lambda: float(os.getenv("YT_SCHEDULER_INTERVAL_SECONDS", "30"))
    )
    youtube_max_schedules_per_user: int = field(
        default_factory=lambda: int(os.getenv("YT_MAX_SCHEDULES_PER_USER", "20"))
    )
    data_dir: Path = field(default_factory=_data_dir_from_env)
    poll_interval_seconds: float = field(
        default_factory=lambda: float(os.getenv("AVATAR_POLL_INTERVAL", "5"))
    )
    # A video job with no result after this long is marked failed.
    video_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("AVATAR_VIDEO_TIMEOUT", "1800"))
    )

    # Synchronous SQLAlchemy URL for PostgreSQL (psycopg 3 driver). The default
    # matches docker-compose.yml's local development database.
    database_url: str = field(
        default_factory=lambda: _psycopg_url(
            os.getenv(
                "DATABASE_URL", "postgresql+psycopg://avatar:avatar_dev@127.0.0.1:5432/avatar"
            )
        )
    )

    # "development" sends no real email (messages go to the log); "production" needs a provider.
    environment: str = field(default_factory=lambda: os.getenv("AVATAR_ENV", "development"))
    # Base of the links in emails, such as the confirm-email link.
    app_base_url: str = field(
        default_factory=lambda: os.getenv("AVATAR_APP_URL", "http://localhost:5173").rstrip("/")
    )
    # Origins allowed to make state-changing requests (D-035); comma-separated in the env.
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip()
            for o in os.getenv(
                "AVATAR_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",")
            if o.strip()
        )
    )
    # A login lasts this long, with no renewal (D-003).
    session_days: int = 30

    # D-044 (owner, 2026-11-17): 60 s for now. fal.ai states no limit for this model; Kling's own
    # API docs say 2-300 s (docs/FAL-VIDEO-FACTS.md). Raise only after an owner-approved live test.
    # R1 (T-554, owner 2026-11-17): real test runs and the first deployment use 12 s, set with
    # AVATAR_MAX_AUDIO_SECONDS=12, so a longer voice is refused before any video is paid for.
    max_audio_seconds: float = field(
        default_factory=lambda: float(os.getenv("AVATAR_MAX_AUDIO_SECONDS", "60"))
    )
    # Live MiniMax English runs measured about 14 characters a second, so 800
    # characters stays under 60 seconds instead of paying for unusable audio.
    max_script_chars: int = 800
    # R-44: the longest start or end banner clip the company may add (D-058), in seconds.
    max_template_seconds: float = 5.0
    max_image_mb: int = 10
    # D-056: Kling's documented photo rules (at least 300 px; shape between 1:2.5 and 2.5:1),
    # checked at upload so no voice is paid for a photo the video model would refuse.
    min_image_side_px: int = 300
    max_image_aspect_ratio: float = 2.5
    # D-084: videos are portrait only. A photo at most this wide for its height (width/height)
    # is used as it is; a wider one (square or landscape) is extended to `portrait_target_ratio`
    # by the provider's reframe step before the voice is charged.
    portrait_max_width_ratio: float = 0.85
    portrait_target_ratio: float = 0.75  # 3:4
    languages: tuple[str, ...] = ("English", "Hindi", "Punjabi")

    # Voice model: "minimax" (run live successfully on 2026-11-16) or "kokoro"
    # (five times cheaper, but has not yet produced audio in a live run).
    voice: str = field(default_factory=lambda: os.getenv("AVATAR_VOICE", "minimax"))
    # A voice request that has not finished by then is cancelled.
    voice_timeout_seconds: float = 90.0
    minimax_model: str = "fal-ai/minimax/speech-02-hd"
    # Kokoro has one endpoint per language -> (endpoint, voice).
    kokoro_voices: dict[str, tuple[str, str]] = field(
        default_factory=lambda: {
            "English": ("fal-ai/kokoro/american-english", "af_heart"),
            "Hindi": ("fal-ai/kokoro/hindi", "hf_alpha"),
        }
    )
    # Languages listed here always use Gemini TTS, whatever `voice` is set to:
    # language -> (language_code, voice). Charon is a male voice.
    gemini_model: str = "fal-ai/gemini-3.1-flash-tts"
    gemini_voices: dict[str, tuple[str, str]] = field(
        default_factory=lambda: {"Punjabi": ("Punjabi (India)", "Charon")}
    )
    video_model: str = "fal-ai/kling-video/ai-avatar/v2/standard"
    # fal.ai's charge to the company (internal; never sent to the browser).
    video_price_per_second_usd: float = 0.0562
    # What the customer pays, in whole credits (D-014). Owner, 2026-11-17: D-006, D-038.
    credits_per_second: int = 20
    voice_price_credits: int = 10

    # Payments (M4, D-042). "mock" makes no network call and moves no money; "razorpay" calls
    # Razorpay and needs the owner's approval for that run (D-021, Gate C).
    payments: str = field(default_factory=lambda: os.getenv("AVATAR_PAYMENTS", "mock"))
    # The key id is public (sent to the browser); the two secrets never leave the server and are
    # kept out of repr() so they cannot reach a log or a traceback.
    razorpay_key_id: str = field(default_factory=lambda: os.getenv("RAZORPAY_KEY_ID", "").strip())
    razorpay_key_secret: str = field(
        default_factory=lambda: os.getenv("RAZORPAY_KEY_SECRET", "").strip(), repr=False
    )
    razorpay_webhook_secret: str = field(
        default_factory=lambda: os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip(), repr=False
    )
    # Purchase limits in whole credits (owner, Q-06; D-047; minimum raised to 1,000 by the owner
    # on 2026-11-17, D-059). ₹1 = 1 credit (D-007).
    min_purchase_credits: int = 1_000
    max_purchase_credits: int = 10_000
    # The customer pays Razorpay's charge so the owner receives exactly the credits' price
    # (owner, 2026-11-17, D-060 as amended by D-062). Razorpay's rate, in basis points of the
    # WHOLE amount charged (Standard plan: 200 = 2%), and the GST it adds on that fee (1800 =
    # 18%). The total is grossed up so that total - Razorpay's fee - GST >= the price.
    payment_fee_bps: int = field(
        default_factory=lambda: int(os.getenv("AVATAR_PAYMENT_FEE_BPS", "200"))
    )
    payment_fee_gst_bps: int = field(
        default_factory=lambda: int(os.getenv("AVATAR_PAYMENT_FEE_GST_BPS", "1800"))
    )
    # Consent on Create (D-045). The wording is the owner's (Q-11, 2026-11-17); a legal review
    # may replace it, and then the version changes so each job records what was agreed to.
    consent_version: str = "2026-11-17"
    consent_text: str = "I am the person in this photo, or I have their permission to use it."
    # Video approvals per customer per day outside production (D-046). Production has no limit.
    daily_video_limit: int = 50
    # D-066 (owner, 2026-11-17): every video gets the same opening banner, a top-right emblem
    # while the avatar speaks, and a closing banner, from backend/assets/banners/.
    # AVATAR_BANNERS=off delivers the AI video as it is.
    banners_enabled: bool = field(
        default_factory=lambda: os.getenv("AVATAR_BANNERS", "on").strip().lower() != "off"
    )
    # The banner files (D-066): start.mp4, end.mp4 and overlay.png, committed in the repository.
    banner_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("AVATAR_BANNER_DIR", str(_BACKEND_DIR / "assets" / "banners"))
        ).resolve()
    )
    # Fills the bars when a banner's shape differs from the AI video's (the banners' navy).
    banner_pad_color: str = "0x15215e"
    # Adding banners is free and safe to retry (D-019); after this many failed tries the paid AI
    # video is delivered without banners and the job is flagged for staff.
    assembly_max_attempts: int = 3
    # ffmpeg joins at once per process. The server has 2 GB of memory (t3.small): one at a time.
    assembly_concurrency: int = 1
    # Finished videos live in the owner's private S3 bucket (owner, 2026-11-17). Empty: local
    # disk (development, mock mode). AWS credentials come from boto3's own chain (env outside
    # EC2, the instance role on EC2) and are never read here.
    s3_bucket: str = field(default_factory=lambda: os.getenv("AVATAR_S3_BUCKET", "").strip())
    s3_region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "ap-south-1").strip())
    s3_prefix: str = field(
        default_factory=lambda: os.getenv("AVATAR_S3_PREFIX", "videos").strip().strip("/")
    )
    # How long a signed link to a stored video works.
    s3_url_seconds: int = 3600
    # Keep every voice for reuse, not only failed jobs' voices (D-043). Off by default.
    save_all_voices: bool = False
    # Shown on failure screens when set (D-055); the owner adds it before launch.
    support_email: str = field(
        default_factory=lambda: os.getenv("AVATAR_SUPPORT_EMAIL", "").strip()
    )
    # Outgoing email through the owner's Gmail (T-550, R-01, R-13). Gmail needs 2-Step
    # Verification and an App Password. Empty username or password: no SMTP (development logs).
    smtp_host: str = field(default_factory=lambda: os.getenv("AVATAR_SMTP_HOST", "smtp.gmail.com"))
    smtp_port: int = field(default_factory=lambda: int(os.getenv("AVATAR_SMTP_PORT", "587")))
    smtp_username: str = field(default_factory=lambda: os.getenv("USER_EMAIL", "").strip())
    # repr=False: the password never shows in a log line or traceback that prints Settings.
    smtp_password: str = field(
        # Google shows app passwords in groups of four; the spaces are not part of it.
        default_factory=lambda: "".join(os.getenv("USER_EMAIL_PASSWORD", "").split()),
        repr=False,
    )
    mail_from_name: str = field(
        default_factory=lambda: os.getenv("AVATAR_MAIL_FROM_NAME", "Frameforge").strip()
    )

    # M5.6 voice choice (T-572; R-89, R-91, R-92; D-071 to D-073). Preset voices are spoken by
    # `gemini_model`, and every preset is offered in every language in `languages`.
    voice_presets: tuple[VoicePreset, ...] = _VOICE_PRESETS
    preset_language_codes: dict[str, str] = field(
        default_factory=lambda: {
            "English": "English (India)",
            "Hindi": "Hindi (India)",
            "Punjabi": "Punjabi (India)",
        }
    )
    # The sentence played as each preset's sample (the owner may change the wording).
    voice_sample_texts: dict[str, str] = field(
        default_factory=lambda: {
            "English": "Hello! This is how this voice will sound in your video.",
            "Hindi": "नमस्ते! यह आवाज़ आपके वीडियो में ऐसी सुनाई देगी।",
            "Punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ! ਇਹ ਆਵਾਜ਼ ਤੁਹਾਡੀ ਵੀਡੀਓ ਵਿੱਚ ਇਸ ਤਰ੍ਹਾਂ ਸੁਣਾਈ ਦੇਵੇਗੀ।",
        }
    )
    # Languages where the customer may record a spoken script instead of using a preset.
    spoken_languages: tuple[str, ...] = ("Punjabi",)
    voice_consent_text: str = (
        "This is my own voice, and I agree to it being sent to our video provider "
        "to make this video."
    )
    voice_consent_version: str = "2026-11-17"
    max_recording_mb: int = 10
    # The longest recording is the existing `max_audio_seconds`.
    min_recording_seconds: float = 2.0

    # M5.7 voice cloning, "My voices" (T-591; D-079; docs/M5.6-PLAN.md "Release B interface
    # sheet"). False: `voice_options.clone` is null and the /my-voices routes answer 404.
    # AVATAR_CLONING_ENABLED=true|false; unset, it is on only with the mock provider, so real
    # cloning stays off until the owner turns it on after the live test (R-94).
    cloning_enabled: bool = field(default_factory=lambda: _cloning_enabled_from_env())
    # Local-testing-only flag allowing unverified users to test POST /my-voices when
    # AVATAR_ENV=development and AVATAR_PROVIDER=mock. Defaults to False.
    allow_unverified_voice_cloning_local: bool = field(
        default_factory=_allow_unverified_voice_cloning_local_from_env
    )
    # Cloning has its own consent (D-073 applies; the copy outlives a delete here, Q-23).
    clone_consent_text: str = (
        "This is my own voice. I agree to it being sent to our voice provider to make a copy of "
        "my voice for my videos. The provider may keep that copy even after I delete it here."
    )
    clone_consent_version: str = "2026-11-18"
    # Voices not deleted, in any status except `failed`.
    max_cloned_voices: int = 5
    clone_price_credits: int = 150
    # MiniMax `language_boost` has no Punjabi (D-079).
    clone_languages: tuple[str, ...] = ("English", "Hindi")
    min_clone_seconds: float = 10.0
    max_clone_seconds: float = 60.0
    clone_model: str = "fal-ai/minimax/voice-clone"
    # How many times the reconciler may make the paid preview speech call for a `needs_review`
    # voice that already has its provider id. Each try is counted before the call, so a crash
    # mid-call still counts; after the last one the voice waits for staff (money rule 5).
    clone_preview_recovery_max_attempts: int = 2
    # The paragraph (about 20 seconds) the customer reads aloud as the sample (owner may reword).
    clone_sample_texts: dict[str, str] = field(
        default_factory=lambda: {
            "English": (
                "Hello! I am recording this short sample so that my videos can speak in my own "
                "voice. I am reading clearly and at my normal pace, in a quiet room, without "
                "music or other voices in the background. Thank you for listening, and I look "
                "forward to sharing my videos with you soon."
            ),
            "Hindi": (
                "नमस्ते! मैं यह छोटा सा नमूना इसलिए रिकॉर्ड कर रहा हूँ ताकि मेरे वीडियो मेरी अपनी "
                "आवाज़ में बोल सकें। मैं एक शांत कमरे में, बिना संगीत या दूसरी आवाज़ों के, साफ़ और "
                "अपनी सामान्य गति से पढ़ रहा हूँ। सुनने के लिए धन्यवाद, जल्द ही मैं अपने वीडियो "
                "आपके साथ साझा करूँगा।"
            ),
        }
    )
    # Spoken in the new voice straight after cloning so the provider keeps it (fal deletes a
    # clone not used for speech within 7 days: fal-ai/minimax/voice-clone page, read
    # 2026-12-11); the clip is kept as the voice's preview.
    clone_lock_in_text: dict[str, str] = field(
        default_factory=lambda: {
            "English": "Hello! This is how my own voice will sound in my videos.",
            "Hindi": "नमस्ते! मेरी अपनी आवाज़ मेरे वीडियो में ऐसी सुनाई देगी।",
        }
    )

    def preset_by_id(self, preset_id: str) -> VoicePreset | None:
        for preset in self.voice_presets:
            if preset.id == preset_id:
                return preset
        return None

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_username and self.smtp_password)

    def __post_init__(self) -> None:
        for name in ("script_draft_model", "script_final_model"):
            if getattr(self, name) != CLAUDE_MODEL:
                raise ValueError(f"{name} must be {CLAUDE_MODEL!r} (D-090).")
        if self.youtube_planner_model != CLAUDE_PLANNER_MODEL:
            raise ValueError(f"youtube_planner_model must be {CLAUDE_PLANNER_MODEL!r} (D-115).")
        if self.claude_mode_setting not in ("", "cli", "mock"):
            raise ValueError(
                f"Unknown AVATAR_CLAUDE_MODE {self.claude_mode_setting!r}; use 'cli' or 'mock'."
            )
        if self.claude_cli_timeout_seconds <= 0:
            raise ValueError("CLAUDE_CLI_TIMEOUT_SECONDS must be greater than 0.")
        if self.voice not in ("minimax", "kokoro"):
            raise ValueError(f"Unknown AVATAR_VOICE {self.voice!r}; use 'minimax' or 'kokoro'.")
        if self.payments not in ("mock", "razorpay"):
            raise ValueError(
                f"Unknown AVATAR_PAYMENTS {self.payments!r}; use 'mock' or 'razorpay'."
            )
        for name in ("payment_fee_bps", "payment_fee_gst_bps"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a whole number of basis points, 0 or more.")
        if self.payment_fee_bps * (10_000 + self.payment_fee_gst_bps) >= 100_000_000:
            raise ValueError("The payment fee with its GST must be below 100% of the amount.")
        if not 1 <= self.max_audio_seconds <= 60:
            raise ValueError("AVATAR_MAX_AUDIO_SECONDS must be between 1 and 60 (D-056).")
        # D-042: fail closed. The mock gateway signs with a public secret and moves no money,
        # so production never runs it.
        if self.environment == "production" and self.payments == "mock":
            raise ValueError("AVATAR_PAYMENTS=mock is not allowed in production.")
        # Paid videos must be kept somewhere that outlives the provider's link (owner, 2026-11-17).
        if self.environment == "production" and self.provider == "fal" and not self.s3_bucket:
            raise ValueError(
                "AVATAR_S3_BUCKET is required in production with AVATAR_PROVIDER=fal: finished "
                "videos are stored in S3."
            )
        if self.payments == "razorpay":
            missing = [
                name
                for name, value in (
                    ("RAZORPAY_KEY_ID", self.razorpay_key_id),
                    ("RAZORPAY_KEY_SECRET", self.razorpay_key_secret),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"AVATAR_PAYMENTS=razorpay needs {', '.join(missing)}.")
            # D-042: fail closed. Outside production only a test key may run, so no real money
            # moves before launch. The prefix is confirmed in the test-mode run (T-407).
            if self.environment != "production" and not self.razorpay_key_id.startswith(
                "rzp_test_"
            ):
                raise ValueError(
                    "Refusing a Razorpay key that is not a test key (rzp_test_...) outside "
                    "production. Use test keys until launch."
                )

        self._check_voice_presets()

    def _check_voice_presets(self) -> None:
        ids = [p.id for p in self.voice_presets]
        if len(set(ids)) != len(ids):
            raise ValueError("Voice preset ids must be unique.")
        for preset in self.voice_presets:
            if preset.gender not in ("female", "male"):
                raise ValueError(
                    f"Voice preset {preset.id!r} has gender {preset.gender!r}; "
                    "use 'female' or 'male'."
                )
            if not preset.style.strip():
                raise ValueError(
                    f"Voice preset {preset.id!r} has no style; give the provider's one-word "
                    "description of the voice, for example 'Firm'."
                )
        for language in self.languages:
            if language not in self.preset_language_codes:
                raise ValueError(f"preset_language_codes has no entry for {language!r}.")
            if language not in self.voice_sample_texts:
                raise ValueError(f"voice_sample_texts has no entry for {language!r}.")
        unknown = [lang for lang in self.spoken_languages if lang not in self.languages]
        if unknown:
            raise ValueError(f"spoken_languages must be among languages; not: {unknown}.")
        unknown_verified = [
            lang for lang in self.voice_verified_languages if lang not in self.languages
        ]
        if unknown_verified:
            raise ValueError(
                f"voice_verified_languages must be among languages; not: {unknown_verified}."
            )
        if "English" not in self.voice_verified_languages:
            raise ValueError("English must be included in voice_verified_languages.")
        for language in self.clone_languages:
            if language not in self.languages:
                raise ValueError(f"clone_languages must be among languages; not: {language!r}.")
            if language not in self.clone_sample_texts or language not in self.clone_lock_in_text:
                raise ValueError(f"The clone texts have no entry for {language!r}.")

    @property
    def effective_daily_video_limit(self) -> int | None:
        """The daily video limit in force: none in production (D-046)."""
        return None if self.environment == "production" else self.daily_video_limit

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def voice_samples_dir(self) -> Path:
        return self.data_dir / "voice-samples"

    @property
    def cloned_voices_dir(self) -> Path:
        """`<data dir>/my-voices`: one folder per cloned voice (sample while cloning, preview)."""
        return self.data_dir / "my-voices"

    @property
    def clone_tts_model(self) -> str:
        """The speech model that speaks in a cloned voice: the existing MiniMax model."""
        return self.minimax_model

    @property
    def claude_mode(self) -> str:
        """`cli` (default) or `mock` (AVATAR_CLAUDE_MODE=mock switches Claude off)."""
        if self.claude_mode_setting:
            return self.claude_mode_setting
        # Claude is on unless switched off; the voice/video provider no longer decides it (D-092).
        return "cli"

    @property
    def youtube_dir(self) -> Path:
        return self.data_dir / "youtube"

    @property
    def allows_unverified_voice_cloning(self) -> bool:
        """True only when local testing exception is explicitly enabled in development + mock."""
        return (
            self.allow_unverified_voice_cloning_local
            and self.environment == "development"
            and self.provider == "mock"
        )
