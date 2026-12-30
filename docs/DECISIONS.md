# Decision Log — Frameforge

Every decision records the five parts the parent [CLAUDE.md](../CLAUDE.md) §2 asks for: the
choice, the alternatives considered, the reason, the trade-off, and how it will be validated.

A decision has one of four statuses:

- **Confirmed** — stated or approved by the owner. A proposal becomes Confirmed only when the owner
  approves it; engineering never marks its own proposal Confirmed. D-001, D-002, D-011, D-012 and
  D-022 were confirmed when the owner approved the M1 plan on 2026-11-17.
- **Proposed** — recommended by engineering; becomes Confirmed when the owner approves these docs.
- **Needs owner** — affects cost, privacy, security, consent or core behaviour, so it waits for
  the owner's answer to the linked question in [tracker/questions.json](tracker/questions.json).
- **Superseded** — replaced by a later decision, named in the status line. Kept for history.

A note in brackets after the status word (for example "Confirmed (owner answered Q-19)") is
allowed; the tracker records only the word.

When a decision changes, add a new entry that supersedes the old one; do not rewrite history.
[tracker/decisions.json](tracker/decisions.json) is rebuilt from this file by
`python3 docs/tracker/sync.py`; never edit it by hand.

---

## D-001 — Evolve the POC in place; do not rewrite

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** Keep FastAPI, React, the job state machine and its tests. Add users, wallet and payments around them.

**Alternatives:** Start a new codebase on a different stack (for example Next.js + NestJS, or Django).

**Why:** The existing compare-and-set job lifecycle already prevents duplicate paid requests and survives restarts, and its tests pass in mock mode. That is the hardest part to get right. A rewrite would discard it for no requirement we have.

**Trade-off:** We inherit a single-file frontend and a hand-written SQLite store, both reworked in M1.

**Validation:** The existing backend tests pass unchanged in behaviour after each M1 task.

---

## D-002 — PostgreSQL replaces SQLite, with SQLAlchemy 2 and Alembic

**Status:** Confirmed · 2026-11-17 · Area: backend

**Choice:** PostgreSQL for all data. SQLAlchemy 2 for access, Alembic for migrations.

**Alternatives:** Stay on SQLite; MySQL.

**Why:** A wallet needs several writers working safely at once: a payment webhook, an approval and the poller can all touch one wallet in the same second. PostgreSQL gives row locks, `CHECK` constraints that hold under concurrency, and standard backups. SQLite allows one writer at a time and the POC guards it with a process-wide lock.

**Trade-off:** Developers need a local PostgreSQL. Tests need a database instead of a temporary file.

**Validation:** The existing job tests pass against PostgreSQL (task T-103).

---

## D-003 — First-party login with server-side sessions

