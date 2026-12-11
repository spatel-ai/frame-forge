# High-Level Design — Frameforge

Status: **target design**, revised 2026-11-17. Owner-approved parts are recorded as Confirmed
decisions in DECISIONS.md; the rest is Proposed. Nothing in this document is built unless the
section "What exists today" says so.

Related documents: [DECISIONS.md](DECISIONS.md) (why each choice was made),
[MILESTONES.md](MILESTONES.md) (build order, gates and acceptance criteria),
[tracker/](tracker/) (current status of every task, question and requirement).

Governing rules: the parent [CLAUDE.md](../CLAUDE.md). Where this design and that file disagree,
that file wins and this design is corrected.

## 1. What we are building

A customer signs up, logs in, buys credits through Razorpay (₹1 = 1 credit), and spends those
credits to generate talking-avatar videos. They paste a script or pick one they used before,
optionally switch on banners and choose a start banner and an end banner (D-058), listen to the
voice, approve it, and receive one video file: start banner (if any), AI-generated video, end
banner (if any). Videos are up to 60 seconds (D-056).

The videos are produced by fal.ai models, paid for from the company's own fal.ai balance. The
customer never deals with fal.ai; they only see their credit wallet.

**Scope note.** The parent CLAUDE.md calls the project a "POC". On 2026-11-17 the owner asked for
a paid, multi-user platform (requirement R-42). This design follows that wider scope and the
parent file's rule of minimal sufficient complexity: nothing here is added for scale we do not
have.

Two money systems are involved and they must not be confused:

| | Customer wallet | Company fal.ai balance |
| --- | --- | --- |
| Currency | Credits (₹1 = 1 credit) | US dollars |
| Who tops it up | The customer, through Razorpay | The company, on fal.ai's billing page |
| Where the record lives | Our database (the ledger) | fal.ai's account |
| Who is charged per video | The customer, at our price | The company, at fal.ai's price |

The difference between the two is the margin. The customer pays 20 credits per second of video
and 10 credits per voice (D-006, D-038).

## 2. What exists today

