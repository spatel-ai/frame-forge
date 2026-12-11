# Voice Cloning Live Test Checklist (US-042 / R-94)

> **Owner-approved live test only (D-021, D-076, Gate C).**
> Engineering must **not** execute this checklist or make live `fal.ai` calls. Run only after explicit owner approval.

## 1. Preconditions & Configuration

- [ ] **Owner approval** obtained for a live run (~**$1.60** expected spend per [M5.6-PLAN.md](../M5.6-PLAN.md)).
- [ ] **Environment variables** set in `backend/.env` (never commit):
  - `AVATAR_PROVIDER=fal`
  - `FAL_KEY=<valid fal.ai key>`
  - `AVATAR_CLONING_ENABLED=true` (for the test only; keep `false` or unset in production until this checklist passes)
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

### Step C — Hindi Speech Test (10 credits)
1. Repeat Step B with **Hindi** selected and a short Hindi script.
2. Confirm `10` credits are deducted for voice generation.
3. Wait for `audio_ready`, listen to the generated Hindi audio, and verify Hindi pronunciation and voice similarity are acceptable.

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

## 5. Stop Conditions

Stop immediately and keep `AVATAR_CLONING_ENABLED=false` in production if:
- Actual cost exceeds **$2.00** for the single clone + 2 speech calls.
- `fal-ai/minimax/voice-clone` does not return `custom_voice_id`, or `fal-ai/minimax/speech-02-hd` rejects `voice_setting.voice_id` (R-94 mismatch).
- A voice ends in `needs_review` or fails after provider billing.
- Consent wording has not yet received owner/legal sign-off before opening to customers.