**Status:** Confirmed (owner chose email and password, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** Email and password. Passwords hashed with Argon2id. A random session token in an `HttpOnly`, `Secure`, `SameSite=Lax` cookie, with only its hash stored in the database. Email verification and password reset by emailed single-use link.

**Alternatives:** Tokens (JWT) kept in browser storage, rejected because script injection can steal them and they cannot be revoked. A hosted identity service (Auth0, Clerk, Cognito, Supabase Auth): less security code to own, but a cost per user and a second system holding customer data. Phone number + OTP: needs an SMS provider and sender registration, which has not been verified. Google sign-in only: smallest build, but excludes customers without a Google account.

**Why:** A session in a cookie the page's scripts cannot read is the simplest design that resists token theft and supports "log out everywhere". Keeping identity in our own database keeps ownership checks beside the wallet they protect.

**Trade-off:** We own password storage, reset flows and brute-force protection, and need an email provider (Q-04).

**Validation:** The access-control test matrix (T-206) and a security review (T-701).

---

## D-004 — The wallet is an append-only ledger plus a locked balance row

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Every change to credits is a new row in `ledger_entries`; rows are never updated or deleted. Each user has one `wallets` row with `balance_credits` and `reserved_credits`. Any change locks that row, writes the ledger entry and updates the row in one transaction. A database `CHECK` forbids a negative available balance. `UNIQUE (kind, ref_type, ref_id)` makes each payment and each job step count once.

**Alternatives:** A single balance column with no history (cannot be audited). Summing the ledger on every read (correct, but needs its own locking and slows over time).

**Why:** Money needs a complete history that can be checked: the stored balance must always equal the sum of the ledger. The uniqueness rule makes "did we already credit this payment?" something the database enforces.

**Trade-off:** Two places hold the balance (the row and the ledger), so a test must prove they always agree.

**Validation:** A test runs many approvals and purchases at once and asserts no overspend and balance = sum of ledger (T-305).

---

## D-005 — Hold at approval, capture on completion, release on failure

**Status:** Confirmed (owner answered Q-19, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Credits are reserved when the customer approves the audio, taken when the video is delivered, and returned when it clearly fails (fal.ai refuses it, errors, or times out). The job status change and the ledger entry are written in one transaction. **When a paid request's outcome is unknown** (the request to fal.ai was cut off and we cannot tell whether it was accepted), **the held credits are captured** (the customer is charged), the job is marked failed and flagged for staff. Owner's decision, 2026-11-17.

**Alternatives:** Charge at approval and refund on failure: the balance visibly drops and returns, and a crash between the two leaves the customer out of pocket. Charge on completion only: two jobs approved together could each pass the balance check and overspend.

**Why:** A hold stops overspending at once without taking credits for something not yet delivered. It maps one-to-one onto status changes the POC already has.

**Trade-off:** In the unknown-outcome case the customer pays for a video they did not receive. This is rare (a cut-off request), but it will cause complaints; staff can review flagged jobs and return credits by an audited adjustment (M6).

**Validation:** One test per row of the charging table in HLD §5.2, each asserting the job status and the ledger together.

---

## D-006 — Price is credits per second of AI audio, fixed before approval

**Status:** Confirmed (owner answered Q-01, 2026-11-17: 20 credits per second, so 600 credits for a 30-second video) · 2026-11-17 · Area: both

**Choice:** `price = ceil(audio seconds × credits_per_second)`, with `credits_per_second = 20` as a setting. The price is computed once when the voice is ready, stored on the job, shown to the customer, and that stored value is what is held and captured.

**Alternatives:** A flat price per video (a 5-second video would cost the same as a 30-second one while the fal.ai cost differs sixfold). Price tiers by length.

**Why:** fal.ai bills the video model per second of output ($0.0562 per second, checked 2026-11-17), so a per-second price keeps the margin steady. Storing the price on the job means a later rate change never alters a job in flight.

**Trade-off:** The customer only learns the exact price after the voice is generated; before that they see an estimate.

**Validation:** Tests that the held and captured amounts equal the stored price, including after the rate setting changes.

---

## D-007 — Razorpay is the payment gateway; ₹1 paid = 1 credit

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** Customers pay through Razorpay. Each rupee paid adds one credit after the transaction completes.

**Alternatives:** None considered; stated by the owner.

**Why:** Owner requirement (R-02, R-03).

**Trade-off:** Tax on top of the credit amount is undecided (Q-03).

**Validation:** A purchase of N rupees in Razorpay test mode adds exactly N credits (T-407).

---

## D-008 — Keep polling fal.ai for results; do not adopt fal.ai webhooks yet

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Keep the existing poller.

**Alternatives:** fal.ai queue webhooks (documented, signed with ED25519).

**Why:** Polling is already built, mock-tested and survives restarts. Webhooks need a public address (not available in local development), key fetching and signature checks, and would still need polling as a fallback because results expire.

**Trade-off:** One status request to fal.ai per in-flight video every few seconds.

**Validation:** The existing restart and polling tests keep passing. Revisit if polling volume becomes a measured cost.

---

## D-009 — One backend process with an in-process poller, through launch

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Run a single backend instance. The poller and the banner-joining step run inside it.

**Alternatives:** A separate worker with a job queue (Celery, RQ, Arq).

**Why:** Nothing known about load needs a second process, and a queue adds a broker to run and monitor. Correctness does not depend on this choice: status changes are compare-and-set in the database.

**Trade-off:** One process is a single point of failure, and video joining shares its CPU with the API. Do not run two instances without first adding a way for pollers to claim jobs.

**Validation:** The restart tests. Measure joining time during M5 to confirm it does not stall the API.

---

## D-010 — Media stays on local disk behind authorised endpoints until hosting is chosen

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Keep files on local disk during development. Serve them only through endpoints that check the job's owner. Move to object storage in M7 once the hosting target is known (Q-07).

**Alternatives:** Adopt S3-compatible storage now.

**Why:** The storage product depends on where we host, which is undecided. Choosing now would be a guess. The security requirement (only the owner can fetch) is met either way.

**Trade-off:** Storage code is touched twice. Local disk is not acceptable for production; nothing is deployed on it.

**Validation:** The access-control test matrix covers every media route (T-206).

---

## D-011 — Frontend: keep React + Vite + TypeScript; add routing, server-state caching and generated API types

**Status:** Confirmed · 2026-11-17 · Area: frontend

**Choice:** React Router for pages. TanStack Query for fetching, caching and polling. API types generated from the backend's OpenAPI document. Plain CSS with shared design tokens; no component kit.

**Alternatives:** Next.js (server rendering is not needed for a logged-in app). Redux (almost all our state is server data). A component kit such as MUI (heavy for a small number of screens).

**Why:** The app grows from one screen to about fifteen and needs routing, guarded pages and consistent loading and error handling. Generated types make the backend contract the single source of truth.

**Trade-off:** Three new dependencies to keep current.

**Validation:** Exact package versions and their APIs are checked at install time in M1; none are assumed here.

---

## D-012 — One API version prefix and one error shape

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** All routes under `/api/v1`. Every error is `{"detail": "<message for the user>", "code": "<machine_code>"}`. HTTP 401 means not logged in, 402 not enough credits, 403 not allowed, 404 not found or not yours, 409 wrong state, 422 invalid input, 429 too many requests.

**Alternatives:** Keep unversioned `/api` routes and FastAPI's default error bodies.

**Why:** The frontend already reads `detail`; adding `code` lets it react to specific cases without matching on message text.

**Trade-off:** Every existing route and the frontend client change once, in M1.

**Validation:** A test asserts every error response matches the shape (T-104).

---

## D-013 — Docs in the repository are the source of truth; the dashboard displays them

**Status:** Proposed · 2026-11-17 · Area: both

**Choice:** Design lives in `docs/*.md`. Status lives in `docs/tracker/*.json`. The tracking dashboard displays a copy of those JSON files.

**Alternatives:** Track in an external tool (Linear, Jira, Notion).

**Why:** Status beside the code is updated in the same change as the code and is visible to every engineer and agent in the repository.

**Trade-off:** The dashboard does not update itself; the files must be uploaded again after they change.

**Validation:** A cross-check that every ID used in the markdown exists in the tracker files.

---

## D-014 — Money is stored as integers

**Status:** Proposed · 2026-11-17 · Area: both

**Choice:** Credits as whole integers. Rupee amounts in paise as integers. No floating-point arithmetic on money in either codebase.

**Alternatives:** Decimal types; floats.

**Why:** Floating-point rounding errors accumulate in ledgers. Razorpay itself uses paise.

**Trade-off:** Prices round up to a whole credit, so the customer can pay up to one credit more than the exact figure.

**Validation:** Database column types are integers; a test covers rounding at the boundaries.

---

## D-015 — Voice generation is not charged separately

**Status:** Superseded by D-038 (owner answered Q-08, 2026-11-17: charge for each voice) · 2026-11-17 · Area: both

**Choice:** The video price covers the voice. A job can only be started when the wallet covers its estimated price, and each user has a daily cap on voice generations.

**Alternatives:** Charge a small fee per voice generation.

**Why:** The owner's requirement is to charge per video. Voice costs the company money on every attempt (about $0.10 per 1,000 characters with MiniMax, per the README), so it needs a guard against unlimited free use.

**Trade-off:** The company pays for voices that never become videos, up to the cap.

**Validation:** Tests for the balance check and the cap (T-503).

---

## D-016 — Razorpay Orders + Standard Checkout; credits granted only on server-verified proof

**Status:** Confirmed (owner approved the M4 plan; facts re-checked in T-401, [RAZORPAY-FACTS.md](RAZORPAY-FACTS.md)) · 2026-11-17 · Area: both

**Choice:** The backend creates a Razorpay order. The browser opens Razorpay Checkout. Credits are granted by one idempotent routine reached from two places: the browser's verify call and the Razorpay webhook. That routine requires a valid signature, payment status `captured`, and an amount equal to the order. A reconciliation task asks Razorpay about orders left unpaid.

**Alternatives:** Trust the browser's success callback (forgeable). Webhook only (the customer waits for the webhook before seeing credits). Payment Links (less control over the flow inside the app).

**Why:** Two independent confirmations with one idempotent crediting step means a closed tab, a late webhook or a duplicate webhook all end in the right balance exactly once.

**Trade-off:** More moving parts than a single callback: a verify route, a webhook route and a reconciliation task.

**Validation:** Signature formula, paise amounts, raw-body webhook verification, event-id dedupe and unordered delivery were checked against Razorpay's documentation on 2026-11-17. Signed-fixture tests (T-406) give MOCK-VERIFIED; a run in Razorpay test mode (T-407) gives VERIFIED. Retry timing: Not verified — requires documentation review, execution, or live integration testing.

---

## D-017 — Script library: private to each customer, saved automatically, copied onto each job

**Status:** Proposed · 2026-11-17 · Area: both

**Choice:** A script is saved to the customer's library the first time it is used. Using identical text in the same language again updates "last used" instead of creating a copy. The customer can delete a saved script. Each job stores its own copy of the script text.

**Alternatives:** Ask the customer to save scripts by hand (history would be incomplete). Have jobs point at the saved script instead of copying it (deleting or changing a script would alter the record of a past video).

**Why:** The owner asked for a history of scripts and a way to pick an earlier one (R-43). Saving automatically makes the history complete without extra clicks. The job's own copy keeps past videos accurate.

**Trade-off:** Script text is stored twice. Scripts are personal content, so they fall under the same access rule and retention answer (Q-09) as photos.

**Validation:** Tests that a repeat use does not duplicate, that deleting a script leaves past jobs unchanged, and that one customer cannot read another's scripts.

---

## D-018 — Banner templates are a company-supplied set of short video clips

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** Templates are short video clips of about 2 to 3 seconds, of two kinds: start and end. The company supplies them and an admin adds or retires them. Customers choose from the active set in the customer app; they do not upload their own.

**Alternatives:** Customer uploads; company designs with customer text; still images. The owner chose the company set of clips.

**Why:** Owner requirement (R-44 to R-47).

**Trade-off:** No per-customer branding (deferred, R-72). Clips arrive in whatever format the company supplies, so each one must be checked when added.

**Validation:** A clip is measured with ffprobe when added and refused if it is not a playable video within the length limit.

---

## D-019 — Banners are joined on our server after the AI video arrives

**Status:** Confirmed (owner answered Q-17, 2026-11-17: delivered without banners, full price, told plainly) · 2026-11-17 · Area: backend

**Choice:** A new job step, `video_assembling`, sits between `video_generating` and `completed`. The server measures the AI video, converts the chosen clips to the same picture size, frame rate and sound format, and joins start clip + AI video + end clip with ffmpeg. The step calls no paid service, so it is retried automatically and re-run after a restart. If it still fails, the customer receives the AI video without banners and is charged as normal, and the job is flagged.

**Alternatives:** Let the browser play three files in a row (the download would not contain the banners). Use a paid video-editing service (cost per video and another provider). Fail the whole job when joining fails (the company has already paid fal.ai for the AI video).

**Why:** ffmpeg is already used by the POC, runs on our own server at no charge per video, and produces one downloadable file. Measuring the AI video avoids relying on output formats that are not documented (R-67).

**Trade-off:** ffmpeg becomes a required part of the server (today it is optional). Joining uses server CPU. The fallback charges a customer for a video without the banners they chose, which is why this waits for the owner (Q-17).

**Validation:** Mock-mode tests with small generated clips cover: both banners, one banner, none, a clip with no sound, a retry that succeeds, and the fallback. Whether real model output joins cleanly: Not verified — requires documentation review, execution, or live integration testing.

---

## D-020 — Banner seconds are free

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** The price of a video is unchanged by banners. Only AI-generated seconds are priced.

**Alternatives:** Charge banner seconds at the video rate; a flat add-on fee. The owner chose free.

**Why:** Owner requirement (R-48). Banners cost nothing at fal.ai.

**Trade-off:** Joining uses the company's server time without revenue.

**Validation:** A test that a job's price is the same with and without banners.

---

## D-021 — Free mock-mode tests may run; paid or external calls need approval each time

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** Tests that use the mock provider and signed fixtures may run during development. Any call to fal.ai, and any call to Razorpay including its free test mode, needs the owner's approval for that run (owner, 2026-11-17).

**Alternatives:** No tests without asking (the owner's first instruction, replaced the same day). No tests at all.

**Why:** The parent CLAUDE.md requires relevant tests before work is called done. Mock tests cost nothing at any provider, so they satisfy that rule without the cost the owner is guarding against.

**Trade-off:** Mock tests prove our logic, not the providers. Live behaviour stays unproven until an approved run.

**Validation:** Work is reported with the parent file's statuses: MOCK-VERIFIED after mock tests, VERIFIED only after an approved real run.

---

## D-022 — Parallel work by lanes with single file ownership

**Status:** Confirmed · 2026-11-17 · Area: both

**Choice:** Split the codebase into lanes, each a set of files with one worker at a time. Tasks in different lanes run in parallel once the tasks they depend on are done. Shared files (route registration, migrations, dependencies, the frontend route table and API client) belong to one integrator lane on each side. Each parallel task works in its own git worktree; Fable merges one branch at a time and runs the mock tests after each merge. The lanes and each task's dependencies are listed in MILESTONES.md.

**Alternatives:** Strictly one task at a time (no conflicts, slowest). Free parallel work with conflicts resolved at merge (fast to start, but the job lifecycle and the migration chain would collide repeatedly, and a bad merge in money code is costly).

**Why:** The parent CLAUDE.md allows parallel implementation only for genuinely independent tasks and forbids simultaneous changes to shared files. Lanes make independence checkable: two tasks either share a lane or they do not.

**Trade-off:** The job-lifecycle lane stays serial and sets the shortest possible schedule. The integrator lanes are a bottleneck for small shared changes. More parallel agents also means more tokens spent at once.

**Validation:** A cross-check that no task depends on a missing task, that dependencies have no cycles, and that tasks able to start together are in different lanes. In practice: mock tests pass after every merge.

---

## D-023 — Synchronous database access; the job store keeps its five methods

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** SQLAlchemy in synchronous mode with the psycopg driver. `JobStore` keeps `create`, `get`, `list_by_status`, `transition` and `close`, so the job service and its tests do not change.

**Alternatives:** Asynchronous SQLAlchemy throughout (every store call and every caller would change in the same step as the database move). A full ORM session per request (more structure than one table needs today).

**Why:** The POC already calls a blocking SQLite store from asynchronous code. Keeping that shape makes the move to PostgreSQL a like-for-like swap that the existing tests can judge.

**Trade-off:** A database call blocks the server's event loop for its duration, as it does today. Acceptable for one process and short queries.

**Validation:** The existing tests pass unchanged in behaviour. Revisit if request latency under load is measured as a problem.

---

## D-024 — PostgreSQL runs in Docker for development and tests; one schema per test

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** A `docker-compose.yml` starts PostgreSQL for development. Tests use the same server; each test creates its own empty schema and drops it afterwards.

**Alternatives:** PostgreSQL installed with Homebrew (set up by hand on each machine). A hosted database (an account and possible cost). Keeping SQLite for tests (tests would no longer exercise the real database's locking).

**Why:** Docker 29.8.2 with Compose is already installed on the development machine (checked 2026-11-17). One schema per test keeps tests independent without restarting the server.

**Trade-off:** Docker must be running to run the tests. Creating a schema per test adds time to each test.

**Validation:** The test run's duration is recorded before and after the move (T-103).

---

## D-025 — Backend tooling: Ruff, plus a type checker confirmed at install

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Ruff for linting and formatting, and mypy for type checking. Both mypy and pyright were tried in T-105 and reported the same findings on this code; mypy was chosen because it is pure Python, while the pyright package downloads a Node runtime on first use. `backend/check.sh` runs lint, format check, type check and tests. Tests are not type-checked.

**Alternatives:** Flake8 + Black + isort (three tools for what one does). No tooling (the POC's state today).

**Why:** M1 must end with one command that checks the backend. The existing code already carries formatter hints (`# fmt: skip`), so a formatter is expected.

**Trade-off:** A first formatting pass may touch many lines; it is done in its own commit so it does not hide logic changes.

**Validation:** The check command passes on a clean checkout (T-105).

---

## D-026 — Frontend tests: Vitest, React Testing Library and jsdom; the API module is mocked directly

**Status:** Proposed · 2026-11-17 · Area: frontend

**Choice:** Vitest as the runner, React Testing Library with jsdom for components. Tests replace the one API client module with a mock.

**Alternatives:** Jest (needs separate configuration from Vite). A mock HTTP server such as MSW (another dependency for a single client module).

**Why:** Vitest 5.1.0 declares support for the project's Vite 8 (checked 2026-11-17) and shares its configuration.

**Trade-off:** Mocking the client module does not exercise the real fetch code; that is covered by the Phase 6 browser run.

**Validation:** One command runs lint, type check and tests (T-112).

---

## D-027 — Design direction: creative-tool patterns with our own identity, desktop first

**Status:** Confirmed · 2026-11-17 · Area: frontend

**Choice:** The app follows the layout patterns common to Canva and to AI video tools: a left sidebar, one prominent Create action, card galleries, a step-by-step create flow, voice preview and price before any spend. The visual identity is our own. Screens are designed for desktop first and must also work on a phone. All planned customer screens are designed and approved before they are built.

**Alternatives:** Keep the POC's single plain form and restyle screens as they are built. Mirror one product's look closely. Design for phones first.

**Why:** Owner requirement after reviewing M1 (R-75 to R-78). Familiar patterns mean customers need no instructions; designing everything first means login, wallet and payments are built once, to one standard.

**Trade-off:** A design milestone (M1.5) now sits before login, and the create flow built in M1 is rebuilt.

**Validation:** The owner approves the designs on the canvas (T-152); rebuilt screens are compared with them in a browser at 1440 px and 390 px (T-156).

---

## D-028 — Proposed brand and design tokens

**Status:** Confirmed (owner approved the designs, 2026-11-17) · 2026-11-17 · Area: frontend

**Choice:** The name is settled separately (D-031: Frameforge). A vivid blue-violet primary (`#4A3AFF`), a marigold used only for credits (`#FFB020`), a cool neutral page, Plus Jakarta Sans for headings and Inter for text, a 4 px spacing scale, 8 to 16 px corners. All values live in one tokens file. Light theme only at launch. The full table is in UX.md section 4.

**Alternatives:** The owner supplies a brand. A dark theme at launch. A warmer or more muted palette.

**Why:** No brand exists and the owner asked for a proposal. One accent for actions and a separate colour for money keeps "what can I press" and "what does it cost" visually distinct. Both typefaces are free and widely available.

**Trade-off:** The palette is engineering's taste until the owner confirms them; a later rebrand means changing the tokens file and re-checking contrast.

**Validation:** Text and control contrast meet 4.5:1 and 3:1 as stated in UX.md. Final sign-off is the owner's (T-152).

---

## D-029 — UX standards are acceptance criteria; one shared component library; field errors from the server

**Status:** Proposed · 2026-11-17 · Area: both

**Choice:** UX.md section 7 (validation, loading, feedback, live state, money, accessibility, responsive) and section 8 (definition of done) are acceptance criteria for every frontend task. Screens are built only from a shared component library on the design tokens, using native HTML controls (`button`, `input`, `select`, `dialog`) rather than a third-party kit. The API's error body gains an optional `fields` object, `{"detail", "code", "fields": {"<field>": "<message>"}}`, so a server-side validation error can be shown under the field it belongs to.

**Alternatives:** Leave quality to each task's judgement. Adopt a component kit (MUI, Chakra). Show all server errors in one banner.

**Why:** Written criteria are the only way "good UX" survives many tasks and several agents. Native controls bring keyboard and screen-reader behaviour without a dependency (this keeps D-011). Inline server errors follow the principle that a message appears next to what needs fixing.

**Trade-off:** Each frontend task carries more acceptance work. Building our own components costs time once. `fields` is a small addition to the D-012 error shape that the backend must fill in for input errors.

**Validation:** Component tests for every state; a contract test that input errors name their field; the browser review in each milestone's Gate D.

---

## D-030 — "Real time" means the screen updates itself by refetching; no push channel yet

**Status:** Proposed · 2026-11-17 · Area: both

**Choice:** Screens stay current without a manual refresh by refetching: a job every 3 seconds while in progress, a pending payment every 2 seconds for up to a minute, the balance after any action that can change it and when the window regains focus. A change the customer makes appears at once and is confirmed by the server's answer, except money, which only ever shows the server's number. No WebSocket or server-sent events are added.

**Alternatives:** WebSockets or server-sent events pushing every change.

**Why:** The owner asked for state that updates in real time (R-81). The slowest thing we track takes minutes, so a few seconds of delay is invisible, and refetching needs no new server machinery and works behind any proxy. It is already how the job screen works.

**Trade-off:** Each open job screen makes a request every 3 seconds. Updates are up to 3 seconds late.

**Validation:** Tests with fake timers for each refetch rule; the browser run confirms progress advances with no reload. Revisit if request volume becomes a measured cost.

---

## D-031 — The product is Frameforge; the backend is Frameforge API, the frontend Frameforge Web

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** The product name customers see is "Frameforge". The backend is called "Frameforge API" (its OpenAPI title) and the frontend "Frameforge Web". Documents, designs, the browser tab and the app header use these names. Internal identifiers that customers never see keep their current values for now: the folder names `backend/` and `frontend/`, the package names, the Docker project and database name `avatar`, and the `AVATAR_` environment variables.

**Alternatives:** The working name "Talking Avatar". Other candidates offered to the owner (Bolo, Vvdo, Chehra, Awaaz, Bolkar, FaceReel, Sutradhar). Renaming every internal identifier now.

**Why:** The owner chose the names (answers Q-21). Internal identifiers are left alone because renaming the database, environment variables and packages touches every developer set-up and the lock files for no customer-visible gain.

**Trade-off:** "avatar" lives on in internal names, which can confuse a newcomer. The parent `CLAUDE.md` still says "Talking Avatar POC"; it is never edited, and it refers to this same product. Trademark, domain and app-store availability of "Frameforge" have not been checked.

**Validation:** A search of the repository finds "Talking Avatar" only in the parent `CLAUDE.md` and in history. Not verified — the name's legal availability requires a trademark and domain search before launch.

---

## D-032 — The typefaces ship with the app instead of loading from Google

**Status:** Proposed · 2026-11-17 · Area: frontend

**Choice:** Plus Jakarta Sans and Inter are bundled with Frameforge Web as font files served from our own address. The design files on the canvas keep their Google Fonts link; that is a drawing tool, not the product.

**Alternatives:** Load both from Google Fonts at view time, as the designs do. Use the device's system fonts only.

**Why:** Loading from Google sends every customer's network address to a third party on each visit and makes the look depend on an outside service. Bundling avoids both and works offline. System fonts would drop the approved look.

**Trade-off:** Two small development dependencies (or checked-in font files) and a slightly larger first download.

**Validation:** Installed and bundled (`@fontsource-variable/*` 5.3.0, merged with T-153a); the production build contains no Google Fonts reference. Browser review (T-156, 2026-11-17): fonts render, and no request leaves the machine at any width.

---

## D-033 — New screens are built for desktop width only

**Status:** Superseded by D-069 (owner, 2026-11-17) · 2026-11-17 · Area: frontend

**Choice:** From M2 on, every new screen is designed, built and checked at desktop width (1440 px) only. No phone layout is drawn or built for new screens. What M1.5 already built for phones (the bottom navigation bar, the phone layouts of the app frame, the create flow and the not-found page) stays as it is and is not removed.

**Alternatives:** Keep designing and building every screen at both 1440 px and 390 px (the previous rule, UX.md section 8). Remove the phone support already built.

**Why:** The owner asked for it: "the screens you have developed so far for the app is okay, but moving forward, do not develop screens for the app. Develop only for dashboard", clarified as "only for desktop width". It also halves design and review work per screen.

**Trade-off:** Customers on phones get a working create flow but a desktop-only layout for every later screen (log in, wallet, videos, scripts, account), which may need sideways scrolling or look cramped. Assumed: new screens stay usable down to 1024 px wide, where the full sidebar starts; narrower widths are not checked. The M5 exit evidence no longer includes a phone-width run.

**Validation:** Each new screen's browser check runs at 1440 px (and 1024 px for the narrowest supported desktop). Revisit if the owner wants phone customers again.

---

## D-034 — Passwords are hashed with argon2-cffi (Argon2id)

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** `argon2-cffi` 25.1.0 with its default Argon2id parameters. Hashes are re-made at the next login if the library's defaults change. When a login names an email that has no account, a fixed dummy hash is still checked, so the answer takes about as long as a wrong password and does not reveal which emails have accounts. Passwords are 10 to 128 characters (the approved designs say "at least 10"), with no rules about symbols or capitals.

**Alternatives:** `passlib` (unmaintained since 2020), `pwdlib` (a thin wrapper over the same library), bcrypt (72-byte password limit), a hosted identity service (rejected in D-003).

**Why:** Argon2id is the hash D-003 chose. `argon2-cffi` is the reference Python binding, MIT-licensed, maintained, and has no other dependencies beyond its own C binding.

**Trade-off:** Hashing costs tens of milliseconds of server time on every login and sign-up, by design; rate limits (D-035) keep that from being abused.

**Validation:** PyPI checked 2026-11-17: version 25.1.0, MIT, Python 3.8 or newer. Tests check the stored value starts with `$argon2id$`, never equals the password, and that login with an unknown email still calls the verifier.

---

## D-035 — Rate limits and the origin check run inside the one backend process

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Counters in memory, keyed by email and by network address. Log in: 5 failures per email and address in 15 minutes. Sign up: 5 per address per hour. Forgot password and resend confirmation: 3 per email and 10 per address per hour. Over the limit: HTTP 429, code `rate_limited`, with a `Retry-After` header. Every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) whose `Origin` header is not on the allowed list, or which says `Sec-Fetch-Site: cross-site`, gets 403 `origin_refused`. The allowed list is a setting; it defaults to the development addresses.

**Alternatives:** A rate-limit table in PostgreSQL. Redis. A rate-limiting library. CSRF tokens in every form.

**Why:** There is one backend process until launch (D-009), so memory is shared by every request. `SameSite=Lax` cookies plus an origin check stop cross-site form posts without tokens in every form.

**Trade-off:** Counters reset when the server restarts, and stop working correctly if a second process is ever added. Revisit together with D-009.

**Validation:** Tests drive each limit past its threshold and check 429; a request with a foreign `Origin` gets 403; a request from the allowed origin passes.

---

## D-036 — Unconfirmed accounts can log in but cannot make videos

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** After sign-up the customer is logged in straight away and sent a confirmation link. Until they confirm, `POST /jobs` and approving a voice return 403 `email_not_verified`, and the app shows a notice with a "send the link again" action. Confirming needs no login: the link works on any device.

**Alternatives:** No access until confirmed. Confirmation optional.

**Why:** The owner chose it. Generating a voice costs the company money (Q-08), so throwaway accounts should not reach it, while a customer who has not opened the email yet can still look around.

**Trade-off:** Until an email provider is chosen (Q-04), confirmation links exist only in the server log, so only someone with server access can confirm an account.

**Validation:** Tests: an unconfirmed account gets 403 on create and approve; after confirming, the same requests succeed.

---

## D-037 — Emails go through one small sender; development writes them to the server log

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** One `EmailSender` interface with a single method to send a plain-text message. The development sender writes the message, including the link, to the server log. A real provider is added when Q-04 is answered; until then, a server started with a production setting refuses to start rather than silently dropping emails.

**Alternatives:** Choose a provider now. Print to standard output without an interface.

**Why:** Building does not need a provider (Q-04 default), and one interface keeps the later switch to a single file.

**Trade-off:** Confirmation and reset links appear in development logs. Those logs must never be shared outside the team.

**Validation:** Tests capture the sent messages through a test sender and read the link from them.

---

## D-038 — Each voice generation costs 10 credits

**Status:** Confirmed (owner, 2026-11-17, answering Q-08) · 2026-11-17 · Area: both

**Choice:** Generating a voice costs 10 credits (a setting), taken when the customer submits the photo and script, in the same transaction that creates the job. It is kept even if the customer never makes the video. If the voice itself fails to generate (a clear failure, no voice delivered), the 10 credits are returned, following the owner's rule that clear failures cost the customer nothing. A customer with fewer than 10 available credits cannot start a job (HTTP 402 `insufficient_credits`). The video price (D-006) is separate and is held at approval. The daily cap on free voices that D-015 needed is dropped: charging replaces it.

**Alternatives:** Free voices with a cap (D-015). Free voices without a limit.

**Why:** The owner chose it. Every voice costs the company money even when no video follows.

**Trade-off:** Customers pay for every retry of a script. Two new ledger kinds are needed: `voice_charge` and `voice_return`.

**Validation:** Tests: submit takes 10 credits with the job in one transaction; a failed voice returns them once; fewer than 10 credits gives 402 and creates no job.

---

## D-039 — Each approval attempt of a job has its own hold reference

**Status:** Confirmed (owner, 2026-11-17; built and tested in T-304) · 2026-11-17 · Area: backend

**Choice:** A job carries an approval attempt number, starting at 1 and increased each time the customer approves. The video hold, capture and release use the reference `('job', '<job_id>#<attempt>')` instead of `('job', '<job_id>')`. The voice charge and voice return keep `('job', '<job_id>')`, because a job has one voice. When submission to fal.ai fails cleanly (upload fails or fal.ai refuses), the job returns to `audio_ready` with the hold released, as HLD §5.2 says, and approving again writes a new hold under the next attempt.

**Alternatives:** End the job on a clean submission failure (failed and released), so the customer must start again and pay for a new voice. One hold per job ever, so a second approval is impossible.

**Why:** Found in T-302: `UNIQUE (kind, ref_type, ref_id)` allows one hold per reference, which made the retry in HLD §5.2 impossible. A reference per attempt keeps the retry, keeps the voice the customer already paid for, and keeps the uniqueness guard within each attempt.

**Trade-off:** One more job column, and the ledger reads the job id from the reference by cutting at `#`.

**Validation:** Tests: approve, clean failure, release, approve again, capture; each attempt has exactly one hold and one capture or release; repeating an attempt's operation is a no-op.

---

## D-040 — A voice longer than the limit keeps its charge; the audio is kept for reuse

**Status:** Confirmed · 2026-11-17 · Area: backend

**Choice:** When the generated voice is longer than the allowed length, the job ends `failed` and the 10-credit voice charge is kept (no `voice_return`). The generated audio file stays on the job and is never deleted, so it can be used again. Amends D-038, which returned the charge only when no voice was delivered.

**Alternatives:** Return the 10 credits (the customer got nothing usable; the company absorbs fal.ai's voice cost).

**Why:** Owner's decision, 2026-11-17: fal.ai has already charged the company for a voice that was delivered; the customer's script was too long. Keeping the audio means the work is not wasted.

**Trade-off:** A customer pays 10 credits for a voice that cannot become a video today. How a saved voice is reused has no design yet; it is a requirement for M5 (history).

**Validation:** A test in tests/test_charging.py: status failed, voice_charge kept, no voice_return, audio file still present, ledger invariant holds.

---

## D-041 — Razorpay is called with the existing httpx client, not the razorpay SDK

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** The payments gateway makes its few REST calls (create order, fetch order, fetch payment, list an order's payments) with `httpx` and HTTP basic auth (key id, key secret). Signatures are checked with Python's `hmac` and `hashlib`, compared with `hmac.compare_digest`. One module, `app/payments/gateway.py`, is the only code that talks to Razorpay.

**Alternatives:** The official `razorpay` Python SDK (adds `requests` and its own dependencies; synchronous; wraps the same REST calls).

**Why:** No new dependency (backend rule); httpx is already used and tested; the endpoints and fields are few and are recorded with dated sources in docs/RAZORPAY-FACTS.md (T-401).

**Trade-off:** We maintain four small calls ourselves and must follow API changes from the docs, not from an SDK release.

**Validation:** Signed-fixture tests with a fake transport (no network); the owner-approved test-mode run T-407 confirms the real calls.

---

## D-042 — Payments run in mock mode unless switched; outside production only test keys are accepted

**Status:** Proposed · 2026-11-17 · Area: backend

**Choice:** Setting `AVATAR_PAYMENTS` is `mock` (default) or `razorpay`. Mock mode makes no network call; a development-only route signs a fake payment with a fixed mock secret so the real verify and crediting code runs. In `razorpay` mode the backend refuses to start if any key or secret is missing, or if `AVATAR_ENV` is not `production` and the key id does not start with `rzp_test_`. Production refuses to start in mock mode (added at the M4 review, 2026-11-17: the mock secret is public). The key id is the only Razorpay value sent to the browser.

**Alternatives:** One switch for test and live (a pasted live key could move real money during development). Trusting the owner to paste only test keys.

**Why:** The owner has real Razorpay keys. A start-up refusal makes it impossible to move real money before launch (M7) by mistake. The `rzp_test_` prefix is not stated in the official docs read on 2026-11-17 (T-401), so the check fails closed: if the prefix were wrong, the app refuses to start rather than run.

**Trade-off:** If Razorpay's test key ids do not start with `rzp_test_`, the owner must report it and the check is corrected before T-407.

**Validation:** Config tests: missing values, a non-test key in development, and a test key in development; the T-407 run confirms the prefix.

---

## D-043 — Saved voices: a failed job's voice can be reused for a new video

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** A voice is kept on its job when the job fails after the voice was made: the voice was longer than the limit, the video was refused, failed, timed out, or its outcome is unknown. When the customer starts a NEW job, Create offers a voice choice: "Make a new voice" (10 credits, D-038) or one of their saved voices from failed jobs. A saved voice skips voice generation and its charge; the new job goes straight to listen-and-approve, priced from that voice's length (D-006). A setting `save_all_voices` (default off) would keep every voice; with it off, only failed jobs' voices are offered. No video is ever made without a voice.

**Alternatives:** Retry inside the failed job (one history entry, but a failed job would no longer be final). Never reuse voices (the customer pays again for a voice already made).

**Why:** Owner's decision, 2026-11-17: a paid voice should not be wasted when the video fails, and a new job keeps history and money simple (each job has its own charges).

**Trade-off:** Saved voice files are kept longer (retention, Q-09, applies). A reused voice is copied to the new job so deleting or failing one job never affects another.

**Validation:** Tests: a failed job's voice appears in the choice; a new job with it has no voice_charge, status audio_ready and the right price; a too-long voice is offered only when D-044 allows its length; another user's voice is never offered (404). Built in M5.

---

## D-044 — The video length limit follows the video model's documented maximum

**Status:** Superseded by D-056 (owner chose 60 seconds for now, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Raise `max_audio_seconds` (today 30) to the longest audio the video model accepts, as stated in fal.ai's documentation, so a long voice can become a video. The price stays 20 credits per second (D-006); the script limit (400 characters) rises in proportion. Until the documentation is checked and the value recorded with its source and date, the limit stays 30 seconds.

**Alternatives:** Keep 30 seconds and never offer too-long voices. Pick a number without checking (could send fal.ai inputs it refuses, or charge for videos it cannot make).

**Why:** Owner's decision that too-long voices should be usable (2026-11-17); parent CLAUDE.md §4 forbids writing a provider limit from memory.

**Trade-off:** Longer videos cost the company more at fal.ai per video; the per-second credit price covers it. A live check of the new limit needs the owner's approval (Gate C).

**Validation:** Documentation check with a dated source; a config test for the new limit; the owner-approved live run before launch (Q-13).

---

## D-045 — Consent is given on Create, before the voice is made

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** The consent checkbox ("I have permission to use this person's photo", wording per Q-11) sits on Create before "Make my voice" and is never pre-ticked. The job and its 10-credit voice charge cannot start without it; the server refuses a job without recorded consent (T-502). The approve step only shows that consent was given.

**Alternatives:** Consent at approval, next to the price (the job and a paid voice would already exist without consent). Asking twice.

**Why:** Owner's decision: the job is created, and the photo used, when the voice is made, so consent must come first.

**Trade-off:** One more required control on Create.

**Validation:** Backend test: POST /jobs without consent is refused and nothing is charged. Frontend test: the button stays disabled until the box is ticked.

---

## D-046 — A daily limit on videos outside production only; no limit on voices

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** A setting `daily_video_limit` allows 50 video approvals per customer per day when `AVATAR_ENV` is not `production`; in production there is no limit. It is checked at approval: over the limit the answer is 429 `daily_limit_reached` ("You've reached today's limit of 50 videos.") and nothing is held. Voices are never limited: every voice is paid for with credits (D-038).

**Alternatives:** A daily cap on voices (the old D-015 idea). One limit everywhere including production.

**Why:** Owner's decision, 2026-11-17: development and testing need a guard on paid video calls; paying customers should not be blocked.

**Trade-off:** A development run can be stopped by the limit; raise the setting if needed.

**Validation:** Tests: the 51st approval in a day in development gets 429 with no hold; production with the same count passes; voices are never refused for count. T-503.

---

## D-047 — Purchases are expressed in credits

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** The buying contract uses credits everywhere: `POST /payments/orders {credits}`, order status `credits`, settings and config `min_purchase_credits` (500) and `max_purchase_credits` (10,000). Since ₹1 = 1 credit (D-007) the number is the same as the rupees paid. Only `amount_paise`, sent to Razorpay, is in money.

**Alternatives:** Rupees in the contract (what T-400 first wrote).

**Why:** Owner's decision: credits are the unit customers see everywhere in the product.

**Trade-off:** If ₹1 = 1 credit ever changes, the order route must convert explicitly; amount_paise stays the only money field.

**Validation:** Contract test asserts `credits` on create-order and no `rupees` field; limits test 499/500/10,000/10,001 (T-402).

---

## D-048 — A voice whose outcome is unknown returns the voice charge

**Status:** Confirmed (owner approved the plan, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** The owner's rule for voices: the 10 credits are taken when a voice is made and returned if it is not. A voice call that ends with an unknown outcome (an unexpected error, or a server restart while the voice was being made) delivers no voice to the customer, so the job fails and the 10 credits are returned (`voice_return`). The job is still flagged for review, because the company may have paid fal.ai.

**Alternatives:** Keep the charge on an unknown voice outcome (applying the video rule of Q-19, as first built in T-304).

**Why:** Owner, 2026-11-17: "10 credits are taken if the voice is made; if not, they are returned." The Q-19 capture rule stays for the video, where a paid video may exist.

**Trade-off:** The company absorbs fal.ai's cost of a voice that may have been made but never reached the customer.

**Validation:** Tests: an unexpected voice error and a restart in audio_generating each end failed, needs_review, with voice_charge and voice_return.

---

## D-049 — Buying credits needs a confirmed email

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Creating a payment order answers 403 `email_not_verified` until the customer has confirmed their email, as making a voice or video does (D-036).

**Alternatives:** Let unconfirmed accounts buy credits (they could pay but not use them until confirming).

**Why:** A customer who cannot use credits should not be asked to pay; a confirmed email also gives a working contact for payment problems.

**Trade-off:** One more step before a first purchase.

**Validation:** Access-matrix row: unconfirmed user → 403 on POST /payments/orders (T-402).

---

## D-050 — A saved voice keeps its script and language

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** When a new job uses a saved voice (D-043), its script and language are shown but locked: they are the words the voice already says. To change the words, the customer makes a new voice (10 credits).

**Alternatives:** Let the customer edit the text while keeping the old voice (the words shown would not match what is spoken).

**Why:** Owner's decision: the script on a job must always match its voice.

**Trade-off:** A customer who wants a small text change pays for a new voice.

**Validation:** Frontend test: with a saved voice chosen, the script and language fields are read-only. Backend test: a job created from a saved voice copies that job's script and language and ignores any sent text (T-516, T-517).

---

## D-051 — A job flagged for review tells the customer what happens next

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** When a job ends with an unknown video outcome (charged and flagged, Q-19), the customer sees: our team will check it within 2 working days; if no video was made, the credits are returned; and how to contact support. Returns are made by an admin as an audited adjustment (M6, T-602).

**Alternatives:** Automatic refund after checking (more work). No refund promise.

**Why:** Owner's decision: keep the Q-19 rule (charge on an unknown outcome) but promise a check and a refund when no video was made.

**Trade-off:** Staff must check flagged jobs within 2 working days. The support address is not decided yet (PLACEHOLDER on the boards); it must be set before launch (M7).

**Validation:** The failure board shows the message; the M6 reconciliation report lists flagged jobs (T-604); an adjustment returns the credits (T-602).

---

## D-052 — Credits never expire

**Status:** Confirmed (owner answered Q-05 in part, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** Purchased and granted credits have no expiry date. The Buy-credits screen says "Credits do not expire."

**Alternatives:** Expire after 12 months (needs notices and an expiry job).

**Why:** Owner's decision: simplest and friendliest to customers.

**Trade-off:** Unused credits stay on the books indefinitely; a later change would need notice to customers.

**Validation:** No expiry code exists; the Buy-credits board states it. The refund policy (rest of Q-05) is still open.

---

## D-053 — Bought credits are not refundable

**Status:** Confirmed (owner answered Q-05, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** Credits a customer bought are not refunded as money. Credits go back to the wallet only when the platform did not deliver: a voice that failed or never arrived (D-038, D-048), a video that failed or was refused (hold released), or a flagged video found not to have been made (D-051). A refund issued in Razorpay's dashboard for an exceptional case (for example a disputed payment) still removes the credits once (T-603).

**Alternatives:** Refund unused credits on request. Refund within a time window.

**Why:** Owner's decision: credits are prepaid platform value; failures are already made good in credits.

**Trade-off:** Must be stated in the terms before launch (T-707); customers may ask anyway.

**Validation:** Terms text; T-603 test that a Razorpay refund removes the credits exactly once.

---

## D-054 — Customer media is kept for 30 days

**Status:** Confirmed (owner answered Q-09, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Photos, voices (including saved voices from failed jobs, D-043) and videos are deleted automatically 30 days after the job was created. The job row, its script copy and its ledger entries stay. The customer is told to download within 30 days; a saved voice older than 30 days is no longer offered.

**Alternatives:** Keep until the customer deletes them. 90 days.

**Why:** Owner's decision: low storage cost and low privacy risk.

**Trade-off:** Customers must download within 30 days; history shows expired media as no longer available.

**Validation:** T-606: a cleanup task deletes media older than 30 days and is tested with an injected clock; the video page shows 'no longer available' after that.

---

## D-055 — The support email address is a setting

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** Setting `AVATAR_SUPPORT_EMAIL` (empty by default). `GET /config` returns it as `support_email` (null when empty); the failure screens show it when set. The owner adds the real address to `backend/.env` before launch.

**Alternatives:** Hard-code an address in the frontend.

**Why:** Owner asked for it to be configurable in .env.

**Trade-off:** Screens must read sensibly when it is empty.

**Validation:** Config test: empty → null, set → returned; frontend shows the address only when present.

---

## D-056 — The video length limit is 60 seconds for now

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** `max_audio_seconds` is 60 and the script limit 800 characters (about 14 characters a second, measured live). fal.ai's pages state no limit for this model; Kling's own API documentation says 2 to 300 seconds ([FAL-VIDEO-FACTS.md](FAL-VIDEO-FACTS.md), T-518). The limit is raised further only after an owner-approved live run at the new length.

**Alternatives:** 300 seconds now (Kling's figure; not stated by fal.ai, so a refusal or a different bill would only show on a live run). Keep 30 seconds.

**Why:** Owner's choice: double the length with low risk, without a paid test.

**Trade-off:** fal.ai cost per video doubles at the longest length (about $3.37 for 60 s at $0.0562/s); the per-second credit price scales with it. A voice longer than 60 s keeps its charge (D-040).

**Validation:** Config and tests: 800-character scripts accepted, 801 refused; a 67-second mock voice is refused as too long.

---

## D-057 — Photos follow the video model's documented rules before any charge

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** At upload the photo must be at least 300 pixels on its short side and no more than 2.5 times longer on one side than the other (Kling's documented limits, [FAL-VIDEO-FACTS.md](FAL-VIDEO-FACTS.md)), on top of the existing format and 10 MB checks. A photo that fails is refused with a message under the photo field, before the voice is made, so nothing is charged.

**Alternatives:** Keep 256 px and any shape (the model could refuse the photo after the voice was paid).

**Why:** Owner's choice; these limits come from Kling's documentation because fal.ai's pages state none.

**Trade-off:** Some unusual photos (very tall or very small) are refused that the model might have accepted.

**Validation:** Tests: 299 px and 2.51:1 refused, 300 px and 2.5:1 accepted, each as a 422 on the image field.

---

## D-058 — Banners are added only when the customer switches them on

**Status:** Confirmed (owner change request, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** The banners step shows one "Add banners" switch, off by default. Off: no banner lists are shown and the video has no banners. On: the start and end banner lists appear (each with "None"), as in D-018 and Q-15. The review step shows the banner choice only when banners were added. The progress screen shows the "Adding your banners" step (`video_assembling`) only for a job with at least one banner; a job without banners goes from the AI video straight to the result.

**Alternatives:** Always show both banner lists with "None" preselected (the earlier design).

**Why:** Owner's change request: banners should be a deliberate choice, and customers who do not want them should not see the extra step.

**Trade-off:** One more control on the banners step.

**Validation:** Frontend tests: lists hidden until the switch is on; switching off clears the choice; progress has three steps without banners and four with. Backend: a job without template ids never enters `video_assembling` (T-509).

---

## D-059 — The minimum purchase is 1,000 credits

**Status:** Confirmed (owner change request, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** A purchase is 1,000 to 10,000 whole credits (₹1,000 to ₹10,000 before the payment fee, D-060). Quick picks 1,000 / 2,500 / 5,000 / 10,000. `min_purchase_credits` and `max_purchase_credits` are settings. Replaces the 500 minimum of Q-06 and D-047.

**Alternatives:** Keep 500.

**Why:** Owner's decision.

**Trade-off:** A customer who needs fewer credits still buys 1,000.

**Validation:** Limits test: 999 refused, 1,000 and 10,000 accepted, 10,001 refused (422 `fields.credits`).

---

## D-060 — The customer pays the payment fee

**Status:** Confirmed; formula amended by D-062 (owner change request, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** On top of the credits' price (₹1 = 1 credit), the customer pays a payment fee of `payment_fee_bps` (default 200 = 2%) and, if the owner turns it on, GST on that fee (`payment_fee_gst_bps`, default 0). The server computes everything in paise: price = credits × 100; fee = ceil(price × fee_bps / 10,000); fee GST = ceil(fee × gst_bps / 10,000); the Razorpay order and the captured amount must equal price + fee + fee GST. The credits granted equal the credits bought; the fee never becomes credits. `GET /api/v1/payments/quote?credits=N` returns the breakdown so the browser shows it without computing money; the Buy-credits dialog shows "Payment fee (2%)" and "You pay" before paying.

**Alternatives:** The company absorbs the fee. Razorpay's own 'customer fee bearer' feature (varies by method; must be enabled on the account and checked in the docs first).

**Why:** Owner's decision: Razorpay deducts its fee from each payment, so the customer pays it. A fixed percentage we add is the same for every method and is known before paying.

**Trade-off:** Razorpay's real fee is not verified (its pricing page gave conflicting UPI figures, 2026-11-17); the rate is a setting the owner can change. The fee is shown on every purchase.

**Validation:** Tests: quote equals the order; rounding with a non-whole-paise fee; a captured amount without the fee is refused; credits granted equal credits bought.

---

## D-061 — Short of credits for a video: top up and come straight back

**Status:** Confirmed (owner change request, 2026-11-17) · 2026-11-17 · Area: frontend

**Choice:** When the voice is ready but the video costs more than the credits available, the review screen shows a banner ("Not enough credits. This video costs 600 credits. You have 290.", amounts from the server) with an "Add credits" button; Approve stays disabled. The button opens Buy credits with the minimum amount (1,000) and a return address to this job (`/wallet?buy=1&return=/create/<job id>`; only internal addresses are accepted). After the server confirms the payment, the success state offers "Back to your video" and returns there; the wallet is refetched, so Approve becomes enabled when the credits now cover the price. Nothing about the job changes while the customer is away; the voice charge already paid stays.

**Alternatives:** Send the customer to the wallet page and let them find their way back. Prefill the exact shortfall (owner chose the minimum).

**Why:** Owner's change request: a customer short of credits should finish the video without losing their place.

**Trade-off:** If the top-up is still not enough, the banner shows the new shortfall.

**Validation:** Frontend tests: the banner and button appear only when short; the return address is kept and validated; success returns to the job and Approve is enabled; the browser check in M4 covers the full loop in mock mode (T-412).

---

## D-062 — The payment fee is grossed up so the owner receives exactly the credits' price

**Status:** Confirmed (owner, 2026-11-17; amends D-060) · 2026-11-17 · Area: both

**Choice:** Razorpay's Standard plan takes 2% of the whole amount charged plus 18% GST on that fee (2.36% in total; cards, UPI, netbanking and wallets alike; Razorpay pricing page read 2026-11-17). So that 1,000 credits bring the owner exactly ₹1,000, the server charges total = ceil(price ÷ (1 − rate × (1 + GST))): ₹1,024.18 for 1,000 credits. `payment_fee_bps` is Razorpay's rate (default 200) and `payment_fee_gst_bps` the GST on it (default 1800). The quote shows the extra as "Payment fee" (₹20.50) and "GST on the fee" (₹3.68, its GST share rounded down); the credits granted equal the credits bought.

**Alternatives:** Charge 2% of the price only (₹1,020; the owner receives about ₹995.93). Razorpay's "customer fee bearer" convenience-fee feature (needs Razorpay to enable it; changes the checkout).

**Why:** Owner's decision: "I want 1000 to be added", so Razorpay's whole charge, GST included, is passed to the customer.

**Trade-off:** International cards (up to 3%) still leave the owner slightly short; Razorpay's own rounding of its fee may differ by a paisa. A negotiated rate later is one setting. Whether the owner must also charge GST on the sale of credits is a tax question for the review in T-707, not decided here.

**Validation:** Tests: 1,000 credits → 102418 paise (2050 fee + 368 GST); for every amount from 1,000 to 10,000 credits, the total less 2.36% is at least the price; defaults 200 and 1800. The T-407 test-mode run confirms the settled amount.

---

## D-063 — Banner clips are portrait 9:16

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Videos are mostly short and watched on phones, so banner templates are portrait 9:16. The template command refuses a clip that is not portrait 9:16 (within 2%). The starter clips are remade at 720×1280. The joining step keeps scaling a clip to the AI video's exact size; a small difference in shape is padded, as built in T-507.

**Alternatives:** Accept any shape and add black bars, or centre it over a blurred copy.

**Why:** Owner's answer: "these videos would be short videos mostly on mobile".

**Trade-off:** The company must supply clips in portrait. Whether the AI video itself comes out portrait depends on the photo and the model: Not verified — requires documentation review, execution, or live integration testing.

**Validation:** Tests: the add command refuses a landscape clip and accepts a 720×1280 one; the starter-clip script makes 720×1280 clips.

---

## D-064 — The Razorpay webhook is optional; without it, reconciliation polls every minute

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** `RAZORPAY_WEBHOOK_SECRET` is optional. Without it, the app still starts in razorpay mode, every webhook delivery is refused (400), and payments are confirmed through Razorpay's API only: the browser's verify fetches the payment by id, and reconciliation polls unpaid orders every minute once they are 2 minutes old (instead of every 5 minutes after 30 minutes). With a secret, the webhook works as before and the slower schedule applies.

**Alternatives:** Keep the webhook required (needs a public URL, a tunnel in development).

**Why:** Owner's question: "can we poll using API and transaction ID instead of the webhook?" The webhook was only a faster backup for a closed tab; polling covers it within about 3 minutes.

**Trade-off:** More API calls to Razorpay (one per unpaid order per minute, for up to 3 days); a closed-tab payment appears within about 3 minutes rather than seconds. The webhook signature's encoding stays unverified until a webhook is set up.

**Validation:** Tests: razorpay mode starts without a webhook secret; with none, a paid but unverified order is not touched at 1 minute and is credited at 3 minutes; a webhook is refused with 400.

---

## D-065 — For the POC, videos are not stored: the fal.ai link is kept and played

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** No disk or object storage for finished videos. The job stores the fal.ai video URL and its expiry (`video_url`, `video_expires_at`). The video is requested with `X-Fal-Object-Lifecycle-Preference: {"expiration_duration_seconds": 2592000}` (30 days, matching D-054). `GET /api/v1/jobs/{id}/video` checks the caller owns the job and redirects (302) to the fal URL; after expiry it answers 410 and the screens say the video has expired. Emails link to our page, never to the raw fal URL. Mock mode keeps a local file. Photos and voices stay on local disk (small; the voice is measured locally).

**Alternatives:** Download the video to our disk (no space on the server), object storage such as S3 (T-703, later), proxying the bytes through our server (bandwidth on our side).

**Why:** Owner's instruction for the POC: "save that link into the DB, and every time render the video from that link". fal docs (read 2026-11-17): generated media is "available for at least 7 days by default", the lifetime is set per request with the header above (null = no expiry; expired files are permanently deleted), URLs are public to anyone holding them, and no download count or bandwidth limit is published; the only published limit is generation concurrency (2 for new accounts).

**Trade-off:** The raw fal URL is unguessable but public; anyone the customer gives it to can watch until expiry. If fal loses or deletes a file, there is no copy. Seeking (range requests) and repeated fetches are not documented: Not verified — requires documentation review, execution, or live integration testing (measured in T-556).

**Validation:** Tests: owner gets 302 to the stored URL, another user 404, expired 410, the fal submit carries the lifecycle header (fake transport), mock path unchanged. Live: T-556 records playback, seeking, content type, a fetch after about 24 h, and the expiry.

---

## D-066 — Every video gets an opening banner, a corner emblem and a closing banner

**Status:** Superseded in part by D-067 (owner, 2026-11-17: the banner is the customer's own) · 2026-11-17 · Area: both

**Choice:** After fal.ai returns the AI video, the server adds an opening clip, an emblem fixed top-right while the avatar speaks, and a closing clip, with crossfades (0.4 s in, 0.5 s out), in a job step `video_assembling` (`app/media/joining.py` `compose`). The step is free, runs one at a time, is tried up to 3 times and resumes after a restart; if it still fails the customer gets the AI video without banners, charged as normal and flagged (D-019). `AVATAR_BANNERS=off` skips it. The look was approved by the owner on a sample made from `vdo.mp4`.

**Alternatives:** Customer-chosen company templates behind a switch (D-058); no banners.

**Why:** Owner's request after the first real videos: videos should look like `vdo.mp4`.

**Trade-off:** About 5 to 15 s of server CPU per video; the AI video is re-encoded once.

**Validation:** Tests: part order, emblem only during the AI part, AI sound kept, retry, fallback after 3 failures, restart, one capture in every path; the owner approved the sample.

---

## D-067 — The banner is the customer's own uploaded image, and choosing one is required

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** A "Banners" tab lets each customer upload logo or banner images (PNG, JPEG, WebP; up to 5 MB; 200 to 4000 px; 20 per customer; private to the customer). After the voice is made, the customer must choose one of their banners before "Approve and make video"; the server refuses approval without one (422 `fields.banner_id`; 404 `banner_not_found` for another customer's). The job keeps its own copy of the image. The opening (2 s, fade and slow zoom on a background taken from the image's corners), the corner emblem and the closing (3 s) are made from that image with ffmpeg (`app/media/branding.py`) at the AI video's measured size. Text such as a name or a date must be part of the uploaded image.

**Alternatives:** One fixed banner for every video (the first reading of D-066); company templates (D-018, D-058).

**Why:** Owner: "not a single banner for everything. User will upload it... Without banner he cannot generate the video."

**Trade-off:** A new customer must upload a banner before the first video. The animation is simple (fade and zoom); richer motion needs designed clips.

**Validation:** Tests: library limits and privacy; approval refused without a banner or with someone else's; the final video is built from the job's own copy even after the banner is deleted; one capture.

---

## D-068 — Finished videos are stored in the owner's S3 bucket (boto3)

**Status:** Confirmed (owner, 2026-11-17; replaces the storage part of D-065) · 2026-11-17 · Area: backend

**Choice:** With `AVATAR_S3_BUCKET` set, the AI video from fal.ai and the final video with banners are both uploaded to a private S3 bucket (`videos/<job id>/ai.mp4` and `video.mp4`). The job stores the keys; `GET /jobs/{id}/video` checks the owner and redirects to a signed link valid for one hour. On EC2 the instance role gives access; no AWS keys are stored. New dependency: `boto3`. Without a bucket (development) files stay on local disk. If S3 fails three times the customer still gets the video from fal's link (D-065) and the job is flagged. A bucket lifecycle rule deletes videos after 30 days (D-054); the bucket's CORS must allow GET from the site for the in-page download.

**Alternatives:** Keep only fal.ai's link (D-065); upload the joined file to fal storage; the server's disk.

**Why:** Owner: "the video generated should be stored into S3... rendered from the S3".

**Trade-off:** One more service and dependency; signed links from an instance role can expire early when the role's credentials rotate. Not verified against a real bucket: Not verified — requires documentation review, execution, or live integration testing.

**Validation:** Tests with a fake storage and a stubbed boto3 client: both keys stored, redirect for the owner, 404 for others, 410 after expiry, fallback when S3 is down. A real-bucket run happens at deployment.

---

## D-069 — Every customer screen works on phones, tablets and desktops

**Status:** Confirmed (owner, 2026-11-17; the device matrix is an engineering assumption) · 2026-11-17 · Area: frontend

**Choice:** Every customer screen and dialog is built and checked for phones, tablets and desktops, replacing the desktop-only rule (D-033) and restoring D-027 in full. The work is its own priority milestone, M3.5, placed before all unfinished work. "Every device" is written as a tested range (assumed): every width from 320 px to 1920 px, portrait and landscape, in Chromium (Android Chrome) and WebKit (iOS Safari). The existing breakpoints stay: phone below 768 px, tablet 768 to 1023 px, desktop from 1024 px. Screens with a phone drawing (Log in, Home, Create, Wallet) follow it; the others follow the written rules in UX.md section 5 and the per-screen notes in M3.5-PLAN.md. On phones the bottom bar shows Home, Create, Videos, Wallet and "More", and "More" opens a sheet with Scripts, Banners and Account. One development dependency is added for the width checks: `@playwright/test`.

**Alternatives:** Keep desktop only (D-033). Fix only the screens that break worst on a phone (log in, wallet). Draw a phone design for every screen before building. A separate mobile site or a native app (R-32, deferred).

**Why:** The owner asked for it: "I want this website to be enterprises level responsive. For mobile views like Android, iOS and tablets, all the devices should support responsiveness of this website", "a separate dedicated milestone", "this needs to be done on priority". The videos themselves are mostly watched on phones (D-063).

**Trade-off:** The first customer release (T-558 to T-560) and the remaining M5 polish wait behind this milestone. Screens without a phone drawing are laid out by rule, not by an approved picture. Every later screen costs more to build and check. An emulated browser cannot show notch spacing, the iOS address bar, zoom on input focus or the on-screen keyboard, so those rest on the owner's real-device check (T-364).

**Validation:** An automated browser run in mock mode over every screen and dialog at widths 320, 360, 390, 430, 768, 820, 1024, 1280, 1440 and 1920 px plus phone and tablet landscape, in both engines: no sideways scrolling, standalone controls at least 44 px, inputs at least 16 px on phones, nothing under the bottom bar; screenshots looked at (T-363). Then the owner's real-device check (T-364).

---

## D-070 — A merger agent merges parallel branches; Fable reviews the result

**Status:** Confirmed (owner approved the M3.5 plan and the lead skill, 2026-11-17) · 2026-11-17 · Area: both

**Choice:** From M3.5, work run through the `/lead` skill (`.claude/skills/lead/SKILL.md`) uses a merger agent (Opus) to merge each approved branch into `development`, one at a time, re-run the checks and update the tracker. Fable, as lead, reads the merged diff and the evidence and accepts or sends it back. This changes one sentence of D-022 ("Fable merges one branch at a time"); lanes, single file ownership and worktrees stay as D-022 set them.

**Alternatives:** Fable keeps merging itself (D-022 as written). Builders merge their own branches.

**Why:** The owner imported the lead skill, which separates planning and review from merging so the lead's attention stays on analysis and acceptance.

**Trade-off:** One more agent per phase and its cost. The lead no longer sees every conflict first-hand, so it must read the merged diff, not the merger's summary.

**Validation:** After every merge the frontend check and the backend mock tests pass, and the tracker cross-check passes; the lead's review of the merged diff is recorded in the milestone report.

---

## D-071 — Preset voices are spoken by Gemini TTS in all three languages

**Status:** Confirmed (owner approved the M5.6 plan, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** The customer chooses a gender and then one of five voices of that gender: female Kore, Zephyr, Aoede, Leda, Despina; male Puck, Charon, Fenrir, Orus, Achird. A chosen preset is spoken by `fal-ai/gemini-3.1-flash-tts` in English, Hindi and Punjabi. The catalogue is a setting. A job that sends no voice choice behaves exactly as before.

**Alternatives:** MiniMax preset voices (their ids and genders could not be verified on fal.ai's pages); Kokoro (no Punjabi, and no stated gender for its Hindi voices).

**Why:** One catalogue with the same voices in every language, and a gender for every voice stated on Google Cloud's Gemini-TTS page (read 2026-11-17).

**Trade-off:** Gemini TTS has not run live here for English or Hindi, and Google lists Punjabi as Preview. Not verified — requires documentation review, execution, or live integration testing.

**Validation:** Mock tests of the arguments sent for each language and preset; an unknown preset is refused. Real sound waits for an owner-run test (D-076).

---

## D-072 — Punjabi in the customer's own voice is a spoken script

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** For Punjabi the customer records themselves reading the script. The recording is checked, converted and used directly as the job's audio; no voice model is called. The voice step costs 10 credits, the same as a generated voice. The job starts at the listen-and-approve step.

**Alternatives:** Cloning for Punjabi (no fal.ai model lists Punjabi for cloning); a provider outside fal.ai (a new integration); 0 credits for the voice step.

**Why:** Owner: it must be the customer's own voice in Punjabi, and the price is 10 credits.

**Trade-off:** The customer reads the whole script aloud for every video, and the script text may differ from what was said.

**Validation:** Mock tests: a spoken job reaches `audio_ready` with 10 credits charged and the price from the measured length; bad recordings are refused before any charge.

---

## D-073 — A recorded voice needs its own consent: own voice only

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Recording a voice requires a second checkbox, separate from the photo consent: "This is my own voice, and I agree to it being sent to our video provider to make this video." Its version and time are stored on the job. Without it no recording is accepted.

**Alternatives:** One combined consent for photo and voice; allowing another person's voice with their permission.

**Why:** Owner chose own voice only. fal.ai's acceptable-use policy requires the person's consent and leaves collecting it to the app.

**Trade-off:** A customer cannot use a colleague's voice even with permission.

**Validation:** Tests: a recording without consent, or with an old consent version, is refused with nothing charged or stored.

---

## D-074 — Voice samples are made once and stored

**Status:** Confirmed (owner approved the M5.6 plan, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Each preset voice has one stored sample clip per language, speaking a fixed sentence: 30 clips. The customer plays them free, as often as they like, from `GET /voice-presets/{id}/sample`. A staff command makes the missing clips and never remakes one that exists.

**Alternatives:** Speaking the customer's own script in the chosen voice on every click (a paid call per click, slow, and open to abuse).

**Why:** Owner: the selected voice must be playable before continuing, so the customer knows how the video will sound.

**Trade-off:** The sample is not the customer's script. They hear their real script at the listen-and-approve step before any video is paid for. Until the owner runs the real sample test, the clips are mock tones.

**Validation:** Mock tests: the command makes 30 clips, a second run makes none, the route serves a clip and answers 404 when it is missing.

---

## D-075 — Voice cloning ("My voices") is deferred to a second release

**Status:** Confirmed (owner, 2026-11-17) · 2026-11-17 · Area: backend

**Choice:** Cloning a recorded voice is not built in M5.6. The agreed outline is kept for later: up to 3 saved voices per account, 150 credits once per voice and then 10 per video, 150 returned on a clear failure and kept until staff review when the outcome is unclear, MiniMax voice-clone with one short speech call straight after cloning so the provider keeps the voice.

**Alternatives:** Building cloning now on the mock provider; making an exception to the email gate to test first.

**Why:** No fal.ai page shows how a cloned voice id is passed to the speech model, and its Hindi quality is unknown. The owner chose to split the work after the plan review.

**Trade-off:** English and Hindi customers cannot use their own voice until the second release.

**Validation:** The second release starts only after an owner-run clone test passes (D-076). Not verified — requires documentation review, execution, or live integration testing.

---

## D-076 — No real testing by engineering: the whole platform is built and tested on mock data

**Status:** Confirmed (owner, 2026-11-17; tightens D-021) · 2026-11-17 · Area: backend

**Choice:** Engineering and its agents never run a real fal.ai or Razorpay call. All development and testing uses the mock provider and mock payments. A small real test happens only when engineering explicitly asks the owner for that one test, stating what it proves and its cost, and the owner agrees; the owner may run it themselves. Plans must not assume a real run will happen.

**Alternatives:** Per-run approval with engineering running the test (D-021 as first written).

**Why:** Owner: "do not perform the real testing. Use mock data... I cannot afford the real testing. I will do the test for the small test cases, but you have to explicitly ask for me."

**Trade-off:** Provider behaviour stays unproven for longer; work is reported MOCK-VERIFIED and the unverified items are listed.

**Validation:** Every delegation brief carries this rule; commands that could reach a paid provider refuse to run without an explicit flag.

---

## D-077 — Browser layout checks use Playwright as a development dependency

**Status:** Confirmed (owner approved the M3.5 plan, 2026-11-17) · 2026-11-17 · Area: frontend

**Choice:** `@playwright/test` 1.65.1 pinned as a dev dependency; `npm run e2e` runs the device matrix against a mock-mode backend started with `npm run e2e:backend -- up`; it never starts servers itself and aborts unless the backend reports the mock provider.

**Alternatives:** Scratchpad-only Playwright scripts as in earlier milestones; visual snapshot testing service; no browser checks.

**Why:** Unit tests run in jsdom with no layout, so nothing in the repository could detect a responsive fault (D-069).

**Trade-off:** One more dev dependency and about 7 minutes per full run; emulated engines are not real devices.

**Validation:** The suite's mock-mode guard was shown to abort on a non-mock backend; the full matrix reports per-check fault counts.

---

## D-078 — Frontend integration of voice choice starts

**Status:** Confirmed (owner, 2026-11-18) · 2026-11-18 · Area: frontend

**Choice:** The voice choice built in M5.6 (preset voices with sample playback, and the Punjabi spoken script) is added to the Create screen, together with voice cloning (D-079), as milestone M5.7 on the `voice-integration` branch. The `responsive` rebuild is already merged into `development`, so `frontend/` is open again and the generated API types are regenerated.

**Alternatives:** Keeping the frontend frozen until a later milestone.

**Why:** The owner asked for the voice choice to be built on the frontend and the backend, end to end.

**Trade-off:** The live backend at `api.sptel.in` has to be deployed with the voice routes before the new frontend goes to production. The frontend hides the voice picker when `/config` has no `voice_options`, so an old backend keeps today's default voice.

**Validation:** Vitest and Playwright on the mock stack (D-076, D-077); a Vercel preview build check.

---

## D-079 — Voice cloning ("My voices") is brought forward: up to 5 voices per account

**Status:** Confirmed (owner, 2026-11-18; reverses D-075) · 2026-11-18 · Area: backend

**Choice:** Cloning is built now in M5.7 on the mock provider. A customer records a sample of their own voice (at least 10 seconds) in the browser; `fal-ai/minimax/voice-clone` makes a voice, and one short speech call follows at once so the provider keeps it. Up to 5 voices per account; 150 credits once per voice, then 10 credits per video's voice; 150 returned on a clear failure, kept until staff review when the outcome is unclear; never retried automatically. Clone languages are English and Hindi (MiniMax `language_boost` has no Punjabi). Q-23 is accepted: deleting a voice deletes our copy only.

**Alternatives:** Keeping the deferral (D-075); a cap of 3 voices.

**Why:** Owner request, 2026-11-18.

**Trade-off:** How a `custom_voice_id` is passed to the speech model is still not shown on any fal.ai page (`voice_setting.voice_id` is the likely field). Until a live test passes, cloning is MOCK-VERIFIED only and may fail live.

**Validation:** Mock tests of the cap, consent, ownership, charges and refunds. One owner-approved live test (about $1.60: one clone, one English and one Hindi speech call) before launch (D-076). Not verified — requires documentation review, execution, or live integration testing.

---

## D-080 — Cloning has its own consent, needs a confirmed email, and is off with the real provider until switched on

**Status:** Assumed (engineering default taken while the owner was away, 2026-11-18; owner to confirm) · 2026-11-18 · Area: backend

**Choice:** `POST /my-voices` needs a confirmed email (403 `email_not_verified`), as making a video does. Cloning has its own consent wording and version (`clone_consent_text`, "2026-11-18"): "This is my own voice. I agree to it being sent to our voice provider to make a copy of my voice for my videos. The provider may keep that copy even after I delete it here." `AVATAR_CLONING_ENABLED` switches cloning; unset, it is on with the mock provider and off with fal.

**Alternatives:** Reusing the M5.6 voice consent ("to make this video"); cloning on by default everywhere.

**Why:** A clone charges 150 credits and keeps a biometric copy at the provider after our delete (Q-23), so the consent must say so; the live clone contract is unverified (R-94), so customers must not be charged for it before the owner's live test.

**Trade-off:** Production shows no "My voices" until the owner sets the switch. The consent wording needs the owner's (and possibly legal) review.

**Validation:** Mock tests for the 403, the consent version and the switch's default rule (T-591 round 1).

---

## D-081 — Which clone failures return the 150 credits

**Status:** Assumed (engineering default from the T-596 review, 2026-11-18; owner to confirm) · 2026-11-18 · Area: backend

**Choice:** The clone is submitted once and its status polled, as videos are. A refusal at submit (4xx), a finished-with-error request, or a 4xx result other than 408/409/429 returns the credits (`failed`). Any error after submission while checking status, a 408/409/429/5xx result, or a timeout keeps the charge for staff review (`needs_review`). Never resubmitted. A voice still being made cannot be deleted (409 `voice_busy`); shutdown waits up to 10 s for clones.

**Alternatives:** One call that submits and waits (`subscribe_async`), where any 4xx on a status check refunded although fal may still finish and bill the clone.

**Why:** backend/CLAUDE.md money rule 5: never retry a paid call with an unknown outcome; return credits only on a clear failure.

**Trade-off:** Some customers wait for staff after a provider hiccup instead of an instant refund.

**Validation:** Mock tests per error class (test_m57_provider.py). How fal reports and bills each case: Not verified — requires documentation review, execution, or live integration testing (R-94).

## D-083 — The approved opening and closing cards (portrait), with the speaker's name

**Status:** Confirmed (owner, 2026-11-20, from the reference video `updated.mp4` and the portrait samples) · 2026-11-20 · Area: backend

**Choice:** `media/branding.py` draws the cards with Pillow and pipes the frames to ffmpeg. Opening card (2.0 s): navy background glowing behind the centre, faint circles drifting outward, a few twinkling dots; the banner image settles into the centre with a soft orange glow. During the speech only the banner image is shown, top-right (the emblem, unchanged). Closing card (4.0 s, was 3.0 s): the banner image, then the speaker's name with an orange underline, a short rule, and the account credit (D-085), each line coming into focus in turn. The name is optional, typed when approving (`ApproveIn.speaker_name`, at most 60 characters, no title line) and stored in `jobs.speaker_name`. Crossfades stay 0.4 s in and 0.5 s out (`joining.compose` unchanged). Portrait and square frames stack the card; a landscape frame (older jobs only, D-084) puts the image left and the text right. Replaces the look of D-066 and D-067's plain coloured cards; D-067's rule that the job keeps its own banner copy stands.

**Alternatives:** Keep ffmpeg-only filters (this build has no `drawtext`, so no text was possible); a lower-third name plate and a banner bar during the speech (shown to the owner on 2026-11-20 and replaced by the reference look); a name and title on the card (owner: name only).

**Why:** The owner's reference shows exactly this structure; text on the card needs a text renderer, and Pillow is already a dependency.

**Trade-off:** Cards are rendered frame by frame in Python: about 2 s of CPU per second of card at 816x1120 (both cards about 4 s), inside the free assembling step. The closing card is 1 s longer.

**Validation:** `tests/test_branding.py` (durations, size, frame rate, silent track, logo position, text drawn, landscape layout, no partial files) and `tests/test_brand_cards.py`; `scripts/brand_samples.py` run on the owner's sample videos (2026-11-20). Generated media inspected frame by frame; motion judged by the owner.

## D-084 — Videos are portrait only; other photos are extended to portrait before the voice is paid for

**Status:** Confirmed (owner, 2026-11-20: "everything will be done in the portrait mode"; the thresholds 0.85 and 3:4 are engineering defaults) · 2026-11-20 · Area: backend

**Choice:** At upload, a photo at most 0.85 as wide as it is tall (`portrait_max_width_ratio`) is used as it is. A wider photo (square or landscape) goes to `provider.reframe_portrait`, which returns it at 3:4 (`portrait_target_ratio`) with the person whole, before the voice is charged; the job records `image_reframed`. The mock provider centres the whole photo on a taller canvas filled with a blurred copy of it (free). The fal provider refuses with "Please upload a portrait photo" until an AI reframe model is chosen, priced and approved (R-102, Gate C); no paid reframe call exists.

**Alternatives:** Reject non-portrait photos outright; crop to portrait (cuts people off); build the fal call now from memory (forbidden without verified documentation, parent CLAUDE.md §4).

**Why:** The owner wants every video portrait and asked for AI to make a portrait image when the photo is not; mock-first lets the whole flow be tested for free.

**Trade-off:** With the real provider, square and landscape photos are refused until R-102 is settled. The reframe is synchronous inside job creation; a real model will need it to become an async step with its own failure and refund rules.

**Validation:** `tests/test_brand_cards.py` (thresholds, 3:4 result with the photo whole, refusal is a 422 on `image` with no charge, fal refuses). Real model: Not verified — requires documentation review, execution, or live integration testing (R-102).

## D-085 — The credit line belongs to the account; each job keeps its own copy

**Status:** Confirmed (owner, 2026-11-20: per account) · 2026-11-20 · Area: backend

**Choice:** `users.credit_name`, `credit_phone`, `credit_tagline`, set on the Account page through `GET`/`PUT /api/v1/account/credit` (name at most 40, tagline at most 60, phone digits with + - ( ) and at least 6 digits). An empty name removes the credit. At approval the job copies the three values into `jobs.credit_*`, so later edits never change a made video. The closing card shows the tagline, then "Created by: <name> · <phone>" with the name and phone in orange. Card text (name, credit) is limited to English letters, digits and simple punctuation (R-101).

**Alternatives:** One fixed credit for the whole server; typing the credit on every video.

**Why:** Each agency makes videos for its own clients and wants its own credit on them.

**Trade-off:** Names in Gurmukhi or Devanagari are refused for now.

**Validation:** `tests/test_brand_cards.py` (per-account, validation errors, clearing, the job's copy) and `tests/test_access_matrix.py` (only the caller's own row).

## D-086 — Card text uses the bundled Noto Sans font

**Status:** Proposed (engineering default, 2026-11-20) · 2026-11-20 · Area: backend

**Choice:** `backend/app/media/fonts/NotoSans.ttf` (variable font, SIL Open Font License 1.1, licence file beside it, about 2 MB) is shipped with the code and used for all card text, with weights chosen by name (Regular, SemiBold, Bold). No Python dependency is added.

**Alternatives:** System fonts (differ between a Mac and the server's Debian image; the samples used Avenir, which may not be shipped); Inter or Open Sans (similar).

**Why:** The look must be the same on every machine; Noto Sans is close to the reference's typeface and is free to ship.

**Trade-off:** 2 MB in the image; Latin only (Gurmukhi needs Noto Sans Gurmukhi plus complex-script shaping, R-101).

**Validation:** Branding tests render text with it; `render_brand_clips` refuses with a clear error if the file is missing.

## D-087 — Paid fal.ai Gemini is the default speech route; Kokoro or Piper sit behind the voice adapter as fallback (US-048)

**Status:** Proposed (engineering default, 2026-12-11; live 20+5 benchmark awaits Gate C owner approval) · 2026-12-11 · Area: backend

**Choice:** Keep the paid `fal.ai` route (`fal-ai/gemini-3.1-flash-tts`) as the default speech route rather than Google AI Studio's free tier. Name **`Kokoro`** (already integrated via `AVATAR_VOICE=kokoro` in `FalProvider.synthesize_speech`) or **`Piper`** (self-hosted local TTS) as the fallback behind the `Provider` voice adapter (`docs/GEMINI-VOICE-ROUTE-DECISION.md`).

**Alternatives:** Route speech synthesis through Google AI Studio's unpaid free tier.

**Why:** Google AI Studio's free tier imposes per-project RPM/TPM/RPD daily caps and its terms permit inputs/outputs to be used to improve Google products (including human review). Because customer video scripts are private, the paid route is the default unless the owner explicitly decides otherwise.

**Trade-off:** Every live speech request pays fal.ai (`$0.05` per `1,000` characters for Gemini; `$0.02` for Kokoro fallback on English/Hindi) instead of `$0.00` free-tier quota, and Kokoro lacks Punjabi/30-voice parity while Piper would require hosting voice models on the backend server.

**Validation:** `backend/app/voice_presets/bench_limits.py` (`20` sequential + `5` parallel harness with `--confirm-paid-run` Gate C guard) and `backend/tests/test_us048_voice_limits.py` (`MOCK-VERIFIED`: 20+5 mock run, simulated `429` tracking, Gate C refusal, and Kokoro fallback routing). Live `fal.ai` run awaits owner approval (`Gate C`).

## D-088 — The reconciler makes at most two paid preview calls per voice

**Status:** Proposed (engineering default under money rule 5, 2026-12-11; owner to confirm) · 2026-12-11 · Area: backend

**Choice:** For a `needs_review` voice that has a provider voice id but no preview, the reconciler makes the paid preview speech call at most `clone_preview_recovery_max_attempts` times (2). Each try is counted in `cloned_voices.preview_recovery_attempts` (migration 0019) with a compare-and-set before the call, so a crash mid-call also counts. After the last try the voice stays `needs_review` and staff finish it (`python -m app.my_voices.staff`). Polling a queued clone is not limited.

**Alternatives:** Keep retrying every 30 s with no limit (as US-042 shipped); make no automatic preview call at all and leave every such voice to staff.

**Why:** With the real provider each try is a paid MiniMax call, and a call that keeps failing (for example a voice id the speech model refuses) would be paid for every 30 s for ever. Money rule 5 forbids repeating paid calls without a bound. Two tries still recover a voice after a one-off failure without staff.

**Trade-off:** A voice whose two tries both fail waits for staff even if the provider recovers later; staff then use `mark-ready` (no preview clip) or `refund`. Worst case per voice: two speech calls of the short lock-in sentence (well under $0.01 at $0.10 per 1,000 characters).

**Validation:** `backend/tests/test_m57_my_voices.py`: `test_preview_recovery_stops_after_the_capped_number_of_paid_tries` and `test_preview_recovery_counts_a_successful_try`; `backend/tests/test_m57_migration.py::test_0019_up_and_down`. MOCK-VERIFIED; no live run.

## D-089 — Claude runs through Claude Code's CLI (`claude -p`); a backend scheduler runs YouTube prompts at set times

**Status:** Proposed (owner request, 2026-12-17) · 2026-12-17 · Area: backend

**Choice:** Every Claude call (US-049 script generation, the YouTube scene planner and Atelier HTML in the backend and in `openmontage_worker`) runs `claude -p --output-format json` as a subprocess instead of posting to the Anthropic Messages API. The prompt goes on stdin, the system prompt through `--system-prompt-file`; `--tools ""`, `--max-turns 1`, `--setting-sources ""`, `--strict-mcp-config` and an empty temporary working directory make it a plain completion. `AVATAR_CLAUDE_MODE=cli|mock` (empty follows `AVATAR_PROVIDER`, so mock stays free) and `CLAUDE_CLI_PATH` choose it. A `youtube_schedules` table plus a backend loop (`YT_SCHEDULER_*`) enqueue a normal YouTube job at `run_at`, once or every N minutes (N ≥ 15), through the existing `enqueue` with idempotency key `sched-<id>-<run>` and a compare-and-set advance.

**Alternatives:** Keep the HTTP API; the Claude Agent SDK (a new dependency); `--bare` mode (accepts only `ANTHROPIC_API_KEY`, so no subscription or `setup-token` login); an external cron or APScheduler (new dependency, no idempotency with our ledger); replaying every missed slot after downtime.

**Why:** The owner asked for `claude -p` with any supported Claude Code login on macOS, Linux, Windows and servers. The CLI reads its own credential (Bedrock/Vertex, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `apiKeyHelper`, `CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`, or `claude auth login`). Stdin and a prompt file avoid Windows command-line length and quoting limits. Reusing `enqueue` keeps one credit-hold path (money rules 3, 9); the idempotency key makes a crash or two backend instances produce one job per run.

**Trade-off:** About one second of CLI start-up per call; the CLI has no `temperature` or `max_tokens` flag (output length is set by the prompts); Anthropic prompt-cache `cache_control` blocks are flattened into one system prompt; images must ship the CLI (`INSTALL_CLAUDE_CLI` build argument, `CLAUDE_CONFIG_DIR=/data/claude-cli`). Missed repeating slots run once, then skip ahead (no wallet drain). Schedules are API-only; no UI was added.

**Validation:** `backend/tests/test_claude_cli_and_scheduler.py` (fake `claude` executable: arguments, stdin, isolation, auth env, failure, timeout; scheduler one-shot, repeat, crash, two-instance race, credits, owner-only routes) and the access matrix — `MOCK-VERIFIED`. Flags and the no-credential JSON result were checked against Claude Code 2.1.345 without a billed call. One owner-approved live call (2026-12-17, the owner's Claude Code login, script prompt, `--model claude-opus-4-1`): returned pure JSON in 23 s for $0.067 with the system prompt cached (2,258 tokens written); the CLI reported model `claude-opus-5-5`, not the requested one; the plan failed only `character_bible.visual_spec` ≤ 400 characters (the repair loop was not run, to keep it to one call). CLI path `VERIFIED` for one call; script quality not verified.

## D-090 — Every Claude call uses Claude Opus 5.5 only

**Status:** Confirmed (owner, 2026-12-17) · 2026-12-17 · Area: backend

**Choice:** Script draft, final and repair calls, the YouTube planner and the Atelier HTML (backend and `openmontage_worker`) all run `claude -p --model claude-opus-5-5`. The model is a constant (`CLAUDE_MODEL` in `app/core/config.py` and `openmontage_worker/config.py`); `AVATAR_SCRIPT_DRAFT_MODEL` and `AVATAR_SCRIPT_FINAL_MODEL` are no longer read (a different value is logged and ignored), and `Settings` / `WorkerSettings` refuse any other model. The CLI runner rejects a result whose `modelUsage` names a different model.

**Alternatives:** Keep Sonnet for drafts and the planner; keep the models configurable with Opus 5.5 as the default (an old `backend/.env` value would silently win).

**Why:** Owner instruction. The approved live call (D-089) showed the CLI can answer with a different model than requested, so the pin is enforced on the result as well as the request.

**Trade-off:** Opus 5.5 for every stage costs more per call than a Sonnet draft or planner; there is no cheaper fallback model, so if Opus 5.5 is unavailable the call fails (script: 502 "please try again"; YouTube planner and Atelier: the offline plan and animated template).

**Validation:** `backend/tests/test_claude_cli_and_scheduler.py` (`test_every_claude_call_is_pinned_to_opus_5_5`, `test_answer_from_another_model_is_rejected`) and `test_us049_idea_to_script.py` — `MOCK-VERIFIED`. The D-089 live call was answered by `claude-opus-5-5`.

## D-091 — Reference-library style guide with a reusable house cast; autonomous Claude calls; live terminal logs

**Status:** Proposed (owner request, 2026-12-17) · 2026-12-17 · Area: backend

**Choice:** (1) The owner's Google Sheet "Cartoon Shorts Reference Library" is snapshotted to `backend/app/youtube/reference/reference_library.csv` (same columns; refresh by downloading the sheet as CSV). `style_guide.py` picks the 3 references nearest each job's topic and pipeline and adds them, as technique notes only, to the YouTube planner and Atelier prompts, together with a fixed original **house cast** (Pip and Nova) with a ready inline-SVG rig, palette and animation rules, so characters are reused instead of designed per video. (2) Every `claude -p` call starts with `AUTONOMOUS_PREAMBLE` (never ask, never wait for approval, pick the recommended option, finish in one response, output only the format) and runs with `--permission-prompts none`. (3) Claude runs with `--output-format stream-json --verbose --include-partial-messages`; it and the OpenMontage render stream to the log line by line (`app/core/live_process.py`), with a heartbeat while quiet, and each YouTube job logs `[1/5]`…`[5/5]` stages, completion time and cost, or `FAILED` with the reason. `AVATAR_LOG_LEVEL` sets verbosity; Python warnings go to the same log.

**Alternatives:** Read the sheet live through the Google Sheets API (credentials on every server, network dependency, no offline tests); copy the references' characters or creators' looks (the sheet marks most as study-only / permission required, e.g. "Do not copy Koro"); a per-job interactive approval step (contradicts unattended scheduling); `--output-format json` with a heartbeat only (no sign of progress during long generations).

**Why:** Owner request for visual consistency, no unnecessary character design, unattended runs and real-time visibility. The sheet has no downloadable assets ("Related Asset Availability": Not Available / Not Verified), so the reusable asset is the house cast rig; references contribute pacing, staging and gag structure.

**Trade-off:** The CSV must be refreshed by hand when the sheet changes. Reference selection is keyword-based, not semantic. The house cast fits flat 2D explainers best; 3D-styled references inform pacing, not rendering. Logs never contain prompts, script text or Claude's answer (customer-protection rule 4): only stages, sizes, timings, models and costs. OpenMontage output lines are logged as printed (truncated to 400 characters). The deterministic fallback template (when Claude is off or fails) is unchanged and does not draw the house cast.

**Validation:** `backend/tests/test_claude_cli_and_scheduler.py` — preamble, `--permission-prompts none`, stream-json progress logged without prompt or answer text, `run_live` streaming/heartbeat/timeout, reference snapshot (19 rows) and technique-only brief, worker copies identical — `MOCK-VERIFIED`. End-to-end on the real backend and OpenMontage HyperFrames render with a stand-in `claude`: scheduled prompt → planner and Atelier calls received the preamble, house cast, rig and 3 references → 15 s 1920×1080 video with Pip rendered; the first run exposed limbs detaching under GSAP (CSS transform-origin is ignored on SVG), fixed by per-part `data-origin` used as GSAP `transformOrigin`. Owner-approved live job (2026-12-17, one job, claude.ai login, mock voice): the planner call on Opus 5.5 answered in 10.6 s ($0.0354, 926 output tokens) and its scenes were used; the Atelier call thought for ~155 s with no output, was still writing at 180 s and hit the then 180 s limit, so the job completed on the fallback template. Changes from that: `CLAUDE_CLI_TIMEOUT_SECONDS` defaults to 600 (an upper limit), and a `thinking...` line is logged every 10 s before the first answer text. The cost of a timed-out call is not reported by the CLI and is missing from the job's cost. Quality of a Claude-authored Atelier page is still not verified.

**Owner report 2026-12-17 (two failed jobs):** with Claude off, a long prompt made the fallback template's full-width text card grow over the scene badge; `hyperframes check` failed with `text_occluded` and the job failed. Fixed in both template copies: card `max-width: 1400px` (clear of the badge), on-screen narration shortened to 220 characters (the voiceover keeps all of it), headline 2 lines and narration 4 lines at most, headline line-height 1.2 (1.12 failed `clipped_text` by 3 px). The rebuilt page of the failed job passes `hyperframes check` (all six sections). The job error shown in the app was OpenMontage's raw output; it is now a plain message, and the reason stays in the `FAILED` log line (customer-protection rule 3).

## D-092 — Claude is on by default; no offline planner or template fallback for YouTube videos

**Status:** Confirmed (owner report, 2026-12-17) · 2026-12-17 · Area: backend, openmontage_worker

**Choice:** `AVATAR_CLAUDE_MODE` empty means `cli` (Claude on) whatever `AVATAR_PROVIDER` is; only `AVATAR_CLAUDE_MODE=mock` turns it off. In OpenMontage mode a YouTube video is made by Claude or not at all: the offline planner and the text template are removed. The Atelier page must have an `ff-char` character in every scene (checked by `character_page_problems`); a rejected page goes back to Claude once, and a `hyperframes check` failure goes back once with the findings. With Claude off, `POST /youtube/jobs` returns 503 `youtube_unavailable` (in-process worker) and a queued job fails with a plain message. A failed render shows the customer "We could not render this video…"; the reason stays in the `FAILED` log line.

**Alternatives:** Keep the template as a fallback (the owner saw text-only videos marked Ready and rejected that); retry Claude without limit.

**Why:** Owner report: Claude was not running and the video used the old text template. A silent fallback hid the failure and marked a wrong video as Ready.

**Trade-off:** When Claude is unavailable, videos fail instead of producing something; the customer retries.

**Validation:** `test_claude_is_on_by_default_and_off_only_when_set`, `test_atelier_uses_claude_page_repairs_rejected_pages_and_never_uses_a_template`, `test_backend_job_uses_claude_repairs_check_failures_and_refuses_when_claude_off`, `test_failed_render_shows_customer_a_plain_message_not_raw_output` — `MOCK-VERIFIED`. A live job on 2026-12-17 (owner's machine) authored the animation in 567.7 s ($1.4067, 69,294 output tokens) and passed the character check; its final render result was not reported.

## D-093 — The worker runs OpenMontage's own pipeline through a Claude Code agent (agent mode)

**Status:** Confirmed (owner, 2026-12-18: "make it work like the local OpenMontage run, same quality; keep the Claude CLI") · 2026-12-18 · Area: openmontage_worker

**Choice:** `YT_AUTHOR_MODE=agent` (the default) replaces the single-call Atelier page in the worker. (1) Claude writes only the narration words (one `claude -p` call, no style rules). (2) Frameforge makes the voice, unchanged. (3) Claude Code runs as an agent in the OpenMontage repository (`--dangerously-skip-permissions`, `--permission-prompts none`, `--setting-sources project`, no tool or turn limit, `YT_AGENT_TIMEOUT_SECONDS` default 3600) and follows `AGENT_GUIDE.md` with the choices every good local run made (checked in the local projects' decision logs, 2026-12-18): `character-animation` pipeline, Remotion runtime, atelier composition, no music, and `approval_policy: full_run_preauth`, which is OpenMontage's own way to pre-authorize its approval gates. (4) The worker lays the Frameforge narration onto the agent's `projects/<id>/renders/final.mp4` (holding the last frame if the video is shorter) and removes the project folder. A request for a video without narration ("tell the story visually without narration or text", owner's first live test, 2026-12-18) is valid: Claude returns an empty narration, no voice is made, the agent is told the target length and to tell the story visually, and its video is kept as made. The house cast, palette and scene rules of D-091 are not sent in agent mode. `YT_AUTHOR_MODE=atelier` keeps the D-092 path. The worker image now holds Remotion (`npm ci` in `remotion-composer` and `npx remotion browser ensure`) and `sudo`.

**Security:** The agent runs commands, so: it runs as a separate user `agent` (uid 10002) through a sudoers rule that allows only `claude` and removing `ff-*` project folders; the worker makes `/data` (every customer's files, shared with the backend) mode 700 before each run and does not start the agent if it cannot; the agent's environment holds only Claude credentials and a few harmless settings, never the database URL or payment, storage or provider keys; the customer's text is fenced as content. The container still has internet access (the Claude API and Remotion need it), which Claude Code's own help advises against for skip-permissions mode: a prompt-injected agent could reach the internet, though it holds no customer data or secrets other than its own Claude credential.

**Alternatives:** Keep the single-call page (lower quality, the reason for this change); pass the D-091 style rules to the agent (owner: no strict prompt); let OpenMontage make its own voice (voice sources must not change); run the agent as the worker user (it could read all customers' files and the worker's secrets).

**Why:** The owner compared the deployed videos with the local OpenMontage runs. The local runs were Claude Code working through OpenMontage's 11-stage character-animation pipeline with its skills, rendering with Remotion and reviewing its own frames; the worker sent one prompt with no tools and used only OpenMontage's render step.

**Trade-off:** Each video takes much longer (local runs: not measured; limit 60 min) and uses several times more Claude usage than one call; on a subscription token the usage limit runs out sooner. The local videos had no narration, so timing a story to a fixed voice track is new for this pipeline. A failed agent run keeps its project folder in the container for diagnosis until the container restarts.

**Owner's first live test (2026-12-18):** the job failed at the narration step, before the agent ran, because the prompt asked for no narration and the code then required one; fixed as above.

**Validation:** `backend/tests/test_youtube_agent_mode.py` (agent environment, sudo command, prompt, data lock, narration muxing, worker end to end with a fake agent, failure paths, a no-narration video) — `MOCK-VERIFIED`. Not verified: a real agent run on the worker image (time, Claude usage, quality, that Remotion renders inside the container, that the agent follows the pre-authorization without stopping). Requires one owner-approved real run.

## D-094 — YouTube narration uses the free Mithi v2 Flash voice on the worker's CPU; talking heads keep fal.ai

**Status:** Accepted (owner approval relayed 2026-12-18) · 2026-12-18 · Area: worker

**Choice:** The YouTube worker speaks the narration with **Mithi v2 Flash** (Oomni AI, Apache-2.0, 99M parameters), run locally on the worker's CPU, instead of a fal.ai voice. The customer chooses only the language; each language has one fixed voice in `openmontage_worker/mithi_voice.py` (`MITHI_VOICES`: English `en`, Hindi `hi`, Punjabi `pa`, all Vaidehi, a v2 female voice). The voice "siddhant" is blocked. New worker-only settings: `YT_VOICE_ENGINE` (`mithi` default, or `fal` for the old fal.ai YouTube voices), `YT_MITHI_MODEL_DIR` (default `/opt/mithi`), `YT_MITHI_THREADS` (default 4). The model is baked into the worker image at Hugging Face commit `1fc0dd68496a2483508ec764d310146c41ff90be` and loaded once per worker process; nothing is downloaded at run time (`HF_HUB_OFFLINE=1`). Audio is written as 24 kHz mono 16-bit WAV, peak-limited to about -1 dBFS. Mock mode still makes a silent WAV and never loads the model. The talking-head videos (backend) are not changed and keep their fal.ai voice; the setting is separate because `AVATAR_VOICE` is shared with the backend, which refuses any value other than `minimax` or `kokoro`.

**New dependencies (worker image only):** `torch==2.9.1` (CPU index), `transformers==5.27.1`, `safetensors==0.8.0`, `sentencepiece==0.2.3`, `soundfile==0.14.0`, `misaki[en]==0.9.4`, `espeakng-loader==0.2.4`, `phonemizer-fork==3.3.2`, `spacy==3.8.21`, `en_core_web_sm==3.8.0`, `num2words==0.5.14`, `huggingface_hub` (build-time download). torch stays at 2.9: 2.16 removed `torch.jit.script`, which `curated-transformers` (pulled in by `misaki[en]`) still calls; the default index pulls several GB of CUDA, so the CPU index is used. The backend's own dependencies do not change.

**Alternatives:** Keep fal.ai (MiniMax / Kokoro / Gemini; natural, about $0.01–0.02 per video, needs a key); Kokoro locally (Apache-2.0, no Punjabi); Indic Parler-TTS (Apache-2.0, gated, heavier on CPU); Svara or Veena (Apache-2.0, 3B, need a GPU server); Chatterbox Multilingual (MIT, no Punjabi, watermark); Piper (GPL code, robotic); XTTS-v2, Meta MMS and Fish Speech (non-commercial licences); edge-tts (unofficial use of a Microsoft service). A voice picker for the customer (owner: language only).

**Why:** Owner request for a free voice. Mithi is the only option found that speaks all three YouTube languages, runs on CPU at about real time and allows commercial use. Local synthesis also keeps the narration text on our own server.

**Trade-off:** The worker image grows by about 1.5 GB and the voice step uses the CPU for roughly the length of the narration. The model card says intonation is "flatter" than human speech and there is no published listening study; some names, numbers and dates may be mispronounced; Hinglish is not stated as supported. Voice rights: Oomni says "siddhant" was made from another model's voice and cannot confirm its consent; the origin of the other voices is not stated on the card. The project is young (about 2,400 downloads a month), so updates may stop; the pinned copy keeps working. The 800-character narration limit of the fal.ai path is kept for Mithi too, pending the owner's decision on lifting it. Narration and picture are matched on total length, not per word.

**Validation:** `backend/tests/test_youtube_mithi_voice.py` (fixed voice per language, no "siddhant", peak limiting, unsupported language and empty or silent audio fail clearly, missing model fails clearly, voice step uses Mithi with no fal.ai call and no key, mock stays silent, `fal` engine keeps the old path, settings, nothing in `backend/app` uses Mithi) and `test_agent_mode_speaks_the_narration_with_mithi_not_fal` in `backend/tests/test_youtube_agent_mode.py` (agent mode, D-093, uses Mithi too) — `MOCK-VERIFIED`. The module was also run with the real model outside the image (2026-12-18, 8-core laptop, 4 threads): model loaded in 1.6 s; English 4.0 s of speech in 6.0 s, Hindi 4.6 s in 4.2 s, Punjabi 4.5 s in 3.8 s; 24 kHz mono, peak -1.0 dB. Earlier samples in 4 voices and 3 languages were heard and accepted by the owner. The image build speaks one line as the worker user and fails if it cannot. Not verified: a full YouTube video with the Mithi voice, the image build itself, speed and memory on the server.

## D-095 — The YouTube worker's page-writing Claude call gets its own 40-minute limit

**Status:** Accepted (owner request, 2026-12-18) · 2026-12-18 · Area: worker

**Choice:** The OpenMontage worker's Atelier call (Claude writes the whole animated HTML page in one answer) uses a new setting, `CLAUDE_ATELIER_TIMEOUT_SECONDS`, default **2400** (40 minutes). The planner and other Claude calls keep `CLAUDE_CLI_TIMEOUT_SECONDS` (600). Both must be above 0. The job's lease is renewed by the worker's heartbeat throughout, so a long call does not make the job look abandoned.

**Alternatives:** Raise `CLAUDE_CLI_TIMEOUT_SECONDS` for every call (a stuck planner call would then also wait 40 minutes); lower Claude's thinking effort (`CLAUDE_CODE_EFFORT_LEVEL`, not verified to take effect, may lower page quality; set aside by the owner for now); the agent mode on the `feat/openmontage-youtube-worker` branch, which splits the work into short steps (the long-term fix, not merged yet).

**Why:** Owner's local tests (2026-12-18, Opus 5.5): a 30 s English video's page call finished in 1062 s (123,393 output tokens for an 86,623-character page, so most of the output was thinking; $2.52) and the video completed in 1193 s; a 30 s Hindi video with a short prompt timed out at 1200 s. At the code's default of 600 s both would fail, and the deployed site uses this code.

**Trade-off:** A video can now take up to about 40 minutes in the page step, and up to twice that if the page fails the quality check and is rewritten once. A Claude call that is truly stuck holds the worker for up to 40 minutes before the job fails and the credits are returned. Long page calls use more of the Claude subscription's usage. This does not make videos faster.

**Validation:** `backend/tests/test_youtube_queue_and_worker.py` — the planner call gets 600 s and both page calls 2400 s; defaults, override and the above-0 check — `MOCK-VERIFIED`. Not verified: a real page call that needs more than 1200 s finishing under the new limit.

## D-096 — The YouTube worker keeps only the finished video on disk

**Status:** Accepted (agreed with the owner, 2026-12-18; built 2026-12-22) · 2026-12-22 · Area: worker

**Choice:** After the standalone worker completes a job, it deletes every working file in `data/youtube/<job>/` (voice file, `compose_inputs.json`, `hyperframes/`, scene images) and keeps only `final.mp4`, which the backend serves from disk. When S3 is on, the local `final.mp4` is deleted too, but only after the upload succeeded and the job was marked completed by this worker. A failed job's folder is deleted. Agent mode (D-093) now also deletes its OpenMontage project folder (`projects/ff-<job>`) when the run fails, not only when it succeeds. A worker whose lease was taken over by another worker does not delete anything, since that worker may be making the same video in the same folder. A cleanup error is logged and never fails a job.

**Alternatives:** Keep everything (disk fills with files nobody uses); keep the failed job's files for debugging (the FAILED log line already holds the reason; agreed that logs are enough); a separate scheduled cleanup job (more moving parts for the same result).

**Why:** Owner request: working files take disk space and no one reads them after the video is made. With S3 on, the job record has no local file name, so the backend never serves the local copy.

**Trade-off:** A failed job can no longer be inspected from its files; only the log line remains. The backend's own in-process render path (`backend/app/youtube/service.py`, used when the backend renders jobs itself) is not changed.

**Validation:** `backend/tests/test_youtube_queue_and_worker.py::test_worker_keeps_only_the_video_and_cleans_up_after_failure_or_s3` (only `final.mp4` kept without S3; folder deleted after a successful upload, and the file was present at upload time; failed render and failed upload leave no folder; a taken-over job is left alone), plus the Atelier and agent-mode end-to-end tests (only `final.mp4` left; agent project folder removed after a FAILED reply) — `MOCK-VERIFIED`. Turning the cleanup off makes these three tests fail. Not verified: a real S3 upload followed by deletion on the deployed worker.

## D-097 — Remotion's build cache in agent mode is capped at 2 GB

**Status:** Accepted (agreed with the owner, 2026-12-18; built 2026-12-22) · 2026-12-22 · Area: worker

**Choice:** Before each agent-mode job (D-093), the worker measures Remotion's webpack build cache, `/openmontage/remotion-composer/node_modules/.cache`, and deletes it when it is over `YT_REMOTION_CACHE_MAX_GB` (default 2, at least 1). The agent creates those files as user `agent`, so the worker deletes them through one new sudoers rule naming that exact path, with no wildcard. `node_modules/.remotion` (the headless browser) is never touched. A failure to clear is logged and never stops the job.

**Alternatives:** Clear it after every job (every video would rebuild the bundle from scratch); clear it on a timer (could hit a render in progress); never clear it (it only grows; 281 MB locally after a few videos, growth on the server not measured); turn Remotion's cache off (every render slower).

**Why:** Owner request: keep the worker's disk from filling. The cache only speeds up the next bundle, so deleting it never changes a video. Each worker container has its own OpenMontage copy inside the image (not a shared volume) and runs one job at a time, so clearing before a job cannot disturb another render.

**Trade-off:** The first job after a clear rebuilds the bundle and is slower; by how much is not measured. Measuring the folder adds a short walk of its files before each agent job.

**Validation:** `backend/tests/test_youtube_agent_mode.py` — kept under the limit, cleared over it with the browser folder kept, the exact sudo command as the agent user, a failure not raised, and the Dockerfile's sudo rule matching the deleted path — `MOCK-VERIFIED`. The sudoers rules were checked with `visudo -c` (parsed OK). Not verified: a clear inside the built worker image, and the slowdown of the next render.

## D-098 — The customer chooses how a YouTube video is made: Standard, Studio or Cinematic

**Status:** Accepted (owner request, 2026-12-22) · 2026-12-22 · Area: YouTube, worker, frontend

**Choice:** A new per-job field `mode` (`standard`, `studio`, `cinematic`) on `youtube_jobs` and `youtube_schedules` (migration 0023; existing rows become `standard`; a check constraint refuses other values). The YouTube page shows the three as cards from `GET /youtube/config` (`modes`: id, label, description, available). **Standard** is the single-call page (D-092). **Studio** ("Full creative process for richer animation") is agent mode (D-093). **Cinematic** ("Film-like 3D video. Coming soon.") is not available: the card is disabled and the API refuses it with 422 before any credits are held, because it needs a GPU (owner: a business decision for the client). Studio is available only where the OpenMontage worker makes videos (`YT_IN_PROCESS_WORKER=false`), or in mock mode, since the backend's in-process worker has no agent mode. The worker picks the path from the job's `mode`; a `cinematic` job that reaches it fails instead of being made another way. The worker setting `YT_AUTHOR_MODE` (D-093) is removed. Standard and Studio cost the same credits for now (owner: price is not a question yet). The website now uses the generated contract types for the YouTube routes, which were hand-written before.

**Alternatives:** Reuse `tier` (`premium` is charged when it fails, by the money rule for paid calls, so a failed Studio video would charge the customer); reuse `pipeline` (that is the requested style, sent to Claude as a hint, and its `cinematic` means a story style, not the 3D option); keep the worker-wide `YT_AUTHOR_MODE` (every customer would get the same path); store the choice in `plan_json` (the worker writes that field, and it is not validated).

**Why:** Owner (sir, 2026-12-22): offer agent mode as a second option beside the current one, without saying it takes longer, and a third, Cinematic, for film-like videos once a GPU is decided.

**Trade-off:** One more migration; a teammate adding another migration on a parallel branch must re-point one of the two at merge. Labels and descriptions live in the backend (`_MODES` in `backend/app/youtube/service.py`) so the page has no hard-coded list.

**Validation:** `backend/tests/test_youtube_queue_and_worker.py` (migration: old rows become standard, unknown mode refused, downgrade; config lists the three, Cinematic not available, a job keeps its mode, Cinematic refused with no credits held, Studio not offered by the in-process worker; the worker sends Studio to the agent and Standard and old rows to the single call, and refuses Cinematic), `backend/tests/test_claude_cli_and_scheduler.py` (a Studio schedule makes Studio jobs; a Cinematic schedule is refused), the agent-mode tests now use Studio jobs, and `frontend/src/features/youtube/YouTubePage.test.tsx` (three cards, Cinematic disabled, the chosen mode is sent and shown in the list) — `MOCK-VERIFIED`. Not verified: a real Studio and a real Standard video from the website on the deployed worker.

## D-099 — Cinematic is Studio's agent run with a true-3D brief, rendered on a GPU, behind a switch

**Status:** Accepted (owner, 2026-12-22) · 2026-12-22 · Area: YouTube, worker

**Choice:** The Cinematic option (D-098) makes a video the way the local "Moon" video was made (`cartoon-moon-catcher`, 2026-12-15): the same agent run as Studio (OpenMontage's `character-animation` pipeline, Remotion), plus a brief asking for one distance-field (ray-marched) scene in GLSL traced per pixel in Remotion, film lighting, soft shadows, depth of field, bloom and several camera setups, with no downloaded models or stock components and only original characters. The agent must pass the worker's GPU renderer to every Remotion command (`--gl=<YT_RENDER_GL>`) and never use `swangle` or `swiftshader`, and it is told the run's time limit so it times one still early. It is off by default: the backend offers it only with `YT_CINEMATIC_ENABLED=true` (and only where the OpenMontage worker makes videos, or in mock mode); otherwise the page shows "Coming soon" and the API refuses it. The worker accepts `YT_RENDER_GL` only as `angle`, `angle-egl`, `egl` or `vulkan` (Remotion 4.0.484's GPU renderers, checked in the installed package); with it empty, a Cinematic job fails at once. Cinematic runs use `YT_CINEMATIC_TIMEOUT_SECONDS` (default 7200) instead of the Studio limit. Price: the same as Standard and Studio for now.

**Alternatives:** OpenMontage's own `cinematic` pipeline with its 3D-world skill (three.js or Blender): built for supplied footage, its 3D assets can come from paid services (fal, Meshy), Blender is not installed, and it is untested here. Rendering on the CPU (`--gl=swangle`): measured at 417.7 s for one 1080p frame of the Moon video, so about 100 hours for 30 seconds. Waiting for the GPU before building anything (nothing to show the client meanwhile).

**Why:** Owner request (2026-12-22): add the third option now. The Moon video is the look the owner wants, it was made at $0 outside cost, and it reuses the Studio run, so improvements to one help the other. The GPU is a business decision for the client; the switch lets the option be tested on a machine with a GPU and turned on later without a code change.

**Trade-off:** Slow even on a GPU: one 1080p frame of the Moon video took about 5.2 s on the laptop's Intel Iris Xe (`--gl=angle`), so a 30-second video's frames alone take about 78 minutes there; a server GPU's speed is not measured. More Claude usage than Studio (longer run). GPU access inside the worker's Docker container (device passthrough, the `agent` user's access to it) is not set up or verified.

**Validation:** `backend/tests/test_youtube_queue_and_worker.py` (off by default with "Coming soon" and refused; on: offered and queued as cinematic; never offered by the in-process worker; a Cinematic job on a worker without `YT_RENDER_GL` fails at once) and `backend/tests/test_youtube_agent_mode.py` (only GPU renderers accepted; the Cinematic prompt asks for the GLSL 3D scene, `--gl=angle`, never the CPU renderers, within the time limit, while Studio's sets no style; end to end, a Cinematic job runs the agent with `--gl=angle` and the Cinematic time limit) — `MOCK-VERIFIED`. Not verified: a real Cinematic video from the worker, on the laptop GPU or a server GPU.

## D-100 — Cinematic: the shader draws the world, a three.js camera films it

**Status:** Confirmed (owner, 2026-12-23: chosen over the shader-only camera of D-107 after comparing sample videos) · 2026-12-22 · Area: YouTube, worker

**Choice:** Cinematic (D-099) keeps the GLSL distance-field world and characters, and moves the camera with three.js. The agent draws the shader scene on one full-screen quad (a `ShaderMaterial` with `toneMapped={false}`, inside `@remotion/three`'s `ThreeCanvas` with `flat` and `linear`, so colours are not corrected twice) and moves a three.js `PerspectiveCamera` like a film camera: eased paths (`CatmullRomCurve3`), `lookAt` targets that follow the characters, dolly-ins, orbits, tracking and crane moves across several shots. Every frame the camera's position, `matrixWorld` and `projectionMatrixInverse` go to the shader as uniforms and each ray is built from them. All motion is driven from the frame number. three.js is installed in the worker image next to OpenMontage's own packages (`three@0.180.0`, `@react-three/fiber@8.18.0`, `@remotion/three@4.0.484`, all MIT, `npm install --no-save`), and the worker checks they are present before a Cinematic run. The GPU rule of D-099 stays: without `YT_RENDER_GL` a Cinematic job fails at once.

**Alternatives:** D-099 as is (camera written in GLSL by hand). Pure three.js with six free CC0 models by Quaternius (tried: job `a2bfc295…`, 18 min 22 s on the laptop, Claude estimate $5.82, runs on the CPU too); kept in `git stash` as "pure three.js Cinematic with CC0 library (D-100 v1)". The owner's review (2026-12-22): the camera movement and motion of the three.js video were better; everything else (the characters, the light, the look) was better in the shader video (job `bb9ec0d6…`, 36 min after a restart, Claude estimate $7.35).

**Why:** Owner request (2026-12-22): combine the two, taking only the camera from three.js. A local test scene (a shader panda and trees, a three.js camera on an eased path around it) rendered 5 s at 1080p in 17 s on the laptop GPU (`--gl=angle`), so the camera layer adds little cost.

**Trade-off:** Still needs a GPU, like D-099. Adds three packages to the image. The agent has not yet made a hybrid video, so whether it writes better camera work this way is not shown.

**Validation:** `backend/tests/test_youtube_agent_mode.py` (the brief asks for the GLSL world on a full-screen quad, a three.js `PerspectiveCamera` with eased paths, its matrices passed to the shader each frame, frame-driven motion, no downloads, `--gl=angle` and the time limit, while Studio's sets no style; a clear failure when three.js is missing; end to end, a Cinematic job runs the agent with this brief and the Cinematic time limit) and `backend/tests/test_youtube_queue_and_worker.py` (a Cinematic job without a GPU setting fails at once) — `MOCK-VERIFIED`. Not verified: a hybrid video made by the agent, the image build with three.js.

## D-101 — The customer sees what the YouTube worker is doing, in short fixed messages

**Status:** Accepted · 2026-12-22 · Area: YouTube, worker, frontend

**Choice:** The worker saves short step messages on the job row, in a new nullable JSON column `youtube_jobs.progress` (migration 0024): the newest 40, each `{at, text}`. The texts come from a fixed list ("Getting started", "Writing the story", "Recording the voice", "Animating the scenes", "Rendering a preview frame", "Reviewing the frames", "Rendering the video", "Adding the voice to the video", "Saving the video", "Restarted after an interruption", and a few more). For Studio and Cinematic each agent tool call is mapped to one of them in `openmontage_worker/progress.py`; the tool's input (command, file name) is read only to choose the message and is never stored. Repeats are dropped; the row is written at most every 3 s by a background thread, only by the worker that holds the job, and a database error never fails the video. `GET /youtube/jobs` returns the newest step and the start time for each job; `GET /youtube/jobs/{id}` also returns every step. The job card shows the newest step and how long the work has taken while the video is being made, and a Details button that opens the full list (fetched only while open, refreshed every 3 s while the job is active). One feature serves Standard, Studio and Cinematic.

**Alternatives:** Showing the worker's log (refused: it holds prompts, scripts, paths and provider errors, against the customer-protection rules). A live stream over WebSocket or server-sent events (needs a channel from the separate worker process to the backend, such as Redis; the page already refreshes jobs every 3 s, so it would gain about 3 s). A separate events table (useful for history and analysis later; not needed now).

**Why:** Owner request (2026-12-22): the customer should see what is happening during a video that takes 20 to 60 minutes. No extra Claude call: the agent's own event stream, which the worker already reads, is the source.

**Trade-off:** Agent runs have no percentage, because the number of steps is not known ahead; the messages are a best guess from tool names. Since 2026-12-23 each step is listed once, at the time it first started (the agent goes back and forth between a few steps, which filled the list with repeats and pushed out the first step, so the card's elapsed time came out too short); the first step is always kept, and the API applies the same rule to jobs saved earlier. The newest line is therefore the furthest step reached, not always what the agent is doing at that second. The backend's in-process worker (development, `YT_IN_PROCESS_WORKER=true`) does not report progress; the customer sees the status only, as before.

**Validation:** `backend/tests/test_youtube_progress.py` (fixed messages without the tool input, the agent stream driving them, dedupe, the 40 cap, throttled saving and the final flush, only the holding worker writing, the worker saving steps end to end and marking a restart, the list and detail answers, dropping malformed items, migration 0024 up and down) and `frontend/src/features/youtube/JobProgress.test.tsx` (newest step while active, all steps on Details, Details only for a finished job, nothing without progress, a plain message when the steps cannot be loaded, elapsed-time format) — `MOCK-VERIFIED`. Not verified: a real Studio or Cinematic run showing its steps in the browser.

## D-102 — The YouTube worker's voice no longer depends on AVATAR_PROVIDER

**Status:** Accepted · 2026-12-22 · Area: YouTube, worker

**Choice:** The OpenMontage worker no longer reads `AVATAR_PROVIDER`. The YouTube voiceover depends only on `YT_VOICE_ENGINE`: `mithi` (the default) speaks with Mithi on the worker's CPU, free, with no fal.ai call; `fal` uses the fal.ai voices, paid, and only when `FAL_KEY` is set. A test video without a voice comes only from `YT_WORKER_MODE=mock`, which never reaches the voice step. On the server: `AVATAR_PROVIDER=mock` and `YT_VOICE_ENGINE=mithi`.

**Alternatives:** Setting `AVATAR_PROVIDER=fal` (or any value other than `mock`) for the worker only, in `docker-compose.server.yml`: works without a code change, but keeps a talking-head setting deciding the YouTube voice, the cause of the bug below.

**Why:** On the server, YouTube videos were made with a silent voiceover (owner report, 2026-12-22). The worker treated `AVATAR_PROVIDER` as unset, which defaults to `mock`, and in mock it wrote a silent WAV before Mithi was ever tried; rebuilding the image could not change that. The owner wants `AVATAR_PROVIDER` kept at `mock` on the server so no talking-head call is paid by mistake, and the YouTube voice must not depend on it.

**Trade-off:** A worker started with `YT_WORKER_MODE=openmontage` always makes a real voice now, even if the shell still says `AVATAR_PROVIDER=mock`; Mithi is free, so this costs nothing. `YT_VOICE_ENGINE=fal` with a key set is still a paid choice, made on purpose.

**Validation:** `backend/tests/test_youtube_mithi_voice.py` (with `AVATAR_PROVIDER` set to mock, fal or nothing, the worker does not read it, speaks with Mithi and makes no network call even with a key present; Mithi without a fal key; the fal engine without a key) and `backend/tests/test_claude_cli_and_scheduler.py` (Claude on or off without the provider) — `MOCK-VERIFIED`. Not verified: a video made on the server after deploying this.


## D-103 — Every Claude call uses Claude Fable 5.2 only (replaces Opus 5.5)

**Status:** Accepted (owner, 2026-12-23) · 2026-12-23 · Area: backend, worker

**Choice:** `CLAUDE_MODEL` in `backend/app/core/config.py` and `openmontage_worker/config.py` is now `claude-fable-5-2`. Everything else from D-090 stays: one fixed model for script draft, final and repair, the YouTube planner and the Atelier page; other values are refused; an answer from another model is rejected.

**Alternatives:** Fable 5.2 for the OpenMontage worker only, Opus 5.5 for the backend script calls (breaks D-090's one-model rule and the "keep equal" constants).

**Why:** Owner instruction: "Use Fable 5.2".

**Trade-off:** Fable 5.2 has not yet been called through `claude -p` with the server's credential, so whether that login can use it is not verified; if it cannot, calls fail (script: 502; YouTube: offline plan and animated template) rather than falling back. D-095's 40-minute Atelier limit was measured on Opus 5.5.

**Validation:** `backend/tests/test_claude_cli_and_scheduler.py` (`test_every_claude_call_is_pinned_to_one_model`, `test_answer_from_another_model_is_rejected`) and `test_us049_idea_to_script.py` — `MOCK-VERIFIED`. Not verified: a live call answered by `claude-fable-5-2`.

## D-104 — YouTube's Claude uses the subscription only, never an API account

**Status:** Confirmed (owner) · 2026-12-23 · Area: YouTube, worker, cost

**Choice:** Every Claude call the YouTube worker makes (the Standard page, the Studio and Cinematic narration, the Studio and Cinematic agent) gets an environment without `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX` or `CLAUDE_CODE_USE_FOUNDRY` (`openmontage_worker/claude_auth.py`). Claude can then use only `CLAUDE_CODE_OAUTH_TOKEN` (`claude setup-token`) or a `claude login` on the machine. Without either the call fails ("Not logged in"), the job fails and its credits are returned; nothing falls back to an API account. The worker logs at start which credential it uses and names any paid variable it ignores, never a value. `run_claude_print` gains `drop_env` in both copies; talking-head scripts (`backend/app/scripts`) still use `ANTHROPIC_API_KEY` when it is set.

**Alternatives:** Rely on leaving `ANTHROPIC_API_KEY` empty in the server's `.env` (one forgotten line bills the API for every video, and nothing shows it). Remove the variables from the worker process at start (would also strip them from code run in-process by the backend).

**Why:** Owner (2026-12-23): Frameforge uses the Claude subscription; YouTube must never use an API key. Claude Code prefers an API key or a cloud-provider switch over the subscription token when both are set, so the guard has to be in the code, not only in the `.env`.

**Trade-off:** When the subscription's usage limit is reached, YouTube jobs fail (credits returned) instead of continuing on an API account.

**Validation:** `backend/tests/test_claude_cli_and_scheduler.py` (with every paid variable and a token set, the Standard planner and the narration reach a fake `claude` with the token and none of the paid variables; the worker's own environment is unchanged) and `backend/tests/test_youtube_agent_mode.py` (the agent's environment holds the token and no paid variable, for both users; the start-up line names the credential and ignored keys without values) — `MOCK-VERIFIED`. Not verified: a real worker run with a subscription token on the server.

## D-105 — YouTube videos are archived or cancelled, never deleted

**Status:** Confirmed (owner) · 2026-12-23 · Area: YouTube, backend, frontend

**Choice:** The customer can no longer delete a YouTube video. `DELETE /youtube/jobs/{id}` and the code behind it are removed; the store has no delete. A finished video (completed, failed or cancelled) gets **Archive**: `POST /youtube/jobs/{id}/archive` sets the new `youtube_jobs.archived_at` (migration 0025); `POST …/restore` clears it. Both are idempotent and keep the row, the stored video and its play link. A queued video gets **Cancel video** with a confirm step: `POST …/cancel` changes `queued` to the new status `cancelled` (compare-and-set, row locked) and returns the held credits through `ledger.youtube_release` in the same transaction; a second cancel returns the cancelled job and moves nothing; a job the worker already claimed answers 409 `job_not_queued`. Archive of an unfinished job answers 409 `job_not_finished`. The job list leaves archived jobs out; `GET /youtube/jobs?archived=true` returns them (newest 50 each), so an archived video never pushes others out of reach or is pushed out itself. Above the list, two boxed tabs switch between "Videos (N)" and "Archived (N)" (owner, 2026-12-23; shared `Tabs` component); archived cards have Restore.

**Alternatives:** A soft delete that hides the video for good (the owner wants it recoverable). A separate archived list endpoint (one list is enough at today's sizes). Keeping Delete for failed videos only (the owner: no delete at all).

**Why:** Owner (2026-12-23): sir asked for archive instead of delete; a customer must not lose a paid video by one click, and support may need the video later. Delete also served as "cancel a queued video and get the credits back", which stays as its own action.

**Trade-off:** Nothing is removed any more, so the S3 bucket and the database only grow; a retention rule (for example moving old archived videos to a cheaper S3 storage class) is the owner's later decision. Each list shows the newest 50; a customer with more needs paging later.

**Validation:** `backend/tests/test_youtube_archive.py` (migration 0025 up and down, cancelled becomes failed on downgrade; archive and restore idempotent and keeping everything; archive refused for unfinished statuses; cancel twice releases once; cancel after the worker's claim refused with no credit movement; the store has no delete; the service answers with `archived_at`, keeps the file and link, returns credits on cancel, and gives 404 for another user's job), `backend/tests/test_access_matrix.py` (archive, restore and cancel per actor; the API has no DELETE for a job) and `frontend/src/features/youtube/YouTubePage.test.tsx` (Archive instead of Delete, the Videos and Archived tabs and Restore, Cancel with confirm and Keep it, no action while rendering, a plain error banner) — `MOCK-VERIFIED`. Seen in a browser on the mock e2e backend at 320, 768 and 1440 px (2026-12-23): Archive, Show archived, Restore, Cancel video with Keep it, and later the two tabs at 320 and 1440 px; no sideways scroll, every button 44 px.

## D-106 — A finished YouTube video can be edited scene by scene; the edit is a new, free video

**Status:** Proposed — owner to see the demo · 2026-12-23 · Area: YouTube, worker, frontend

**Choice:** A completed, not archived video whose sources are still kept shows **Edit**. `GET /youtube/jobs/{id}/scenes` lists its scenes (number, start and end, a one-line description, the words spoken); `POST /youtube/jobs/{id}/edit` takes the scenes in their new order, each with new narration and/or an animation instruction, a scene left out being removed. The edit is a new `youtube_jobs` row (`edited_from_id`, `edit_request`; migration 0026) that copies how the original was made, holds 0 credits and never touches the wallet: no hold, capture or release, also on cancel, failure and lease recovery (the table's credits rule now allows 0 only for an edit). One edit of a video may be queued or running at a time (409 `edit_in_progress`). The original video is never changed. Edits run only on the standalone worker (409 `edit_unavailable` when the backend renders itself). A finished video keeps a **recipe** in `<data>/youtube/<id>/recipe/` (Standard: the HyperFrames page and voice; Studio and Cinematic: the agent's project without renders, the voice, and the agent's checked scene list) for `YT_RECIPE_DAYS` (15) days and within `YT_RECIPE_MAX_GB` (20 GB) in all, the one that expires first removed first, never one that a queued or running edit needs; `recipe_expires_at` says when. This supersedes D-096 in part: a completed video now keeps its recipe as well as `final.mp4`. When narration changes, or scenes are removed or moved, the whole narration is voiced again with Mithi (at most 800 characters in all, as for a new video; a longer edit is refused with 422). A scene whose words did not change keeps its own length and only moves; scenes with new words share the rest of the new voice in proportion to their letters, at least 1 s each; the whole scene moves, picture and voice together (user, 2026-12-23). An animation-only edit keeps every time. An edit is never treated as paid, even of a premium video: a worker crash requeues it, and its failure messages say nothing about credits. Standard: one Claude call rewrites the page, changing only the marked scenes. Studio and Cinematic: the agent starts from its previous project and changes only the marked scenes (in Cinematic a scene is a shot). Edit opens its own page, `/youtube/<id>/edit` (owner, 2026-12-24): the video's player on top and, for every scene, a still picture, a "Play this scene" button (plays that scene's part of the video, then pauses), the words and an animation change. `GET /youtube/jobs/{id}/scenes/{n}/picture` returns the picture: a JPEG frame from the middle of the scene, 480 px wide, made by ffmpeg on first request and saved in the video's folder (`scene-pictures/`); with S3 on, ffmpeg reads the signed link, since the local video is deleted (D-075). Only the owner of an editable video gets it. Scenes keep their order (owner, 2026-12-24): an edit can change or remove scenes but not move them, because a story's words follow each other; the server refuses a new order (422) and the page has no move buttons. A removed scene shows "Check that the next scene's words still make sense." The page also takes one "Change for the whole video" (`video_instruction`, up to 500 characters, e.g. a character's colour or the camera everywhere): it marks every scene changed and goes to Claude or the agent with each scene's own change, which is labelled "Animation or camera change". It remakes every scene, so it takes about as long as a new video. `edit_request` is now stored as `{"scenes": [...], "video_instruction": ...}`; the worker still reads edits queued earlier as a plain scene list.

**Alternatives:** Standard only first (sir was promised one feature for all three modes); remaking the whole video from an edited prompt (not an edit: every scene changes); a voice clip per scene so untouched scenes keep their exact timing (changes how every new video is voiced; the user chose to accept the small shift).

**Why:** Sir (2026-12-23): build it and show it running, then he asks for changes. The user chose approach B (all three modes, one flow) and the timing rule (the whole scene moves).

**Trade-off:** Edits are free for now (**Assumed**, owner to confirm credits for edits). In Studio and Cinematic "only that scene changes" rests on the agent following its brief; the code cannot enforce it. The length of a scene with new words is estimated from its letters, since the voice engine gives no word times. Videos made before this feature cannot be edited. Recipes use disk on the worker's data volume, also when S3 is on.

**Validation:** `backend/tests/test_youtube_edit.py` (scenes and edit routes, validation, free and one-at-a-time edits, no ledger on complete, fail, cancel or lease recovery, recipe keep and sweep, Standard and Studio edit runs with fake Claude and agent, Mithi-only voice), `test_access_matrix.py`, `test_youtube_agent_mode.py`, frontend `YouTubeEditPanel.test.tsx` and `YouTubePage.test.tsx`; browser check 2026-12-23 on the mock e2e backend at 320, 768 and 1440 px (Edit opens, an edit queues with Edited and Edit of, a second edit is refused, no sideways scroll, controls ≥ 44 px) — `MOCK-VERIFIED`. Not verified: a real edit run with Claude, Mithi and Remotion, or whether a real agent changes only the marked scenes.

## D-107 — Shader Cinematic moves its camera with Remotion's own tools, for a fair test against three.js

**Status:** Superseded by D-100 (owner, 2026-12-23: the three.js camera was kept after comparing samples; this brief was removed) · 2026-12-22 · Area: YouTube, worker

**Choice:** The shader Cinematic brief (D-099) gets a camera section. Every frame the agent works out the camera's position and look-at point in TypeScript from `useCurrentFrame()` with Remotion's `interpolate` and `Easing`, and passes them to the GLSL scene as uniforms; the look-at point follows the character of the shot. Each shot uses one of five named moves (dolly-in, orbit, tracking, crane-up, slow push), at least three different ones per video, slow, never through the ground or an object, with the main character in frame, checked in preview stills. No 3D library is added.

**Alternatives:** D-099 as it was (one line: "several camera setups rather than one locked view"; the camera mostly stood still between cuts). The three.js hybrid (a three.js camera for the same shader scene, proposed on branch `feat/cinematic-threejs`).

**Why:** Owner (2026-12-22): if the camera movement of the three.js video can be had from the prompt alone, three.js is over-engineering. The D-099 brief said almost nothing about the camera while the hybrid's brief described it in detail, so a comparison of the two measured the instructions, not three.js. With this change both briefs ask for the same camera; only the tool differs.

**Trade-off:** The agent writes and checks camera paths, which may add steps, minutes and Claude usage; a camera can clip into objects or lose the character, which the agent must catch in its stills. Not measured yet.

**Validation:** `backend/tests/test_youtube_agent_mode.py` (the brief names the five moves, asks for the camera from `useCurrentFrame()` as uniforms with `interpolate` and `Easing`, at least three moves, safe framing in stills, frame-driven motion, no 3D library, no three.js; Studio has none of it) — `MOCK-VERIFIED`. Not verified: videos made with it; the owner compares 5 prompts on this branch and on `feat/cinematic-threejs`.

## D-108 — A YouTube claim is the worker id and the attempt number, and only the claim that holds a job may change it

**Status:** Proposed (Step 0 of long-video work) · 2026-12-24 · Area: YouTube, worker, wallet

**Choice:** (1) Every write a worker makes to its job (lease, progress, completed, failed) needs the same `worker_id`, the same `attempts` number and an active status; a worker whose lease was taken over changes nothing. (2) The standalone worker settles a hold like `app/wallet/ledger.py`: wallet row locked, a repeat changes nothing, the amount is the one on the hold, and a hold already settled the other way moves nothing. (3) Each attempt renders in `data/youtube/<job>/attempt-<n>/`, uploads to `youtube/<job>/attempt-<n>/final.mp4` and, from the second attempt, uses the OpenMontage project `ff-<job>-a<n>`. The winning attempt moves its video and recipe to `data/youtube/<job>/` in the transaction that completes the job. (4) Lease recovery flags a job whose ledger contradicts it for review and goes on with the others.

**Alternatives:** Check the worker id only (the same worker can claim a job twice). A new fencing column (`attempts` already goes up with every claim, so no migration is needed). Keep the shared folder and key and only check before writing (a late upload can still replace the winner's video).

**Why:** A worker that lost its lease could mark a completed video failed and take or return its credits a second time, which used up another video's hold; two attempts also wrote the same files and the same S3 object.

**Trade-off:** A worker that lost its job still finishes its render before the result is dropped. The paid work of that render is not stopped. S3 keys of new videos have one more level; stored keys of old videos still work.

**Validation:** `backend/tests/test_youtube_worker_ownership.py` (stale failure and success, same worker claiming twice, repeated and contradicting settlement, a race with lease recovery, own folder and key per attempt, the retry limit, premium never retried) — `MOCK-VERIFIED`. Not verified: a real render, real S3, or several worker containers.

## D-109 — Deploys replace the video workers one at a time, each after its video

**Status:** Proposed (before long-video work) · 2026-12-24 · Area: YouTube, worker, deploy

**Choice:** (1) `openmontage-worker` has a stop time of 14400 s (4 hours); a stopped worker claims no more jobs and finishes the one it has. Docker's init is process 1, so a stop signal during startup is not lost. (2) `server.sh` updates the database, API and Caddy first, builds the worker image, records the deploy in `/var/lib/frameforge/workers-deployed`, and starts the systemd service `frameforge-workers`. It takes a lock (one deploy at a time) and goes on with the version of itself that it just downloaded. The workers are in the compose profile `workers`, so an `up` that does not name them, such as the one in the older `server.sh`, never touches them. (3) The service runs `update-workers.sh`: it makes the replacement of the oldest worker created before the deploy, stops that worker and waits for it, starts the replacement, and removes the old one only when the replacement is healthy (it has read the queue; compose health check on `YT_WORKER_READY_FILE`). Not healthy in 5 minutes: the replacement is removed, the old worker is started again, no other worker is touched and the script ends with exit code 3, which the service does not try again. It runs at every start of the server and 30 seconds after any other failure, and finishes what an earlier run left, also a build that was cut off. (4) The worker scaler is not supported on a server yet. Its code now stops only idle containers, by container id, and has its own image with the Docker CLI, but it stays off behind the `youtube` compose profile.

**Alternatives:** One `docker compose up` for all workers (Compose stops them together and starts no replacement until the last one has finished; a reboot in between leaves no workers). A background process instead of a service (it dies with the server). Start the replacement before the old worker finishes (no wait for new videos, but two renders at once on a small server). Find old workers by Compose's config hash (it would skip unchanged workers, but depends on Compose internals).

**Why:** Docker killed a stopped worker after 10 seconds: a killed Standard job starts again from the beginning, a killed Premium job is charged and flagged. Docker does not start a stopped container again after a reboot, so a replacement that takes hours has to be finished by something that survives one.

**Trade-off:** With one worker, new videos wait after a deploy until its video is done, up to 4 hours in the worst case; with several workers a full replacement can take that long for each. Every deploy replaces every worker, also when nothing in the worker changed. A worker that hangs is killed only after 4 hours. The service starts at least one worker at every start of the server. A server restart still ends a running job (lease recovery then handles it). That limit does not hold when the server or Docker itself shuts down: they end a busy worker after a much shorter time. The health check proves that a worker starts and reads the queue, not that it can make a video. After a rollback the API has the new version and the workers the old one, until the next deploy.

**Open before the scaler can be supported:** it does not take the deploy lock and counts containers differently from Compose; a restart forgets the workers it stopped; `server.sh` does not build or update it; its Docker socket is root access to the server.

**Validation:** `backend/tests/test_update_workers_script.py` (the real script on Linux with a fake Docker: one at a time, cut off after every step, a newer deploy after every step, three kinds of broken new version, Docker commands that fail), `backend/tests/test_server_script.py` (the real `server.sh` with every system command replaced) and `backend/tests/test_youtube_worker_scaling.py` — `MOCK-VERIFIED`. Stop and recreate behaviour read in the Compose 2.29.7 and Docker 27.3.1 sources (2026-12-24). Not verified: a real deploy or reboot with Docker, and the scaler image build.

## D-110 — The worker image has one HyperFrames version, installed globally

**Status:** Proposed (before long-video work) · 2026-12-29 · Area: YouTube, worker

**Choice:** The worker image installs `hyperframes@0.10.46` globally as root (`HYPERFRAMES_VERSION` in `openmontage_worker/Dockerfile`), and the build fails unless plain `npx --offline hyperframes --version` gives that version for the `agent` and the `worker` user. The worker logs the version when it starts. To move to another version, change `HYPERFRAMES_VERSION`, render test videos and deploy.

**Alternatives:** Keep `npx --yes hyperframes@0.10.46` in the build (it fills a cache that plain `npx hyperframes` never reads). Change the command in OpenMontage (a patch to keep up to date, and the agent types the command itself from OpenMontage's skill files). Make npm offline at run time (plain `npx` then fails, because the cached copy has another name).

**Why:** OpenMontage and the agent run plain `npx hyperframes`. Without a global copy, npx asks npm for the newest release on every command and installs it: 32 releases from 2026-12-18 to 2026-12-29. The prepared version was never used, one video could be checked and rendered by different versions, and an npm outage could stop renders. With a global copy, npx runs it and does not ask npm.

**Trade-off:** This can be a step back from the version production used until now, so render test videos on the server image before the deploy. Fixes in newer versions arrive only when the number is changed. HyperFrames' own dependencies are not locked and can change between image builds. A render still needs the internet: Standard pages load GSAP from a CDN, and HyperFrames may download its own Chrome at the first render (read in its source, not tested).

**Validation:** `backend/tests/test_youtube_hyperframes_version.py` (the Dockerfile's text and the log) and npx runs with a stub package on a local registry (npm 9.2 and 11.9: a global copy runs with 0 registry requests, also with the registry down) — `MOCK-VERIFIED`. Self-update is off without a terminal (read in the 0.10.46 source). Rendered with 0.10.46 on a Windows PC on 2026-12-29: the free test pages, by hand and through the long-video workers (D-111). Not verified: the image build, npm in the image, and a render on Linux or of a page written by Claude.

## D-111 — A long video is one parent job and its tasks: plan, segments, merge

**Status:** Proposed, off by default (`YT_LONG_VIDEO_ENABLED`) · 2026-12-29 · Area: YouTube, worker, credits

**Choice:** (1) The customer gives a finished script. It becomes one `youtube_jobs` row with `kind = 'long'` and one hold; the work is in `youtube_tasks` (migration 0027). Workers claim tasks with `FOR UPDATE SKIP LOCKED`; worker id and attempt number are the claim, as in D-108, and every attempt has its own folder. (2) The plan task lets Claude group the numbered sentences into segments (up to 800 characters each) and write down characters, backgrounds and art direction once; code checks that every sentence is there, in order. It also makes all voices first, so the manifest fixes each segment's exact first frame and frame count and has a checksum. (3) A segment task is Standard's existing page-and-render step with the shared description of the whole story, and gives a silent file. (4) The last finished segment adds the merge task: join without encoding again, add one sound track, then check frame count, times, every picture's checksum, the sound at every boundary, and the length. (5) A task never touches credits. The parent's hold is captured once, together with the finished merge, or released once. (6) A segment gets 2 tries. After that the others go on, the hold stays, and the customer regenerates that segment (up to 6 tries in all, no extra credits) or cancels for a full refund; after 24 hours without an answer the video fails and the credits go back. (7) HyperFrames' own limits are set for each segment render: its one-render-at-a-time lock is off, and `YT_SEGMENT_CHROME_WORKERS` (default 1) is its maximum.

**Alternatives:** One job per segment (credits, list and quotas would count each of them). Cut one long page by frame ranges (every worker loads the whole page, and a page of 10 minutes is too long for one Claude answer). Sound inside every segment (AAC padding is heard at the joints). Fail the whole video when one segment fails (all other renders are lost). Only `PRODUCER_MAX_WORKERS` as the limit (HyperFrames 0.10.46 still starts 2 workers from 120 frames on).

**Why:** Segments can be made at the same time by all workers, a failure costs one segment, and the credits stay as simple as for a short video.

**Trade-off:** The price is the normal one, for the length estimated from the script (14 characters a second, rounded up to 30 seconds), and is not corrected when the voice is faster or slower. Different Claude answers draw the segments, so a character can still look slightly different; nothing checks that. Segments join with a cut. All workers need the same `/data` folder. A worker of an older version would take a long video as a short one, so workers are updated before the setting is turned on. A finished long video cannot be edited (D-106). While a segment has failed and others are still being made, the customer can already cancel.

**Validation:** `backend/tests/test_youtube_long_video.py` (real PostgreSQL and FFmpeg: migration, claims by 6 workers, lost leases, one capture or release, selective retry, wrong merges), `test_youtube_long_story.py`, `frontend/src/features/youtube/LongVideo.test.tsx` — `MOCK-VERIFIED`. On 2026-12-29 a 12-second video was made on a Windows PC over the real API by two worker processes with HyperFrames 0.10.46 and free test pages and tones: segments 1 and 3 at the same time, segment 2 failed twice, was regenerated through the API and rendered alone; all 360 frames in order, one hold and one capture — `VERIFIED` for that setup only. Not verified: Claude's story plan and pages, the Mithi voice, Docker and Linux, S3, a video of several minutes, memory with several renders on the server.

## D-112 — YouTube videos are full 2D cartoons, not stick figures

**Status:** Accepted (owner, 2026-12-29) · 2026-12-29 · Area: YouTube, worker

**Choice:** Standard and long YouTube videos are drawn as full-colour 2D cartoons: solid outlined bodies, clothes, hair, hands, three tones, expressive faces and full settings. `style_guide.py` (both copies) has a new Pip rig as the example of finish and forbids stick figures. The long-video worker takes `--parallel`: it writes several parts at once and renders one at a time. When HyperFrames is not ready, only the render is tried again (4 tries, 20 seconds apart) and Claude's page is kept.

**Alternatives:** Keep the line-drawn house cast of D-091 (the owner said the videos look like skeletons). The 3D work kept in `git stash` (another branch, and long videos do not support it). OpenMontage's full agent process (Studio; not available for long videos).

**Why:** The owner wants real cartoon videos, like the 2D one made with OpenMontage on 2026-12-15, and the first real long video took 87 minutes, of which about 19 went to parts made twice.

**Trade-off:** More to draw: a 12.5-second part took 576 s to write and 137 s to render on the owner's PC, for $2.46 of Claude usage. Studio and Cinematic are unchanged. The look depends on Claude following the guide; the page check does not measure it.

**Validation:** `test_claude_cli_and_scheduler.py` (guide text, identical copies), `test_youtube_long_video.py` (render tries, one render at a time, parallel workers) — `MOCK-VERIFIED`. One real part made with Claude and HyperFrames on 2026-12-29 and approved by the owner — `VERIFIED` for that part only. Not verified: a full long video in this style, two parts at once with real renders, and the framing rule added after that part.

## D-113 — A cartoon kit moves the characters; Claude directs them

**Status:** Accepted (owner request, 2026-12-30) · 2026-12-30 · Area: YouTube, worker

**Choice:** `cartoon_kit.js` (identical copies in `openmontage_worker/` and `backend/app/youtube/`) gives every generated page `window.FF`: limbs with elbows and knees, walk, run and sneak cycles whose planted feet do not slide, jumps, 21 poses, 12 feelings that change smoothly, talking, hair and clothes that trail behind, animals and birds, a camera that never shows an empty edge, and effects. Every pose is computed from the time, so any frame can be rendered in any order. The prompt describes the calls, not the code; Frameforge puts the kit into the page when it is written and takes it out before an edit goes to Claude. The page check asks for `FF.actor`, `FF.camera`, at least 4 acting calls for each scene, and only names the kit knows.

**Alternatives:** Only a longer prompt (tried in D-112: Claude still wrote stiff one-piece limbs and held one pose for over 2 seconds). The motion kit in `git stash` (flying and transitions only; no joints, walking or faces). AI video models (paid for every second, and characters change between shots). The 3D work in `git stash`.

**Why:** The owner said the D-112 videos move like robots. In the last one a character kept one pose for more than 2 seconds while only the camera moved.

**Trade-off:** Characters must follow the rig contract, so very unusual bodies need care. The acting check counts calls; it does not judge the acting. Studio and Cinematic do not use the kit. A page made before the kit can still be edited, but keeps its old movement.

**Validation:** `test_claude_cli_and_scheduler.py` (kit inserted once, never sent to Claude, still pages and unknown names rejected, identical copies), `test_youtube_edit.py`, `test_youtube_queue_and_worker.py`, `test_youtube_long_video.py` — `MOCK-VERIFIED`. On 2026-12-30 one 12-second demo written by hand and one 8.5-second part directed by Claude (50 acting calls, 445 s, $2.18 of Claude usage, 91 s to render) were rendered with HyperFrames on the owner's PC and looked at frame by frame — `VERIFIED` for those two. Not verified: a full long video, the kit with a fal voice, a render on Linux.

## D-114 — A Claude usage limit pauses a long video instead of failing it

**Status:** Accepted (owner asked for the fix, 2026-12-30) · 2026-12-30 · Area: YouTube, worker

**Choice:** When Claude's CLI refuses a call because the login's usage limit is reached, it prints a `rate_limit_event` with status `rejected` and the reset time. `claude_cli.py` (both copies) then raises `ClaudeLimitError`. The long-video worker puts the task back in the queue without using a try, keeps the finished parts and the hold, and claims no task that needs Claude until one minute after the reset, or for one hour if that is sooner. Merges go on. A video that has no plan yet is `queued` again, so the customer can cancel it. Without a reset time the call is an ordinary failure, as before.

**Alternatives:** More tries (each is refused within seconds). Fail at once with a clearer message (a video of 8 minutes needs more usage than two short ones and would lose its finished parts). Another model at the limit (contradicts D-103; the owner decides).

**Why:** On 2026-12-30 two videos of about 7.5 minutes failed within 7 seconds of starting: the weekly limit for Fable was used up by the videos made before them, and both tries were spent at once.

**Trade-off:** A paused video can wait for days until a weekly limit resets, and the page then shows only "Waiting" or "Rendering segments"; the reason and the time are in the worker's log. While segments are paused the customer cannot cancel. Each worker process notices the limit by itself. Short videos and scripts still fail at a limit.

**Validation:** `backend/tests/test_claude_usage_limit.py` (the refusal as printed on 2026-12-30), `backend/tests/test_youtube_long_video.py` (pause in the plan and in a segment, no try used, credits held once, merge goes on) — `MOCK-VERIFIED`. The refusal itself was seen live. Not verified: a real video that continues after a reset.

## D-115 — Opus 5.6 plans the stories; Fable 5.2 does the other Claude work

**Status:** Accepted (owner, 2026-12-30) · 2026-12-30 · Area: backend, worker

**Choice:** Two fixed models instead of one (changes the one-model rule of D-090 and D-103). `CLAUDE_PLANNER_MODEL` (`claude-opus-5-6`) plans a YouTube story and breaks it into scenes: the long-video plan and its one correction (`long_story.plan_story`), and the short-video plan in the worker and in the backend. `CLAUDE_MODEL` (`claude-fable-5-2`) keeps everything else: scripts, the Studio and Cinematic narration, the animation pages and their repairs, edits, and the agent, which reviews its own frames. Both constants are in `backend/app/core/config.py` and `openmontage_worker/config.py`; neither is read from the environment, any other value is refused, and an answer from a model that was not asked for is still rejected. A usage limit (D-114) now pauses plans and segments separately, because each model can have a limit of its own.

**Alternatives:** Opus for the animation pages too (not asked for). Models from environment variables (an old value would silently win, D-090). A new Claude step that reviews continuity (a new paid step in the workflow; not built).

**Why:** Owner instruction.

**Trade-off:** There is no separate review of character and scene continuity between the parts of a long video; continuity comes from the shared descriptions in the plan, which Opus now writes. The pages still need Fable, so a used-up Fable limit still stops videos after the plan, and a long video paused there cannot be cancelled by the customer.

**Validation:** `test_claude_cli_and_scheduler.py` (each model pinned, neither accepted for the other's work), `test_youtube_long_video.py` and `test_youtube_queue_and_worker.py` (which model each call gets; one model's limit does not stop the other) — `MOCK-VERIFIED`. `claude-opus-5-6` answered a one-word call through the CLI on this login on 2026-12-30. Not verified: a real plan written by Opus 5.6.

## D-116 — Opus 5.6 stands in while Fable is at its limit; a long video can be cancelled at any time

**Status:** Accepted (owner, 2026-12-30) · 2026-12-30 · Area: backend, worker, frontend

**Choice:** (1) When `claude-fable-5-2` refuses a call because of its usage limit (D-114), the same call is made once with `claude-opus-5-6` (`LIMIT_FALLBACK` in both `claude_cli.py`). This covers scripts, narration, animation pages, repairs and edits; the agent too, but only when it was refused before its first step. Every call asks Fable first, so Fable is used again by itself after its reset. Opus is never replaced. When both are at their limit, D-114's pause holds until the sooner reset. (2) A long video can be cancelled until it is finished, also while its parts are made or it is paused (changes D-105 and D-111 for long videos). All credits go back. The worker sees the cancel within about 10 seconds and kills the running Claude call; a render that is running ends by itself and is thrown away.

**Alternatives:** Opus for everything until a fixed date (someone must remember to change it back). Remember the refusal and skip Fable until its reset (a refusal takes seconds and is free, and the owner may get more usage earlier). Keep part of the credits of a cancelled video (needs a price per part; the owner has not asked for it).

**Why:** Fable's weekly limit is used up until 2027-01-01 01:30 IST; the owner wants videos before that and a way to stop one.

**Trade-off:** Parts of one video can be drawn by different models when the limit starts or ends in the middle of it, so their look can differ. A cancel returns all credits although Claude usage was spent. Short videos can still be cancelled only while they are queued.

**Validation:** `backend/tests/test_claude_usage_limit.py`, `backend/tests/test_youtube_long_video.py`, `frontend/src/features/youtube/LongVideo.test.tsx` — `MOCK-VERIFIED`.