Status on 2026-11-17: milestones M1, M1.5 and M2 are built, and M3 is built except its browser
check (see [tracker/](tracker/) for each task's evidence). Everything below is **MOCK-VERIFIED**:
`backend/check.sh` (388 tests, PostgreSQL in Docker, mock provider) and `npm run check` (352
tests, mocked API). No fal.ai or Razorpay call has been made in this work, so nothing live is
verified.

- **Backend** (`backend/`): FastAPI on Python 3.13+, `uv`, PostgreSQL 17 with Alembic migrations
  0001–0005. Packages: `core` (settings, database, errors, logging, origin check, health),
  `auth` (accounts, sessions, email links, rate limits), `jobs` (the lifecycle, now owned by a
  user and charged in credits), `wallet` (the ledger, wallet routes, the development-only grant
  command), `payments` (M4 contract only: routes answer 501), and `providers.py` (mock and fal).
  A job moves through `audio_generating → audio_ready → video_submitting → video_generating →
  completed`, or to `failed`; every move is a compare-and-set, committed together with its ledger
  entry (§5.2).
- **Providers**: `mock` (free, offline) and `fal` (paid). Voice: MiniMax, Kokoro, or Gemini TTS for
  Punjabi. Video: `fal-ai/kling-video/ai-avatar/v2/standard`.
- **ffmpeg**: used today only by the mock provider (to make a still-image video) and by `ffprobe`
  to measure audio length. Required from M5 (D-019).
- **Frontend** (`frontend/`): React 19, Vite 8, TypeScript 7, React Router, TanStack Query.
  Screens: sign-up, log-in, confirm-email, forgot and reset password, the create flow with prices
  and the not-enough-credits state, wallet, account. A component library with tests.
- **Voice choice (M5.6) and My voices (M5.7)**: ten preset voices, the sample route and the
  command that makes one sample clip per preset and language, the spoken-script recording for
  Punjabi, the customer's cloned voices (§5.7), and `voice_options` in `GET /config` (§5.6). The
  Create screen shows the voice picker when `voice_options` is in `GET /config` (D-078). Task
  statuses are in `docs/tracker/tasks.json`.
- **Not present yet**: buying credits (M4), scripts library, banners, video history, consent,
  admin, deployment, CI.

The job state machine and its tests are the valuable part of the POC. The design keeps them and
adds users, money, scripts and banners around them (decision D-001).

## 3. System overview

```mermaid
flowchart LR
    U[Customer browser<br/>React app] -->|HTTPS, session cookie| API[Backend API<br/>FastAPI]
    U -->|Checkout popup| RZP[Razorpay]
    RZP -->|Signed webhook| API
    API -->|Create order, fetch payment| RZP
    API --> DB[(PostgreSQL<br/>users, sessions, wallet ledger,<br/>payments, scripts, templates, jobs)]
    API --> FS[(Media storage<br/>photos, audio, AI video,<br/>banner clips, final video)]
    API -->|Voice + video requests,<br/>status polling| FAL[fal.ai]
    API -->|Join clips| FF[ffmpeg<br/>on the same server]
    ADM[Admin browser] -->|HTTPS, admin session| API
```

One backend process serves the API, runs the poller that collects finished videos, and joins the
banners (D-009). PostgreSQL replaces SQLite (D-002). Media stays on local disk during development
(D-010).

### Backend modules (target layout)

| Module | Responsibility |
| --- | --- |
| `auth` | Sign-up, login, sessions, email verification, password reset, the "current user" dependency |
| `wallet` | The ledger: credit, hold, capture, release, adjust. The only code allowed to change a balance |
| `payments` | Razorpay orders, signature verification, webhooks, reconciliation |
| `scripts` | Each customer's script library |
| `templates` | The company's banner clips: add, list, retire |
| `jobs` | The existing lifecycle, now owned by a user, priced in credits, with the joining step |
| `providers` | fal.ai and mock (unchanged interface) |
| `media` | Measuring and joining video with ffmpeg; no paid calls |
| `admin` | Read views and audited manual adjustments |
| `core` | Settings, database session, error shape, logging, the origin check, health. Rate limits live in `auth` |

### Customer app screens (target layout)

How these screens look and behave is defined in [UX.md](UX.md): the design system, navigation
(a left sidebar on desktop, a bottom bar on phones), and the standards for validation, loading,
feedback and live state. Designs for each screen are on the design canvas linked there.

| Area | Screens |
| --- | --- |
| Auth | Sign up, log in, verify email, forgot and reset password |
| Home | Balance, "create a video", videos in progress, recent videos |
| Create | Photo → script (paste or pick) or a saved voice → banners (an "Add banners" switch, off by default; D-058) → consent → listen and see the price → generating → joining (only when banners were added) → result |
| Scripts | "My scripts": list, reuse, delete |
| Videos | History list and a detail page |
| Wallet | Balance, buy credits (Razorpay Checkout), transaction history |
| Account | Profile, change password, log out everywhere |
| Admin | Users, payments, ledger, manual adjustment, templates (admins only; optional screens, see MILESTONES M6) |

## 4. Data model

All money columns are integers: credits as whole credits, rupee amounts in paise. No floats (D-014).

| Table | Key columns | Notes |
| --- | --- | --- |
| `users` | id, name, email (unique, stored lower-case), password_hash, email_verified_at, role (`user`/`admin`), status, created_at; credit_name, credit_phone, credit_tagline (M5.8, migration 0017, D-085) | Name from the sign-up design |
| `sessions` | id, user_id, token_hash, expires_at, revoked_at | Only the hash of the session token is stored |
| `email_tokens` | id, user_id, purpose (`verify`/`reset`), token_hash, expires_at, used_at | Single use |
| `wallets` | user_id, balance_credits, reserved_credits | `CHECK (reserved_credits >= 0 AND balance_credits >= reserved_credits)` |
| `ledger_entries` | id, user_id, kind, credits (balance change), reserved_delta, balance_after, reserved_after, ref_type, ref_id, created_by, created_at | Append-only. `UNIQUE (kind, ref_type, ref_id)`. Hold, capture and release use the reference `job_id#attempt` (D-039) |
| `payment_orders` | id, user_id, razorpay_order_id (unique), amount_paise, price_paise, fee_paise, fee_gst_paise, credits, status (`created`/`paid`/`failed`), razorpay_payment_id (unique), created_at, updated_at, paid_at | Database checks: price = credits × 100; amount = price + fee + GST on the fee (D-060); a paid order names its payment |
| `webhook_events` | event_id (primary key), event_type, payload, received_at, processed_at | Dedupes Razorpay deliveries |
| `scripts` | id, user_id, language, text, text_hash, created_at, last_used_at, deleted_at | One live row per `(user_id, language, text_hash)` |
| `templates` | id, name, kind (`start`/`end`), clip_file, preview_file, duration_ms, has_audio, active, created_by | Company-supplied. Retired, never deleted, so past jobs keep their reference |
| `jobs` | existing columns + user_id, price_credits, approve_attempt (D-039), needs_review (built); script_id, start_template_id, end_template_id, ai_video_file, banners_applied, assembly_attempts, consent_version, consent_at, voice_from_job_id (D-043) (M5); voice_kind, voice_preset_id, voice_consent_version, voice_consent_at (M5.6, migration 0015); my_voice_id (M5.7, migration 0016); speaker_name, credit_name, credit_phone, credit_tagline, image_reframed (M5.8, migration 0017, D-083 to D-085) | `script` (the text) stays on the job as its own copy. A reused voice is copied to the new job (D-043). `voice_kind` is `preset`, `spoken` or `my_voice`; NULL means the default voice (§5.6, §5.7). Jobs made before 0015 keep NULL in all four M5.6 columns |
| `audit_log` | id, actor_user_id, action, target, detail, created_at | Admin actions and security events |

Available credits = `balance_credits − reserved_credits`.

### Ledger entry kinds

| Kind | Effect on balance | Effect on reserved | Written when |
| --- | --- | --- | --- |
| `purchase` | +N | — | A Razorpay payment is confirmed |
| `hold` | — | +N | The customer approves the audio |
| `capture` | −N | −N | The video is delivered |
| `release` | — | −N | The AI video fails, times out, or is refused |
| `adjustment` | ±N | — | An admin corrects a balance (audited, reason required) |
| `refund` | −N | — | A Razorpay payment is refunded |
| `grant` | +N | — | The developer-only command, development environment only (M3, T-306) |
| `voice_charge` | −N | — | The customer submits a job (D-038) |
| `voice_return` | +N | — | No voice reached the customer: it failed, came out empty, or its outcome is unknown (D-038, D-048) |

The uniqueness rule on `(kind, ref_type, ref_id)` means a payment can be credited once, a job's
voice charged once, and each approval attempt of a job (D-039) held, captured or released once,
even if the request, the webhook, or the poller runs twice.

## 5. Key flows

### 5.1 Buying credits

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as Backend
    participant R as Razorpay
    B->>A: POST /payments/orders {credits: 1000}
    A->>R: Create order (amount 102418 paise = ₹1,000 + ₹24.18 fee and GST, INR)
    A-->>B: our order id, Razorpay order id, public key id
    B->>R: Checkout popup, customer pays
    R-->>B: payment id, order id, signature
    B->>A: POST /payments/verify
    A->>A: Verify signature with OUR stored order id
    A->>R: Fetch payment: status captured? amount matches?
    A->>A: One transaction: mark order paid + ledger purchase +1000
    A-->>B: New balance
    R->>A: Webhook payment.captured / order.paid (signed)
    A->>A: Verify signature on raw body, dedupe by event id, same crediting step (no-op if done)
```

The customer buys 1,000 to 10,000 credits (D-059) and pays the credits' price plus a payment fee
grossed up so Razorpay's 2% + 18% GST leaves exactly the price: ₹1,024.18 for 1,000 credits, D-060, D-062), all computed by the server in paise; the order is created for that total
and only the credits bought are added to the wallet. A customer short of credits for a video can
top up from the review screen and return to the same video (D-061).

Rules, each traced to Razorpay's documentation (checked 2026-11-17):

- The amount is sent in paise. ₹500 is `50000`.
- The checkout signature is `HMAC-SHA256(order_id + "|" + payment_id, key_secret)`, computed with
  the order id **stored on our server**, not the one the browser sends back.
- The webhook signature is HMAC-SHA256 of the **raw** request body with the webhook secret, sent in
  `X-Razorpay-Signature`. The body must not be parsed before verification.
- Razorpay may deliver the same webhook more than once and out of order. Deliveries are deduped on
  the `x-razorpay-event-id` header.
- A `payment.failed` can be followed by a `payment.captured` for the same order (common with UPI),
  so a failed event never closes an order permanently.
- Credits are granted only when the payment status is `captured` and the amount equals the order
  amount. The browser's word is never enough.
- If the customer closes the tab before `/payments/verify` runs, the webhook still credits them. If
  the webhook is also missed, a reconciliation task asks Razorpay about orders still marked
  `created` or `failed` after 30 minutes (every 5 minutes, for up to 3 days; M4-PLAN). The webhook
  is optional (D-064): without its secret, reconciliation polls every minute for orders older
  than 2 minutes.

### 5.2 Generating a video and charging for it

| Step | Job status change | Wallet action | One database transaction? |
| --- | --- | --- | --- |
| Customer submits photo, script and banner choice | → `audio_generating` | `voice_charge` 10 credits (D-038). Refuse with HTTP 402 if fewer than 10 available | Yes |
| Voice generation fails | → `failed` | `voice_return` the 10 credits | Yes |
| Voice call outcome unknown (unexpected error, or a restart while generating) | → `failed`, flagged for review | `voice_return` the 10 credits: no voice reached the customer (D-048) | Yes |
| Voice comes out empty (no measurable length) | → `failed` | `voice_return` the 10 credits | Yes |
| Voice longer than the limit | → `failed`; voice kept for reuse in a new job (D-043) | Voice charge kept (D-040) | Yes |
| Customer starts a job with a saved voice from a failed job (M5) | → `audio_ready` directly | None: no new voice is made (D-043) | Yes |
| Voice is ready | → `audio_ready` | Price fixed: `ceil(audio seconds × rate)`, shown to the customer | — |
| Customer approves | `audio_ready` → `video_submitting`, approval attempt + 1 | `hold` the price under `job#attempt` (D-039). Refuse with HTTP 402 if not enough credits | Yes |
| Upload to fal.ai fails, or fal.ai definitely refuses | → `audio_ready` | `release` | Yes |
| Submission outcome unknown (timeout, crash mid-call) | → `failed`, flagged for review | `capture` (owner's decision on Q-19, D-005) | Yes |
| fal.ai accepts | → `video_generating` | Hold stays | — |
| AI video downloaded, no banners chosen | → `completed` | `capture` | Yes |
| AI video downloaded, banners chosen | → `video_assembling` | Hold stays | — |
| Joining succeeds | → `completed` | `capture` | Yes |
| Joining fails after retries | → `completed` without banners, flagged for review | `capture` (the paid AI video is delivered; see Q-17) | Yes |
| AI video fails or times out | → `failed` | `release` | Yes |

The invariant: **a job's status change and its ledger entry commit together or not at all.**

Each voice generation costs 10 credits (D-038, replacing D-015); voices are never limited in
number. The video price is 20 credits per second of voice (D-006), fixed when the voice is ready
and held at approval. Outside production, a customer may approve at most 50 videos a day (D-046).

### 5.3 Script library

- On the Create screen the customer pastes a script or picks one from "My scripts".
- A pasted script is saved to the library when the job is created. If the same customer has
  already saved identical text in the same language, no new row is made; "last used" is updated.
- The job stores its own copy of the text. Deleting a saved script, or the library changing
  later, never alters a past video (D-017).
- The existing checks still apply to every script, saved or pasted: length limit, language, and
  the rule that refuses a script written in another language's alphabet.
- A customer sees only their own scripts.

### 5.4 Banners and joining

- A template is a short video clip, about 2 to 3 seconds, of kind `start` or `end`. The company
  supplies them (D-018). When a clip is added it is measured with `ffprobe`; anything that is not
  a playable video within the length limit is refused. The length limit is a setting.
- Banners are off by default. The customer switches on "Add banners" (D-058) and then chooses a
  start banner, an end banner or both, each with "None" and playable previews. With the switch
  off, the video has no banners and the progress screen has no "Adding your banners" step. The
  choice can change until the audio is approved.
- After the AI video is downloaded, the `video_assembling` step:
  1. measures the AI video's picture size, frame rate and sound format;
  2. converts each chosen clip to match, adding silence if the clip has no sound;
  3. joins start clip + AI video + end clip into one MP4.
- The AI video itself is kept as `ai_video_file`; the joined file is what the customer downloads.
- Joining calls no paid service. It is therefore **safe to retry**, unlike a fal.ai submission: a
  failed attempt is retried, and a job found in `video_assembling` after a restart is run again.
- Banner seconds add nothing to the price (D-020).

### 5.4a Brand cards and portrait-only videos (M5.8)

Since D-066/D-067 the opening, the corner emblem and the closing are made from the customer's own
banner image (its job keeps a copy). D-083 sets their look, from the owner's reference video:

- **Opening card (2.0 s):** navy background, faint circles drifting outward, the banner image
  settling into the centre.
- **During the speech:** only the banner image, top-right (the emblem; unchanged).
- **Closing card (4.0 s):** the banner image, the speaker's name (typed at approval,
  `ApproveIn.speaker_name`, optional) and the account's credit line ("Created by: name · phone",
  set once on the Account page through `GET`/`PUT /api/v1/account/credit`, D-085). The job copies
  the credit at approval. Card text is English letters only for now (R-101).
