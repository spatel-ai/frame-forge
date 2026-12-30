# Frameforge

Upload a photo, type a script (English, Hindi or Punjabi), listen to the generated voice,
approve it, and get a talking-avatar video of up to 60 seconds.

- `backend/` — **Frameforge API**: FastAPI, PostgreSQL job tracking (in Docker), files on local disk under `backend/data/`
- `frontend/` — **Frameforge Web**: React (Vite) single page
- Models (fal.ai): voice `fal-ai/minimax/speech-02-hd` (default) or Kokoro (set `AVATAR_VOICE=kokoro`); Punjabi always uses `fal-ai/gemini-3.1-flash-tts` with the male voice Charon, video `fal-ai/kling-video/ai-avatar/v2/standard`

## Run in mock mode (free, no network calls)

Start and migrate the database first (see [Start the database](#start-the-database)):

```bash
docker compose up -d db
cd backend && uv run alembic upgrade head
```

```bash
cd backend && uv run uvicorn app.main:create_app --factory --port 8000
```

```bash
cd frontend && npm install && npm run dev
```

Open http://localhost:5173. Mock mode plays a tone as the voice and, if `ffmpeg`
is installed, shows the still photo as the video.

## Run against fal.ai (paid)

Copy `backend/.env.example` to `backend/.env`, set `AVATAR_PROVIDER=fal` and your
`FAL_KEY`. Start and migrate the database as for mock mode, then start the backend
with the env file:

```bash
cd backend && uv run uvicorn app.main:create_app --factory --port 8000 --env-file .env
```

Each approved video is billed by fal.ai at about $0.0562 per second of audio;
each voice generation at about $0.10 per 1,000 characters with MiniMax, or $0.02 with Kokoro (prices checked 2026-11-16).

## Claude through Claude Code (`claude -p`) and scheduled prompts

Script generation and the YouTube planner/Atelier call Claude by running Claude Code's
non-interactive CLI, `claude -p`, instead of the HTTP API (decision D-089).

1. Install Claude Code where the backend (and the OpenMontage worker) runs:
   macOS/Linux/WSL `curl -fsSL https://claude.ai/install.sh | bash`; Windows PowerShell
   `irm https://claude.ai/install.ps1 | iex` (or `winget install Anthropic.ClaudeCode`); any OS
   `npm install -g @anthropic-ai/claude-code`. The Docker images install it themselves
   (`--build-arg INSTALL_CLAUDE_CLI=false` leaves it out).
2. Authenticate with any method Claude Code supports, as the user the backend runs as:
   `ANTHROPIC_API_KEY` (Console key), `CLAUDE_CODE_OAUTH_TOKEN` (run `claude setup-token` once
   for a Pro/Max subscription token; best for servers), an interactive `claude auth login`,
   or Bedrock / Vertex (`CLAUDE_CODE_USE_BEDROCK=1` / `CLAUDE_CODE_USE_VERTEX=1`). For Docker,
   put the variable in `backend/.env`.
3. Claude is on by default (`AVATAR_CLAUDE_MODE` empty or `cli`, D-092); `AVATAR_CLAUDE_MODE=mock`
   turns it off, and then YouTube videos in OpenMontage mode are refused. If `claude` is not on `PATH`, set `CLAUDE_CLI_PATH` to the full path
   (on Windows e.g. `C:\Users\me\.local\bin\claude.exe`). `CLAUDE_CLI_TIMEOUT_SECONDS` defaults to 600 (an upper limit). The OpenMontage worker's page-writing (Atelier) call has its own limit, `CLAUDE_ATELIER_TIMEOUT_SECONDS`, default 2400, because Opus can think for many minutes before writing an animation page (D-095).

YouTube story planning and scene breakdown use **Claude Opus 5.6** (`claude-opus-5-6`); every other call uses
**Claude Fable 5.2** (`claude-fable-5-2`). Both are fixed in code (D-103, D-115); an answer from
any other model is rejected.

Check it from a shell: `echo "Say hi" | claude -p --output-format json` should print a JSON
result with `"is_error": false`.

**Autonomous calls.** Every call starts with a strict non-interactive system prompt (never ask
questions or wait for approval; choose the recommended option; finish in one response) and runs
with `--permission-prompts none`, so a scheduled job never stalls waiting for a person.

**Character design and animation.** YouTube animations reuse Frameforge's house cast (Pip and
Nova, a ready SVG rig with fixed palette and motion rules) and take pacing and staging ideas from
the 3 closest entries of the Cartoon Shorts Reference Library
(`backend/app/youtube/reference/reference_library.csv`, a snapshot of the owner's Google Sheet;
to refresh it, download the sheet as CSV over that file and copy it to
`openmontage_worker/reference/`). References are technique only; their characters are never copied.

**Three ways to make a video (D-098).** The customer picks one on the YouTube page: **Standard**
(the single-call page below), **Studio** (agent mode, next paragraph) or **Cinematic** (D-099,
D-100: Studio's agent run with a true-3D brief: the world and characters are one GLSL
distance-field scene like the local Moon video, filmed by a three.js camera, rendered on a GPU;
three.js must be installed in OpenMontage's `remotion-composer`, which the worker image does, and
locally: `npm install --no-save three@0.180.0 @react-three/fiber@8.18.0 @remotion/three@4.0.484`). Cinematic is off unless `YT_CINEMATIC_ENABLED=true` (backend) and the
worker has `YT_RENDER_GL` set (`angle`, `angle-egl`, `egl` or `vulkan`); until then the page shows
it as "Coming soon" and the API refuses it. The choice is saved on the job
and the schedule as `mode`; the price is the same for Standard and Studio for now. Studio is
offered only where the OpenMontage worker makes videos (`YT_IN_PROCESS_WORKER=false`) or in mock
mode.

**Editing a finished video (D-106).** A video made by the OpenMontage worker can be edited scene
by scene for 15 days (`YT_RECIPE_DAYS`): change a scene's narration, ask for a different animation
in it, move it or remove it. The edit is a new video beside the original, free (no credits move),
one at a time per video. The worker keeps each video's recipe (Standard: the page and voice;
Studio and Cinematic: the agent's project without renders, and the voice) in
`<data>/youtube/<job>/recipe/`, all recipes together under `YT_RECIPE_MAX_GB` (20 GB). New words
are voiced again with Mithi only, never fal.ai. Edits need the standalone worker
(`YT_IN_PROCESS_WORKER=false`); the in-process worker refuses them.

**Agent mode: OpenMontage's full pipeline (D-093, the Studio option).** The OpenMontage worker
makes a video the way a local OpenMontage run does: Claude writes the narration, Frameforge makes
the voice, then Claude Code runs as an agent inside the OpenMontage repository and follows its
`AGENT_GUIDE.md` and skills through the `character-animation` pipeline (Remotion, atelier, all
approval gates pre-authorized), and the worker lays the Frameforge voice onto the agent's video.
A prompt that asks for no narration gets a video with no voice, told visually. No house cast or style rules are sent in this mode. One video can take tens of minutes and uses
several times more Claude usage than a single call. Settings: `YT_AGENT_TIMEOUT_SECONDS` (default 3600) and
`YT_AGENT_USER` (the worker image sets `agent`: a separate user with no access to `/data` and no
secrets in its environment; leave it empty on a developer machine). To run agent mode locally,
run the worker (`YT_IN_PROCESS_WORKER=false`, then `python -m openmontage_worker.worker`); the
backend's in-process worker still uses the single-call page. Each agent step is logged as
`youtube <job> agent |  120s  step 14: Write scene_plan.json`.

**Narration voice (D-094).** YouTube narration is spoken by Mithi v2 Flash (Oomni AI,
Apache-2.0), run free on the worker's CPU and baked into the worker image; the customer picks
only the language (English, Hindi, Punjabi), each with one fixed voice set in
`openmontage_worker/mithi_voice.py`. `YT_VOICE_ENGINE=fal` switches YouTube back to the fal.ai
voices. Talking-head videos are not affected and keep their fal.ai voice. The worker does not
read `AVATAR_PROVIDER` (D-102): the server can keep it at `mock` for the talking heads and the
YouTube voice still speaks; only `YT_WORKER_MODE=mock` makes a test video with no voice. Running
the worker outside Docker with
the Mithi voice needs the libraries and model folder listed in the worker Dockerfile.

**Live terminal output.** Run the backend (or `python -m openmontage_worker.worker`) in a terminal
to watch each job as it runs:

```text
youtube <job> | [1/5] planning scenes: animated-explainer, standard, English, 15s
claude | calling Claude (claude-fable-5-2, prompt 703 characters)
claude | started: model=claude-fable-5-2, Claude Code 2.1.351
claude | writing... 2400 characters so far
claude | finished in 21.4s: model=claude-fable-5-2, 2443 output tokens, 6858 characters, $0.0669
youtube <job> | [3/5] rendering: 15.0s of audio
youtube <job> | openmontage | still running (15s)
youtube <job> | [5/5] completed in 31s, cost $0.0246
```

Warnings and errors (including the OpenMontage render's own output and `FAILED` with the reason)
appear in the same stream. `AVATAR_LOG_LEVEL=DEBUG` shows more. Prompts, scripts and Claude's
answers are never logged.

**Scheduled prompts.** A backend loop (every `YT_SCHEDULER_INTERVAL_SECONDS`, default 30;
`YT_SCHEDULER_ENABLED=false` turns it off) turns a scheduled prompt into a normal YouTube job at
its time, holding credits exactly as `POST /api/v1/youtube/jobs` does:

```bash
# one-time run (ISO 8601 with a time zone); add "repeat_every_minutes": 1440 for daily
curl -X POST https://<api>/api/v1/youtube/schedules -H 'Content-Type: application/json' \
  -b cookies.txt -d '{"prompt":"Explain how solar panels work","run_at":"2026-12-18T09:00:00+05:30",
  "tier":"standard","pipeline":"animated-explainer","target_duration_seconds":30}'
```

`GET /api/v1/youtube/schedules` lists them with `next_run_at`, `runs_count`, `last_job_id` and
`last_error` (for example not enough credits); `DELETE /api/v1/youtube/schedules/{id}` stops one.
Each run uses idempotency key `sched-<id>-<run>`, so a restart or two backend instances never
create (or charge for) the same run twice. After downtime a repeating schedule runs once and then
moves to its next future time.

## Start the database

PostgreSQL runs in Docker for local development and holds the jobs. The backend checks it at
start-up and refuses to start if it is unreachable or not migrated; it never migrates by itself.
Run both commands before starting the backend, and the second again after pulling new
migrations. The tests need only the first.

```bash
docker compose up -d db
cd backend && uv run alembic upgrade head
```

The connection URL is `DATABASE_URL` (the default matches `docker-compose.yml`; see `backend/.env.example`).

## Tests

Run all backend and frontend checks (starts Docker Postgres, runs `ruff`, `mypy`, `pytest`, `oxlint`, `tsc`, `vitest`, and `vite build`):

```bash
./scripts/check-all.sh
```

Or run backend tests directly:

```bash
cd backend && uv run pytest
```

The database must be running (`docker compose up -d db`). Each test creates its own schema,
migrates it, and drops it afterwards, so tests never touch your development data.
Tests use the mock provider only; they never call fal.ai.

## How paid requests are protected

- No video is submitted until the audio is approved, and a job can be approved once.
- Audio longer than 60 seconds fails the job before any video spend (D-056).
- Scripts are capped at 800 characters so the voice stays under 60 seconds.
- Photos must be at least 300 pixels on the short side and no more than 2.5 times as long one
  way as the other (D-057), so the video model does not refuse them after the voice is paid.
- If fal.ai refuses a request (for example an exhausted balance), nothing is
  charged and audio already paid for is kept, so you can approve again after topping up.
- A voice request that has not finished in 90 seconds is cancelled.
- If a submission's outcome is unknown (timeout, restart mid-call) the job is
  failed, never retried automatically.
- Videos already submitted survive a backend restart: the poller picks them up
  again by their fal request id and downloads the result to local disk.

## Known limits

- No login; the backend listens on localhost only. Internal testers only.
- No history, regenerate, cancel, or cleanup of old files (deferred).
- The fal.ai integration has not yet been run live.
