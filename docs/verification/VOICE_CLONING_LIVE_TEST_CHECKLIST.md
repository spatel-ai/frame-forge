# Voice Cloning Live Test Checklist (US-042 / R-94)

> **Owner-approved live test only (D-021, D-076, Gate C).**
> Engineering must **not** execute this checklist or make live `fal.ai` calls. Run only after explicit owner approval.

Tracker task: **T-599** (MILESTONES.md, M5.7). Code readiness for this run: T-598 (2026-12-11).

## 0. What is already known (fal.ai model pages, read 2026-12-11; not run)

- `fal-ai/minimax/voice-clone` takes `audio_url` (sample of at least 10 s) and returns `custom_voice_id`; $1.50 per clone.
- A clone not used with a speech endpoint within 7 days is deleted; the app's lock-in speech call right after cloning covers this.
- `fal-ai/minimax/speech-02-hd` lists Hindi but not Punjabi in `language_boost`, so the app offers cloned voices in **English and Hindi only**. Punjabi in your own voice is "Read it myself" (a recorded script), not a clone.
- Still unknown, and what this run settles: whether `speech-02-hd` accepts the clone's id in `voice_setting.voice_id` (its page calls that field a "predefined voice ID"), how a cloned voice sounds in English and Hindi, and what fal bills.

## 1. Preconditions & Configuration

- [ ] **Owner approval** obtained for a live run (~**$1.60** expected spend per [M5.6-PLAN.md](../M5.6-PLAN.md)).
- [ ] **Environment variables** set in `backend/.env` (never commit):
  - `AVATAR_PROVIDER=fal`
  - `FAL_KEY=<valid fal.ai key>`
  - `AVATAR_CLONING_ENABLED=true` (for the test only; keep `false` or unset in production until this checklist passes)
- [ ] **Restart the backend** after changing `backend/.env`; settings are read only at start-up.
- [ ] **Migrations at head** (`cd backend && uv run alembic upgrade head`; head is `0019` from T-598).
- [ ] **Frontend points at this backend**: `frontend/.env` has `API_TARGET=http://127.0.0.1:8000`.
- [ ] **System dependencies**: `ffmpeg` and `ffprobe` installed and on `PATH` (otherwise sample upload returns `503 recording_unavailable`).
- [ ] **Test account**: Authenticated user with confirmed email (`email_verified_at` set) and at least **170 credits** (150 for 1 clone + 10 for English video voice + 10 for Hindi video voice).
- [ ] **Feature-flag sanity check (before enabling)**: With `AVATAR_PROVIDER=fal` and `AVATAR_CLONING_ENABLED` unset/`false`, confirm `GET /api/v1/config` returns `voice_options.clone: null` and `GET /api/v1/my-voices` returns `404`.
- [ ] **Feature-flag sanity check (enabled)**: With `AVATAR_CLONING_ENABLED=true`, confirm `GET /api/v1/config` returns `voice_options.clone` with `price_credits: 150`, `max_voices: 5`, `languages: ["English", "Hindi"]`.

## 2. Live Test Execution Steps

### Step A — Clone Voice & Consent Verification (~$1.50 + lock-in)
1. Open **Create Video** -> **My voices** -> **Record a new voice**.
2. Enter a voice name, record >= 10 seconds of clear speech, tick the voice-cloning consent checkbox, and submit (**150 credits**).
3. Wait for polling (`GET /api/v1/my-voices/{id}`) to transition from `cloning` to `ready`.
4. Play the preview (`GET /api/v1/my-voices/{id}/preview`) and confirm it plays a real cloned voice clip.
5. Inspect DB:
   - `cloned_voices.status = 'ready'`
   - `cloned_voices.provider_voice_id` is populated (expected `custom_voice_id` from `fal-ai/minimax/voice-clone`).
   - `cloned_voices.consent_version` and `cloned_voices.consent_at` are recorded.
   - `ledger_entries` has exactly one `clone_charge` of `-150` credits for `ref_id = <voice_id>`.

### Step B — English Speech Test (10 credits)
1. In **Create Video**, select the newly cloned voice from **My voices**, choose **English**, enter a short script, upload a valid photo, accept photo consent, and submit.
2. Confirm `10` credits are deducted for voice generation (`POST /api/v1/jobs`).
3. Wait for `audio_ready`, listen to the generated English audio, and confirm it sounds like the cloned speaker.
4. **Stop at the listen step. Do not approve the video** (approving submits a paid video at about $0.0562 per second).

### Step C — Hindi Speech Test (10 credits)
1. Repeat Step B with **Hindi** selected and a short Hindi script.
2. Confirm `10` credits are deducted for voice generation.
3. Wait for `audio_ready`, listen to the generated Hindi audio, and verify Hindi pronunciation and voice similarity are acceptable.
4. Again, do not approve the video.

## 3. Pass / Fail Criteria

- **PASS**:
  - `fal-ai/minimax/voice-clone` returns `custom_voice_id` and it is persisted in `cloned_voices.provider_voice_id`.
  - `fal-ai/minimax/speech-02-hd` accepts `voice_setting.voice_id` (resolving **R-94**) for both the lock-in preview and English/Hindi jobs.
  - Exactly `150` credits charged for clone + `10` credits per speech job; no duplicate charges or erroneous refunds.
  - `consent_version` and `consent_at` persisted on `cloned_voices`.
  - Both English and Hindi outputs are intelligible and match the cloned voice.
- **FAIL**: Any unhandled error, wrong field contract (R-94), duplicate charge, missing consent record, or unacceptable Hindi/English quality.

## 4. Evidence to Capture

- [ ] `fal.ai` dashboard/billing screenshot showing actual cost (~$1.60) and request IDs.
- [ ] DB query output for `cloned_voices` (`id`, `status`, `provider_voice_id`, `consent_version`, `consent_at`) and `ledger_entries` (`kind`, `credits`, `ref_type`, `ref_id`).
- [ ] Confirmation of the exact request/response field names for **R-94** (`custom_voice_id` / `voice_setting.voice_id`).
- [ ] Notes on English and Hindi audio quality.
- [ ] If the voice ends in `needs_review`: its `failure_reason`, `provider_request_id`, `provider_voice_id` and `preview_recovery_attempts`. The server tries the preview call at most twice (D-088), then leaves the voice for staff (`uv run python -m app.my_voices.staff list`).

## 5. Stop Conditions

Stop immediately and keep `AVATAR_CLONING_ENABLED=false` in production if:
- Actual cost exceeds **$2.00** for the single clone + 2 speech calls.
- `fal-ai/minimax/voice-clone` does not return `custom_voice_id`, or `fal-ai/minimax/speech-02-hd` rejects `voice_setting.voice_id` (R-94 mismatch).
- A voice ends in `needs_review` or fails after provider billing.
- Consent wording has not yet received owner/legal sign-off before opening to customers.