- The cards are drawn by `media/branding.py` (Pillow frames piped to ffmpeg, bundled Noto Sans,
  D-086) at the AI video's measured size and frame rate; `joining.compose` crossfades them in
  (0.4 s) and out (0.5 s) as before.
- **Portrait only (D-084):** at upload a photo is turned upright (EXIF) and, if it is wider than
  0.85 x its height, extended to 3:4 by `provider.reframe_portrait` before the voice is charged
  (mock: the whole photo on a blurred canvas; fal: refused until a model is approved, R-102). The
  job records `image_reframed`; the review step shows the photo from `GET /jobs/{id}/image`.
- `backend/scripts/brand_samples.py` runs the same card and joining code over a folder of videos.

### 5.5 Forgotten password

The owner asked for this on 2026-11-17 (Q-22). It is built in M2 with the rest of login (T-203,
T-210); the screens are on the design canvas under "Password reset".

1. The customer enters their email on the forgot-password screen. `POST /auth/password/forgot`
   always answers the same way, whether or not an account exists, so the screen cannot be used
   to discover who has an account. It is rate-limited per email and per network address.
2. If an active account exists, the server creates a reset token: 32 random bytes, of which only
   a hash is stored in `email_tokens` (purpose `reset`), expiring in 30 minutes. Asking again
   cancels any earlier unused reset token. The email holds a link to `/reset-password` with the
   token. In development the email is printed to the server log instead of sent.
3. The reset page reads the token, removes it from the address bar, and sends no referrer, so
   the token does not linger in history or leak to another site.
4. `POST /auth/password/reset` with the token and the new password: if the token is known,
   unused and in date, the new password is checked by the same rules as sign-up, stored as an
   Argon2id hash, the token is marked used, every session of that user is revoked, an audit
   entry is written and a "your password was changed" email is sent. The customer then logs in.
5. An unknown, used or expired token gets error code `reset_link_invalid`, and the screen offers
   to send a new link. The response never says which of the three it was.

### 5.6 Choosing a voice

The voice kind is stored on the job (`voice_kind`, §4). Besides the default voice, M5.6 (R-89,
R-91, R-92; D-071 to D-076) adds a preset voice and a spoken script. Every kind costs the same
10 credits for the voice step (D-038).

| Voice kind | `voice_kind` | What speaks the script | Status |
| --- | --- | --- | --- |
| Default voice | NULL | The language's usual voice: the `voice` setting (MiniMax or Kokoro), or Gemini TTS for Punjabi | Unchanged |
| Preset voice | `preset` | Gemini TTS (`gemini_model`) with the chosen preset's voice | Backend built |
| Spoken script | `spoken` | The customer's own recording, used as the job's audio. Punjabi only | Backend built |
| My voices (cloning) | `my_voice` | The customer's cloned voice (§5.7) | Built in M5.7 (D-079); refused with 422 `voice_not_available` while cloning is off |

**The catalogue.** `voice_presets` in `config.py` lists ten voices: female Kore, Zephyr, Aoede,
Leda and Despina; male Puck, Charon, Fenrir, Orus and Achird. Each has an id, a name, a gender and
the provider's voice name. Every preset is offered in every language in `languages` (English,
Hindi, Punjabi). `GET /config` returns them under `voice_options`, with each preset's gender, its
languages and the languages that already have a sample clip on disk.

**What the customer picks.** The designed Create step is: a gender, then a voice of that gender,
then Play sample; in Punjabi, the customer may instead record their own voice. The Create screen
shows this step (M5.7, D-078) when `voice_options` is in `GET /config`. The designs are on the
canvas (T-574, T-575, T-578). The parts below are what the API provides for that step.

**Sample.** `GET /api/v1/voice-presets/{preset_id}/sample?language=` (login required) returns the
stored WAV clip for that preset and language. It never calls the provider. An unknown preset or
language gets 404 `voice_not_available`; a clip that has not been made gets 404 `sample_not_found`.
Each clip speaks one fixed sentence per language (`voice_sample_texts`), not the customer's script.
Clips are made once by `uv run python -m app.voice_presets.make_samples`. The command makes each
missing clip with one provider call and skips clips already on disk. With a paid provider it
refuses to run, when any clip is missing, unless `--confirm-paid-run` is given. It also refuses
while clips already exist, since they may be mock tones, unless `--replace` is given, which makes
every clip again. A failed clip is reported with its reason. In mock mode the clips are tones.

**Preset voice.** `POST /jobs` with `voice_kind=preset` and a `voice_preset_id` from the catalogue
creates the job as usual. The 10-credit charge, the job row and `voice_kind` / `voice_preset_id`
are committed together. The voice step then calls the provider with the preset's voice. With the
fal provider that is `gemini_model` with the text, the voice name, the language code from
`preset_language_codes` (for example "Hindi (India)") and output `wav`. The default voice takes the
same path as before. An unknown or missing preset id is refused with 422 `voice_not_available`
(field `voice_preset_id`), before anything is charged.

**Spoken script (Punjabi only).** `voice_kind=spoken` replaces the voice step with the customer's
recording. In a language not in `spoken_languages` it is refused with 422 `voice_not_available`.
Otherwise these are checked, in this order:

1. `voice_consent` is true. This is a second checkbox, separate from the photo consent, with the
   text in `voice_consent_text`: "This is my own voice, and I agree to it being sent to our video
   provider to make this video." Otherwise 422 `voice_consent_required`.
2. `voice_consent_version` equals the current version (`2026-11-17`). Otherwise 422
   `voice_consent_outdated`.
3. `voice_recording` is present and at most `max_recording_mb` (10 MB). It is checked and converted
   by `prepare_recording`: it must contain an audio stream and is converted to mono 16-bit WAV at
   24 kHz. Its length after conversion must be at least `min_recording_seconds` (2 s) and at most
   `max_audio_seconds`. A recording that is refused is 422 with the field `voice_recording` and one
   of the codes `recording_too_large`, `recording_not_audio`, `recording_too_short` or
   `recording_too_long`. A request with no `voice_recording` file is 422 `validation_error` with
   the same field. If ffprobe or ffmpeg is not installed on the server, the request gets 503
   `recording_unavailable` instead, and nothing is charged or stored. Only audio containers
   (`FORMAT_WHITELIST` in `recording.py`) may be opened, so a playlist or an image is refused.

All of these run before anything is charged or stored. The photo and the converted recording are
written to the job's folder, and that folder is removed if the database step fails. The job row,
its script (saved to the library as in §5.3) and the 10-credit voice charge are committed in one
transaction. The job starts at `audio_ready`, with the recording as its audio and its video
price calculated from the measured length with the rule in §5.2. No provider call is made and no
background task starts. The consent version and time are stored on the job. From approval onward
the job follows §5.2.

**Failure handling.**

| Case | Result |
| --- | --- |
| A preset is no longer in the catalogue when its voice is made | No provider call. The job fails, the 10 credits are returned, and the customer is asked to choose another voice |
| A preset voice fails | The same as any generated voice (§5.2): a clear failure returns the 10 credits; an unknown outcome returns them and flags the job; a voice longer than the limit keeps its charge |
| A spoken recording is refused | Nothing is charged or stored |
| Backend restarts while a preset voice is being made | Startup recovery is unchanged (§8): the job fails, is flagged, and its 10 credits are returned |
| Backend restarts with a spoken-script job | Nothing to recover. The job is already at `audio_ready` and makes no provider call |

### 5.7 My voices (cloning)

M5.7 (R-93, D-078, D-079) lets a customer clone their own voice once and use it in later jobs. It
is built and tested on the mock provider only. The live provider has not been run, so the points
under "Not verified" below apply.

**Limits.** Up to 5 voices per account (`max_cloned_voices`). A voice counts while it is not
deleted and not `failed`, so `cloning`, `ready` and `needs_review` voices count. Clone languages
are English and Hindi (`clone_languages`); MiniMax's `language_boost` has no Punjabi (D-079). A
voice can be used only in a job whose language it was made for; otherwise 422
`voice_not_available`.

**Flow.**

1. The customer reads the paragraph in `clone_sample_texts` aloud in the browser, for at least
   `min_clone_seconds` (10 s) and at most `max_clone_seconds` (60 s). The upload is limited to
   `max_recording_mb` (10 MB) and is checked and converted as in §5.6.
2. `POST /api/v1/my-voices` takes `name` (1 to 40 characters), `sample`, `voice_consent` (must be
   true) and `voice_consent_version` (must equal the current version). The checks run in this
   order: consent, consent version, confirmed email (403 `email_not_verified`), name, the cap,
   the sample. Then the charge and the new voice row are written in one transaction. The answer
   is 202 with status `cloning`.
3. A background task makes the clone. The sample goes to `fal-ai/minimax/voice-clone` with noise
   reduction and volume normalisation. The `custom_voice_id` in the answer is kept. One speech
   call then speaks `clone_lock_in_text` (in the first clone language, English) in the new
   voice, so the provider keeps it. That clip is stored as the preview, and the raw sample file is
   removed.
4. The dialog polls `GET /api/v1/my-voices/{id}` every 2 s until the status leaves `cloning`.
   A `ready` voice can be chosen in the picker for its language. `GET /api/v1/my-voices/{id}/preview`
   serves the preview clip once the voice is `ready`. The My voices list refreshes every 2 s while
   a voice is `cloning` and every 30 s while one is `needs_review`, so a voice the reconciler
   recovers shows as Ready without a reload.
5. A job with `voice_kind=my_voice` and `my_voice_id` sends the script to the speech model with
   the voice's saved provider id (`provider_voice_id`) as `custom_voice_id`; the fal provider puts
   it in `voice_setting.voice_id` of `fal-ai/minimax/speech-02-hd`.

**Statuses.**

| Status | Meaning | Shown to the customer as |
| --- | --- | --- |
| `cloning` | Being made. The 150 credits are already taken | Being made |
| `ready` | Can be chosen for a job | Ready |
| `failed` | The provider refused the clone clearly. The 150 credits are returned | Could not be made, with the reason |
| `needs_review` | The outcome is unclear, or the clone exists but its lock-in or preview could not be stored. The charge is kept | Being checked |

**Charge and refund.**

- The charge is 150 credits (`clone_price_credits`), taken in the same transaction that inserts
  the voice row. If the balance is short, nothing is stored and the answer is 402
  `insufficient_credits`.
- A clear failure (`ProviderError`) moves the voice to `failed`, and the 150 credits are returned in
  the same transaction. A clear failure is: the upload fails, the clone request is refused with a 4xx
  when it is submitted, or fal reports the submitted request as finished with an error or refuses the
  result with a 4xx other than 408/409/429 (T-596; whether fal bills these is Not verified, R-94).
- After the request is submitted, any error while checking its status, a 408/409/429/5xx on the
  result, or the timeout (`voice_timeout_seconds`, with a best-effort cancel) is an unknown outcome.
- An unknown outcome (any other error, or a clone answer with no voice id), a failed lock-in, or a
  failed preview write moves the voice to `needs_review`. The charge is kept. A voice id that came
  back is stored for staff.
- A clone is never retried automatically. The clone and return ledger entries are each written
  once per voice.
- A job that uses a ready voice pays the usual 10-credit voice charge, as every voice does (D-038).
- Deleting a voice moves no money. A voice still `cloning` cannot be deleted: 409 `voice_busy` (T-596).

**Shutdown.** Before the database closes, shutdown waits up to 10 s for clones in progress, then
cancels the rest; recovery below handles them (T-596).

**Restart recovery.** At startup (`main.py`), every voice still at `cloning` moves to
`needs_review` with a message that making it was interrupted. Its charge is kept, and it is not
cloned again. Recovery only changes the row: it does not remove a sample file left on disk.

**Reconciliation (US-042, D-088).** Every 30 s the server looks at `needs_review` voices and never
submits a clone again:

- A voice with only a provider request id (`provider_request_id`, saved as soon as fal queued the
  clone) is polled once per run. Finished with an error, or refused with a 4xx other than
  408/409/429: `failed` and the 150 credits are returned, once. Done: the voice id is saved.
  Anything else: it stays as it is.
- A voice with a provider voice id but no preview gets one paid speech call to make the preview;
  on success it becomes `ready`. That call is made at most `clone_preview_recovery_max_attempts`
  times (2) per voice. Each try is counted in `preview_recovery_attempts` before the call, so a
  crash mid-call also counts. After the last try the voice stays `needs_review` for staff.
- A voice with neither id is left for staff.

**Staff command.** `uv run python -m app.my_voices.staff` never calls the provider. Exit 0 means
done, 1 means nothing changed, 2 means refused.

- `list`: voices at `needs_review` or still `cloning`, oldest first, with whether the charge was
  returned.
- `refund <id>`: a `needs_review` or `failed` voice becomes `failed` and 150 credits are returned.
  Only once: a second refund writes nothing.
- `mark-ready <id> --voice-id <provider id>`: a `needs_review` voice becomes `ready`. The id is
  taken from the provider's dashboard. A voice marked this way has no preview clip.
- `mark-failed <id>`: a `needs_review` voice becomes `failed` and the charge is kept, so a refund
  is a separate step.

**Switch.** `AVATAR_CLONING_ENABLED` is `true` or `false`. Unset, it is on only when
`AVATAR_PROVIDER` is `mock` (the default). With the real provider it is therefore off until
`true` is set. Any other value stops the settings from loading. When it is off, `/my-voices`
answers 404, `voice_options.clone` is null (so the frontend does not show My voices), and a
`my_voice` job is refused with 422 `voice_not_available`.

**Clone consent.** Cloning has its own consent text (`clone_consent_text`) and version
(`clone_consent_version`, `2026-11-18`), separate from the photo and recorded-voice consents. The
customer must tick it in the dialog. The server refuses a missing tick (422
`voice_consent_required`) or an old version (422 `voice_consent_outdated`). The version and time
are stored on the voice row. The text tells the customer that the provider may keep its copy after
the voice is deleted here.

**Deletion (Q-23).** `DELETE /api/v1/my-voices/{id}` sets `deleted_at` and removes our folder for
the voice (sample and preview). The provider's copy is not deleted, because no documented way to
delete it was found. The owner accepted this on 2026-11-18: deleting a voice deletes our copy only,
and the customer is told so. A job that used a deleted voice keeps its record, and the voice's name
is still shown on it.

**Checked on fal.ai's model pages on 2026-12-11 (read only, not run).**

- `fal-ai/minimax/voice-clone`: input `audio_url` (a sample of at least 10 s), optional
  `noise_reduction` and `need_volume_normalization`; output `custom_voice_id`; $1.50 per clone.
- A clone not used with a speech endpoint within 7 days is deleted; the lock-in call covers this.
- `fal-ai/minimax/speech-02-hd`: `language_boost` lists Hindi and not Punjabi, so cloned voices
  are English and Hindi only (D-079). For Punjabi in their own voice a customer records the script
  (§5.6). $0.10 per 1,000 characters.

**Not verified — requires documentation review, execution, or live integration testing (R-94).**

- The speech model accepts a cloned voice id as `voice_setting.voice_id`. The speech-02-hd page
  has no custom-voice field and calls `voice_id` a "predefined voice ID" (`providers.py`; D-079).
- fal treats a 4xx as a definite refusal, and whether it bills a refused clone (`providers.py`).
- A cloned voice sounds acceptable in English and in Hindi (R-94).
- The real fal code path is covered only by tests with a fake fal client
  (`tests/test_m57_provider.py`, and `test_fal_provider_path_record_clone_save_id_then_speak_a_script`
  in `tests/test_m57_my_voices.py`): they show what our code sends, not what fal accepts.
- The owner-run live test (about $1.60: one clone and two speech calls, D-079; task T-599) has not
  been run.

## 6. API surface (proposed)

All routes except `GET /healthz` sit under `/api/v1`. The existing `/api/...` routes move there in milestone M1.
Errors use one shape: `{"detail": "<message for the user>", "code": "<machine_code>"}`. An input
error may add `"fields": {"<field>": "<message>"}` so the message can be shown under the field it
belongs to (D-029).

Contract-first: each milestone from M2 starts with a task that writes that milestone's routes
into the OpenAPI document before backend or frontend work begins.

| Area | Routes |
| --- | --- |
| Auth | `POST /auth/signup`, `POST /auth/login`, `POST /auth/logout`, `POST /auth/logout-all`, `GET /auth/me`, `POST /auth/verify-email`, `POST /auth/verify-email/resend`, `POST /auth/password/forgot`, `POST /auth/password/reset/check`, `POST /auth/password/reset`, `POST /auth/password/change` (M2 contract in [M2-PLAN.md](M2-PLAN.md)) |
| Wallet | `GET /wallet`, `GET /wallet/transactions` |
| Payments | `GET /payments/quote?credits=N` (price, fee, total; D-060), `POST /payments/orders {credits}` (D-047), `GET /payments/orders/{id}`, `POST /payments/verify`, `POST /webhooks/razorpay`; development and mock mode only: `POST /payments/mock/complete` (D-042). Contract in [M4-PLAN.md](M4-PLAN.md) |
| Scripts | `GET /scripts`, `GET /scripts/{id}`, `DELETE /scripts/{id}` |
| Templates | `GET /templates`, `GET /templates/{id}/preview` |
| Voice presets | `GET /voice-presets/{preset_id}/sample?language=` (login required; the stored clip, never a provider call; §5.6) |
| My voices | `GET /my-voices`, `POST /my-voices` (multipart `name`, `sample`, `voice_consent`, `voice_consent_version`; 202), `GET /my-voices/{id}`, `GET /my-voices/{id}/preview`, `DELETE /my-voices/{id}` (login; own voices only; 404 while cloning is off; §5.7) |
| Jobs | `POST /jobs` (script text **or** script id; optional start and end template ids; M5.6 voice fields `voice_kind` (`preset`, `spoken`, or `my_voice`, §5.7), `voice_preset_id`, `voice_recording` (file), `voice_consent`, `voice_consent_version`; §5.6), `GET /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/approve`, `GET /jobs/{id}/audio`, `GET /jobs/{id}/video` |
| Config | `GET /config` (provider, limits, languages, credits per second, voice price, payment mode, public Razorpay key id, purchase limits in credits; `voice_options` with the preset catalogue, sample sentences and spoken-voice rules, §5.6) |
| Admin | `GET /admin/users`, `GET /admin/payments`, `GET /admin/ledger`, `POST /admin/wallets/{user_id}/adjust`, `POST /admin/templates`, `PATCH /admin/templates/{id}` |
| Ops | `GET /healthz` |

Frontend types are generated from the OpenAPI document (D-011), so the two cannot drift silently.

## 7. Security and privacy

| Concern | Design |
| --- | --- |
| Passwords | Argon2id hashes. Never logged |
| Sessions | Random opaque token in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie. Hash stored server-side, so a session can be revoked |
| Cross-site requests | `SameSite` cookie plus an `Origin` check on every state-changing request |
| Access control | Every job, media file, script, wallet and payment query is filtered by the logged-in user. Another user's resource returns 404 |
| Brute force | Rate limits on login, sign-up, password reset and email resends (D-035). Voices are not limited (D-046); outside production, video approvals are capped at 50 a day |
| Uploads | Photos are re-encoded, as the POC does today. Banner clips come only from admins and are measured before being accepted |
| Scripts | Personal content: same access rule and retention policy as photos; never written to logs |
| Payments | No card data touches our servers; Razorpay Checkout handles it. Secrets only in environment variables |
| Webhooks | Signature verified on the raw body before anything else. Unsigned requests get 400 and are not stored |
| Likeness consent | A required checkbox on Create, before the voice is made (D-045); the consent text version and time are stored on the job (wording: Q-11) |
| Recorded voice | Own voice only (D-073): a second required checkbox, separate from the photo consent. Its version and time are stored on the job. No recording is accepted without it (§5.6) |
| Recording files | `ffprobe` checks the upload before `ffmpeg` converts it. Both run with argument lists, never a shell string. Temporary files are kept in a temporary folder that is removed afterwards |
| Sample clips | The file path is built only from catalogue values (preset id and language), never from request text. The route needs a login and never calls the provider |
| AI disclosure | The interface labels every output as AI-generated |
| Audit | Admin actions, template changes, logins, password changes and balance adjustments go to `audit_log` |
| Secrets | `FAL_KEY`, Razorpay key secret, webhook secret, session secret: environment only, never committed, never sent to the browser |

## 8. Failure and recovery

| Failure | Behaviour |
| --- | --- |
| Backend restarts during video generation | Existing: the poller resumes by fal.ai request id |
| Backend restarts during a paid submission | The job fails, is never retried, is flagged, and the hold is captured (Q-19, D-005) |
| Backend restarts while the voice is being made | The job fails, is flagged, and the 10 credits are returned (D-048) |
| Backend restarts during joining | The joining step runs again; it costs nothing to repeat |
| Joining keeps failing | The customer gets the AI video without banners, is charged, and is told; the job is flagged |
| A chosen template is retired before the job finishes | The job still uses it; retiring only hides it from new choices |
| Customer pays but closes the tab | Webhook credits the wallet |
| Webhook never arrives | Reconciliation asks Razorpay about stale orders |
| Webhook arrives twice | Second delivery is a no-op (event id + ledger uniqueness) |
| Two approvals at the same instant | One wins the compare-and-set; the other gets 409. One hold |
| Two purchases or approvals racing on one wallet | The wallet row is locked for the transaction; the `CHECK` constraint is the last line of defence |
| fal.ai balance runs out | fal.ai refuses the request; the hold is released; the customer sees "temporarily unavailable" |
| A preset is removed from the catalogue after its job was made | The job fails before any provider call; the 10 credits are returned (§5.6) |

## 9. What this design does not include

Deferred (documented, not built now): self-service refunds, credit expiry, teams and
organisations, coupons, more languages, regenerating a voice or video inside the same job (a
saved voice is reused in a new job instead, D-043), cancelling a generation, customer-uploaded or customised banners, editing or sharing saved
scripts, a mobile app, running several backend instances, single sign-on.

Voice cloning, "My voices" (R-93, D-079), is built in M5.7 on the mock provider. With the real
provider it is off until the owner turns it on (§5.7). The customer's own voice in Punjabi is a
spoken script, not a clone (§5.6).

Out of scope: converting credits back to money, payment gateways other than Razorpay.

## 10. Verification status of external facts

Where a row says "Not verified", the full statement from the parent CLAUDE.md applies:
*Not verified — requires documentation review, execution, or live integration testing.*

| Fact | Status |
| --- | --- |
| Razorpay order amount in paise; checkout returns payment id, order id, signature; signature formula | Checked against Razorpay documentation 2026-11-17. Not run |
| Razorpay webhook signature on raw body; event id header for dedupe; ordering not guaranteed | Checked against Razorpay documentation 2026-11-17. Not run |
| Razorpay webhook retry schedule and required response time | Checked 2026-11-17 ([RAZORPAY-FACTS.md](RAZORPAY-FACTS.md)): any 2xx within 5 seconds; retries for 24 hours. Exact intervals not verified |
| Video model price $0.0562 per second of output; inputs are image URL + audio URL | Checked on the fal.ai model page 2026-11-17 |
| Video model limits on audio length and image size | fal.ai states none. Kling's own API documentation (checked 2026-11-17, [FAL-VIDEO-FACTS.md](FAL-VIDEO-FACTS.md)): audio 2–300 s, photo ≥ 300 px, ratio 1:2.5 to 2.5:1, ≤ 10 MB. We use 60 s (D-056) and the photo rules (D-057). Not verified live |
| Video model output: picture size, frame rate, sound format | Not verified. The design measures each video instead of assuming |
| The model keeps the face consistent; output quality is acceptable | Not verified. Can only be judged from live output, against criteria the owner has yet to set (Q-18) |
| How fal.ai reports and bills failed generations | Not verified |
| fal.ai result links expire | Not verified. Not relied on: files are downloaded at once |
| fal.ai offers a balance or usage API | Not verified. Not found on the page checked |
| fal.ai queue webhooks exist, signed with ED25519 | Checked 2026-11-17; not used in this design (D-008) |
| MiniMax voice works live | Recorded in `backend/app/core/config.py` as run on 2026-11-16; not re-run by this review |
| The video model works live end to end | Not verified. The README says the fal.ai integration has not been run live |
| Joining real model output with banner clips works | Not verified |
| GST treatment of credit sales; whether a closed wallet needs registration | Not verified. Needs an accountant and a lawyer (Q-03, Q-12) |
| Gemini TTS request fields, the ten preset voice names and the language codes used for preset voices | Checked on fal.ai's model page 2026-11-17 (the comment in `providers.py`). Not run live |
| Punjabi is a Preview language in Gemini TTS | Verified at Google (Gemini-TTS page, read 2026-11-17). Not checked on fal.ai |
| Preset voices sound right, and a preset speaks Punjabi on the real provider | Not verified — requires documentation review, execution, or live integration testing |
| The sample clips with the real provider | Not made by engineering (D-076). Until the owner runs the command with the real provider, the stored clips are mock tones (D-074) |
| Browser recordings are read and converted correctly | Not verified. The tests use generated audio, not real browser recordings; the Ogg case is skipped because the local ffmpeg has no Vorbis encoder (tracker T-573) |
