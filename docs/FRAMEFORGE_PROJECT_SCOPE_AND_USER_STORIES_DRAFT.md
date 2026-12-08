# Frameforge – POC Assessment, Proposed Product Scope & Development Roadmap

**Status: DRAFT / PROPOSED FOR REVIEW**

| | |
| --- | --- |
| Document | POC assessment, proposed scope, draft backlog and roadmap |
| Version | 0.1 (draft) |
| Date | 4 December 2026 |
| Prepared for | Frameforge development team and management |
| Basis | Repository at branch `development` (commit `07ad216`), documents under `docs/`, and a read of the backend and frontend source |
| Not approved | Nothing in the backlog or roadmap is an approved commitment |

---

## Table of Contents

1. Cover Page
2. [Document Purpose](#2-document-purpose)
3. [Executive Summary](#3-executive-summary)
4. [Product Overview](#4-product-overview)
5. [Current POC Assessment](#5-current-poc-assessment)
6. [Existing Architecture](#6-existing-architecture)
7. [Current User Workflows](#7-current-user-workflows)
8. [Functional Gap Analysis](#8-functional-gap-analysis)
9. [Proposed Product Scope](#9-proposed-product-scope)
10. [Module-wise Epics](#10-module-wise-epics)
11. [Detailed User Story Backlog](#11-detailed-user-story-backlog)
12. [Acceptance Criteria](#12-acceptance-criteria)
13. [Proposed Development Roadmap](#13-proposed-development-roadmap)
14. [Technical Implementation Plan](#14-technical-implementation-plan)
15. [Non-Functional Requirements](#15-non-functional-requirements)
16. [Dependencies and Risks](#16-dependencies-and-risks)
17. [Assumptions and Constraints](#17-assumptions-and-constraints)
18. [Open Questions and Clarifications](#18-open-questions-and-clarifications)
19. [Recommended Next Steps](#19-recommended-next-steps)
- [Appendix A. What was and was not inspected](#appendix-a-what-was-and-was-not-inspected)

---

## 2. Document Purpose

This document gives the team one place to see what the Frameforge proof of concept (POC) does
today, what is missing, and what could be needed to turn it into a complete product. It is a
starting point for discussion. The team is expected to correct it.

How to read the labels used throughout:

| Label | Meaning |
| --- | --- |
| **Code** | Seen in the source code. It means the code exists, not that it was run for this document |
| **Doc** | Stated in a repository document |
| **Tested (mock)** | The project tracker records passing tests against stand-in ("mock") services |
| **Tested (live)** | The tracker records a real run against the real service |
| **Proposed** | A suggestion made by this document. Not a requirement |
| **Open** | Not decided anywhere in the repository |

The project's own rules (`CLAUDE.md`, section 3) forbid turning an assumption into a confirmed
requirement without the owner saying so. This document follows that rule: every proposal is
marked as one.

## 3. Executive Summary

- **What exists.** Frameforge is a web application where a customer buys credits and spends them
  to turn a photo and a script into a short talking video in English, Hindi or Punjabi. Accounts,
  a credit wallet, credit purchase, the create-a-video flow, voice choice, voice cloning, branded
  opening and closing cards, video history and email are all present in the code.
- **How far it is proven.** Almost everything is tested only against mock services. The tracker
  records two small live checks: one real 10-second video and one real email. Razorpay has never
  been called. No customer-facing deployment is recorded as complete.
- **What is missing for a product.** Staff tools (there is no admin function at all), automatic
  deletion of old media, live verification of payments and voices, legal texts, monitoring, and a
  small number of documented features that were never built.
- **What blocks planning.** Four owner questions are open (email service, hosting, wallet
  regulation, video quality bar), and the documents disagree on how banners work.
- **What this document proposes.** 13 epics and 39 draft user stories in five phases (including
  US-037, US-038, and US-039 added for post-merge validation, preset-voice audio generation, and
  TTS-10 vs TTS-30 cost comparison). Most
  stories restate work already listed in `docs/MILESTONES.md`; the few that are new are marked.
- **Not found in the repository.** Subscriptions, projects or folders, teams, and video editing
  do not exist in the code and are either absent from or explicitly deferred in the documents.

## 4. Product Overview

**What it is (Doc: `docs/HLD.md` section 1).** A paid, multi-user web platform. The customer
uploads a photo of a person, supplies a script, and receives a video in which that person appears
to speak the script. Videos are up to 60 seconds and portrait only.

**Problem it appears to solve.** Making a talking-head video normally needs a camera, a recording
and editing. Frameforge needs a photo and some text. `docs/UX.md` (section 2) deliberately rules
out a timeline editor.

**Users identifiable from the repository.**

| Role | Evidence | Exists in code? |
| --- | --- | --- |
| Customer (small business or agency) | `docs/design/BRIEF.md`; decision D-085 ("each agency makes videos for its own clients") | Yes |
| Staff / admin | `docs/MILESTONES.md` M6; `users.role` column | Role column only; no admin function |
| Owner | Approves cost, consent and live runs (`CLAUDE.md`, decisions D-021, D-076) | Not a system role |

**Commercial model (Doc).** Prepaid credits: ₹1 buys 1 credit through Razorpay. A voice costs 10
credits; a video costs 20 credits per second of audio. The company pays fal.ai in US dollars from
its own balance; the difference is the margin. There is no subscription.

**A note on the word "POC".** `CLAUDE.md` calls the project a "Talking Avatar POC". On 2026-11-17
the owner widened it to a paid platform (requirement R-42). This document treats the code as an
advanced POC: feature-rich, but proven almost only on mock services.

## 5. Current POC Assessment

### 5.1 Implemented (Code; Tested (mock) unless stated)

| Capability | Where |
| --- | --- |
| Sign up, log in, email confirmation, password reset and change, log out everywhere | `backend/app/auth/`; `frontend/src/features/auth/`, `account/` |
| Credit wallet as an append-only ledger with holds | `backend/app/wallet/ledger.py` |
| Buy credits: quote, order, verify, webhook, reconciliation | `backend/app/payments/` |
| Create flow: photo, script, consent, voice, review with price, progress, result | `backend/app/jobs/`; `frontend/src/features/create/` |
| Script library | `backend/app/scripts/`; `frontend/src/features/scripts/` |
| Ten preset voices with a sample route; Punjabi "read it myself" recording | `backend/app/voice_presets/`, `backend/app/media/recording.py` |
| Voice cloning ("My voices"), up to 5 per account | `backend/app/my_voices/` |
| Customer banner library; banner required at approval | `backend/app/banners/`; `backend/app/jobs/routes.py` |
| Branded opening and closing cards, speaker name, account credit line | `backend/app/media/branding.py`, `backend/app/account/` |
| Video joining step with retry and fallback | `backend/app/jobs/service.py` (`_assemble`) |
| Home, video history and video detail | `frontend/src/features/home/`, `videos/` |
| "Video ready", confirmation and reset emails over Gmail SMTP | `backend/app/auth/email.py` |
| Layouts for phone, tablet and desktop | `frontend/e2e/` checks; `docs/M3.5-PLAN.md` report |

### 5.2 Partially implemented

| Capability | What is missing | Evidence |
| --- | --- | --- |
| Portrait-only photos | With the real provider a non-portrait photo is refused; only the mock can reframe | `backend/app/providers.py` (`FalProvider.reframe_portrait`) |
| Video storage in S3 | Coded with a stubbed client; never run against a real bucket | Decision D-068 |
| 30-day media retention | Expiry answers exist; nothing deletes local photos, audio or banners | Decision D-054; no cleanup code found |
| Loading, empty and error states | Present on the five list screens; the toast component is never mounted | `frontend/src/components/feedback/Toast.tsx` |
| Voice catalogue of 30 voices | Built on branch `voice-catalogue-30` (commit `b0e64e3`), not merged into `development` | 9 changed files against `development` |

### 5.3 Mock or placeholder functionality

| Item | State | Evidence |
| --- | --- | --- |
| AI provider | Default is `mock`: a tone as the voice and the still photo as the video | `backend/app/providers.py` (`MockProvider`) |
| Payments | Default is `mock`: a development-only route signs a fake payment | `backend/app/payments/`; decision D-042 |
| Voice sample clips | None exist; the mock makes tones. Real clips need an owner-approved paid run | `backend/app/voice_presets/make_samples.py` |
| Emails in development | Written to the server log, not sent | Decision D-037 |
| Routes that answer 501 "not built yet" | `GET /api/v1/voices`; job fields `voice_from_job_id`, `start_template_id`, `end_template_id` | `backend/app/jobs/routes.py` |
| Company banner templates | Table, command and routes exist, but no job and no screen uses them | `backend/app/templates/` |

### 5.4 Documented but not built

| Item | Source | Code check |
| --- | --- | --- |
| Daily limit of 50 videos outside production | Decision D-046, task T-503 | Setting exists; nothing enforces it |
| Reusing the voice of a failed job | Decisions D-043, D-050; tasks T-516, T-517 | 501 |
| Admin: role checks, views, balance adjustment, refunds, reconciliation report | Milestone M6, tasks T-600 to T-611 | No `admin` package |
| Automatic deletion of media after 30 days | Decision D-054, task T-606 | None |
| Security review, alerts, content security policy, CI | Milestone M7 | None; no `.github/` folder |
| Terms, privacy and refund policy | Task T-707 | Sign-up has no terms checkbox (`docs/M2-PLAN.md`) |

### 5.5 External integrations

| Service | Use | Proven? |
| --- | --- | --- |
| fal.ai, `kling-video/ai-avatar/v2/standard` | Video from photo and audio | One live run recorded (task T-556) |
| fal.ai, `minimax/speech-02-hd`, Kokoro, `gemini-3.1-flash-tts` | Voices | MiniMax and Gemini (Punjabi) ran in T-556; preset voices not run live |
| fal.ai, `minimax/voice-clone` | Voice cloning | Not run; how the cloned voice is passed is unverified (requirement R-94) |
| Razorpay Orders and Checkout | Buying credits | Never called (task T-407 open) |
| Gmail SMTP | Emails | One live test mail (task T-557) |
| AWS S3 | Finished videos | Not run against a real bucket |
| Vercel | Frontend hosting | Preview built; page render not checked (task T-597) |

### 5.6 Technical limitations (Doc and Code)

- One backend process does everything: API, polling fal.ai and joining video (decision D-009).
  Two instances must not run.
- Rate limits live in memory and reset on restart (decision D-035).
- Settings come only from environment variables; nothing loads `backend/.env` except the
  launcher. This caused the local set-up failure seen on Windows.
- Tests need a PostgreSQL server; the documents assume Docker with PostgreSQL 17.
- Text on the closing card is limited to English letters (requirement R-101).
- Fal.ai's billing of failed generations, output format and link expiry are unverified
  (`docs/HLD.md` section 10).

### 5.7 Documentation state

The tracker and some documents lag the code. `docs/M3.5-PLAN.md` itself notes "the tracker being
behind the code (T-509, T-514, T-515, T-559)". `docs/HLD.md` section 2 and the root `README.md`
("No login") describe an earlier stage. These are listed again in section 18.

## 6. Existing Architecture

```text
Customer browser (React single-page app)
        |  HTTPS, session cookie            Razorpay Checkout popup
        v                                          |
Backend API (FastAPI, one process)  <--- webhook --- Razorpay
   |          |            |             |
PostgreSQL   Media files   fal.ai        ffmpeg + Pillow
(13 tables)  (disk or S3)  (voice, video) (join video, draw cards)
```

| Layer | Technology | Notes |
| --- | --- | --- |
| Frontend | React 19, Vite, TypeScript, React Router, TanStack Query | Feature folders under `frontend/src/features/`; API types generated from the backend's OpenAPI document |
| Backend | Python 3.13+, FastAPI, SQLAlchemy 2 (synchronous), Alembic | Packages under `backend/app/`; 13 routers registered in `backend/app/main.py` |
| Database | PostgreSQL | 17 migrations; money stored as integers |
| Background work | In-process poller and payment reconciler | No queue or separate worker |
| Media | ffmpeg, ffprobe, Pillow | Joining, recording intake, brand cards |
| Deployment files | Dockerfile, `docker-compose.server.yml`, `Caddyfile`, `server.sh`, `render.yaml`, `frontend/vercel.json` | Described in `docs/DEPLOY.md` |

**Backend modules and responsibilities (Code).**

| Module | Responsibility |
| --- | --- |
| `core` | Settings, database connection, error format, logging, origin check, health |
| `auth` | Accounts, sessions, email links, rate limits |
| `account` | The "Created by" credit line for closing cards |
| `wallet` | The ledger; the only code allowed to change a balance |
| `payments` | Razorpay orders, verification, webhook, reconciliation |
| `jobs` | The video job: status changes and charging |
| `scripts` | Saved scripts |
| `banners` | Customer-uploaded banner images |
| `templates` | Company banner clips (unused by jobs today) |
| `voice_presets`, `my_voices` | Preset voice samples; cloned voices |
| `media` | Video joining, card drawing, recording checks, S3 storage |
| `providers.py` | fal.ai and mock implementations |

**API (Code: `frontend/src/api/openapi.json`).** 40 paths under `/api/v1` plus `/healthz`. Every
error has the shape `{"detail", "code"}` with optional `fields` for input errors.

**Key design rules (Doc: `backend/CLAUDE.md`).** A job's status change and its ledger entry
commit together; a paid call whose outcome is unknown is never retried; another user's resource
answers 404.

## 7. Current User Workflows

### 7.1 Customer: from sign-up to video (Code; Tested (mock))

| Step | Customer action | System behaviour | Credits |
| --- | --- | --- | --- |
| 1 | Sign up, confirm email | Session cookie set; confirmation link emailed (logged in development) | — |
| 2 | Buy credits (1,000 to 10,000) | Server quotes price plus payment fee; credits added only after server-side verification | + credits |
| 3 | Upload photo, write or pick a script, choose language | Photo checked and re-encoded; script saved to the library | — |
| 4 | Choose a voice, tick consent, submit | Job created; voice generated | − 10 |
| 5 | Listen; see the price | Price fixed at 20 credits per second of audio | — |
| 6 | Choose a banner, optionally type the speaker's name, approve | Credits held; video submitted to the provider | hold |
| 7 | Wait (may leave the page) | Poller collects the video; cards are joined on | — |
| 8 | Watch, download; receive email | Job completed | hold captured |

### 7.2 Failure paths (Doc: `docs/HLD.md` section 5.2; Code)

| Situation | Outcome for the customer |
| --- | --- |
| Voice fails, or its outcome is unknown | 10 credits returned |
| Voice longer than the limit | 10 credits kept; job fails |
| Provider clearly refuses the video | Hold released; customer may approve again |
| Video submission outcome unknown | Customer charged; job flagged for staff review |
| Joining fails three times | Video delivered without cards; charged; flagged |

Flagged jobs promise a staff check within two working days (decision D-051). No staff tool exists
to do it.

### 7.3 Other workflows

- **Voice cloning:** record a sample, pay 150 credits, wait, then pick the voice for later videos.
- **Staff:** command-line only, and only for cloned voices (`app.my_voices.staff`), the
  development credit grant (`app.wallet.cli`), templates and payment reconciliation.

## 8. Functional Gap Analysis

Each area the brief asked about, assessed against the repository.

| Area | Today | Gap | Basis |
| --- | --- | --- | --- |
| Onboarding and accounts | Implemented | No terms acceptance; no profile edit or account deletion; no production email service chosen | T-707; Q-04; `docs/M2-PLAN.md` "Deferred" |
| Projects and content organisation | Not present | No project or folder concept exists in code or documents | Proposed only |
| Image upload and assets | Photo per job; banner library | Photos are not reusable across jobs; real portrait reframe missing | R-102 |
| Script creation and editing | Paste, auto-save, pick, delete | Editing or renaming saved scripts is deferred | R-73 |
| Voice selection and management | Presets, recording, cloning | No real sample clips; saved-voice reuse unbuilt; cloning unproven live | D-074; T-516; R-94 |
| Audio generation and preview | Implemented | Live quality of preset voices unverified | `docs/HLD.md` section 10 |
| Avatar and video generation | Implemented | Quality bar undefined; one live run only | Q-18 |
| Video editing | Not present | Ruled out by `docs/UX.md` ("no timeline") | Out of documented scope |
| Rendering and branding | Implemented | Banner model disputed between decisions; card text English only | D-018, D-058, D-067; R-101 |
| Job status | Implemented | Cancel and regenerate are deferred | R-70, R-71 |
| Downloads and history | Implemented | 30-day deletion not automated | T-606 |
| Credits and payments | Implemented on mock | Razorpay never run; refunds and invoices missing | T-407; T-603; R-20 |
| Subscriptions | Not present | Not in any document | Proposed only |
| Notifications | Email for confirm, reset, video ready | No in-app notifications; toast unused | Code |
| Administration | Not present | Whole milestone M6 | T-600 to T-611 |
| Security, monitoring, scale | Basics in place | Review, alerts, backups, CI, single process | M7; D-009 |

## 9. Proposed Product Scope

**DRAFT / PROPOSED FOR REVIEW.** Three groups, by how firmly the repository supports them.

### 9.1 In scope: already documented as required

1. Finish and verify what exists: live payment and provider checks, real sample clips, portrait
   reframe, the 30-voice catalogue.
2. Build the documented but missing items: daily limit, saved-voice reuse, admin and operations,
   media retention.
3. Production readiness: hosting, email service, security review, monitoring, backups, legal texts.

### 9.2 Needs a decision before it can be scoped

1. Which banner model stands: company clips behind a switch, or the customer's own required image.
2. The quality bar for a sellable video, which decides the model tier and cost.
3. Hosting provider and region; the email service.
4. Whether a prepaid wallet needs regulatory registration; GST treatment.

### 9.3 Possible enhancements (Proposed; not in any document unless a requirement is cited)

| Enhancement | Status in repository |
| --- | --- |
| Edit or rename saved scripts | Deferred (R-73) |
| Cancel or regenerate a job | Deferred (R-70, R-71) |
| Card text in Gurmukhi and Devanagari | Needs verification (R-101) |
| Account deletion and profile editing | Deferred in `docs/M2-PLAN.md` |
| Reusable photo library | Not documented |
| In-app notifications | Not documented |
| Teams, coupons, more languages, mobile app, several backend instances | Deferred (R-31 to R-33) |
| Subscriptions, projects, video editing | Not documented; video editing ruled out by `docs/UX.md` |

**Out of scope in the documents:** cashing out credits and other payment gateways (R-40, R-41).

## 10. Module-wise Epics

**DRAFT / PROPOSED FOR REVIEW.** "Source" shows whether the epic restates existing planned work
or is new in this document.

| Epic | Name | Aim | Source |
| --- | --- | --- | --- |
| E1 | POC stabilisation | Records, decisions and tests match the code | New; uses T-006, T-008, T-363, T-364 |
| E2 | Accounts and onboarding | A customer can join under real terms and manage the account | M2, T-707; part new |
| E3 | Wallet and credits | Spending is limited and correctable | T-503, T-602 |
| E4 | Payments | Real money is taken correctly and can be reversed | T-407, T-558, T-560, T-603 |
| E5 | Photos and assets | Any reasonable photo can be used | T-624, R-102 |
| E6 | Scripts | Scripts are easy to reuse | R-73 |
| E7 | Voices | Customers can hear and trust the voice they pick | D-071, D-074, T-516, T-517, R-94 |
| E8 | Video generation and jobs | Videos meet an agreed quality bar | Q-18, T-705, R-70, R-71 |
| E9 | Branding and banners | One agreed banner model, in the customer's language | D-067, D-083, R-101 |
| E10 | History, downloads and retention | Media is kept and removed as promised | D-054, T-606, T-703 |
| E11 | Notifications | Customers learn what happened without watching the screen | Q-04; part new |
| E12 | Administration | Staff can see and correct accounts, money and jobs | M6 |
| E13 | Production readiness | The service can run safely for paying customers | M7 |

## 11. Detailed User Story Backlog

**DRAFT / PROPOSED FOR REVIEW.** 39 stories. Priority uses Must / Should / Could. "Area" is the
implementation area. Where a story maps to an existing task, the task id is given so the team can
reuse its acceptance wording from `docs/MILESTONES.md`.

### Epic E1 — POC stabilisation

**US-001 — Tracker and documents match the code** · Must · Area: Documentation

- *As a* developer, *I want* the tracker and design documents to state what is really built,
  *so that* planning starts from facts.
- **Description:** tasks T-509, T-514, T-515 and T-559 are "To do" in `tasks.json` although
  `docs/M3.5-PLAN.md` says the code is ahead. `docs/HLD.md` section 2 and `README.md` are stale.
- **Requirements:** check each task against code and tests; record status and evidence; update
  the stale sections.
- **Acceptance criteria:** each of the four tasks has a status with evidence; `sync.py`
  cross-check passes; `README.md` no longer says "No login".
- **Dependencies:** none.

**US-002 — Pending decisions are settled** · Must · Area: Documentation

- *As the* product owner, *I want* every unconfirmed decision put to me in one list, *so that*
  the team stops building on assumptions.
- **Description:** 20 decisions are "Proposed" and two are "Assumed" (D-080, D-081); T-008 (design
  approval) is open; there is no D-082.
- **Requirements:** present each with its trade-off; record the answer as a new entry.
- **Acceptance criteria:** no decision remains Proposed or Assumed without an owner note;
  D-071's "five voices per gender" is replaced or confirmed for the 30-voice catalogue.
- **Dependencies:** owner availability.

**US-003 — Tests run on every developer machine and on each change** · Should · Area: Infrastructure

- *As a* developer, *I want* one documented way to run all tests without Docker and an automatic
  run on each change, *so that* regressions are caught early.
- **Description:** tests assume Docker PostgreSQL 17; there is no CI (`docs/M1-PLAN.md` deferred
  it because the repository had no remote).
- **Requirements:** document a dedicated local test database; add a CI job running `check.sh` and
  `npm run check` on mock services only.
- **Acceptance criteria:** a new developer runs both checks from the README alone; CI fails a
  change that breaks a test; no CI job can reach fal.ai or Razorpay.
- **Dependencies:** a hosted repository with CI minutes (Open).

**US-004 — Responsive work is closed out** · Must · Area: Frontend

- *As a* customer on a phone, *I want* every screen to work with zoom, keyboard and on my real
  device, *so that* I can use the product anywhere.
- **Description:** tasks T-363 and T-364.
- **Requirements:** 200% zoom pass; keyboard-only pass; owner's check on a real iPhone, Android
  phone and tablet.
- **Acceptance criteria:** no fault at 200% zoom; every action reachable by keyboard; owner
  confirms the four real-device points listed in T-364.
- **Dependencies:** owner's devices.

### Epic E2 — Accounts and onboarding

**US-005 — Accept terms at sign-up** · Must · Area: Frontend, Backend, Database

- *As a* new customer, *I want* to read and accept the terms and privacy policy when I sign up,
  *so that* I know the rules, including that credits are not refundable.
- **Description:** the sign-up design has a terms checkbox; it was left out until real texts
  exist (`docs/M2-PLAN.md`, task T-707, decision D-053).
- **Requirements:** owner-supplied terms, privacy and refund texts; a required, unticked checkbox;
  the accepted version and time stored on the account.
- **Acceptance criteria:** sign-up is refused without acceptance; the stored version matches the
  text shown; the texts are reachable while logged out.
- **Dependencies:** legal review (T-707); US-002.

**US-006 — Real emails from a chosen service** · Must · Area: Integration, Infrastructure

- *As a* customer, *I want* confirmation and reset emails to arrive reliably, *so that* I can
  start and recover my account.
- **Description:** Gmail SMTP is coded and one test mail was received (T-557). Question Q-04
  (which service, which address) is open; `docs/DEPLOY.md` notes SMTP may be blocked on Render.
- **Requirements:** owner chooses the service; confirmation, reset and video-ready emails seen
  live.
- **Acceptance criteria:** each of the three emails reaches a test inbox, not spam; production
  refuses to start without email configured (already coded).
- **Dependencies:** Q-04; hosting (US-034).

**US-007 — Manage my profile and close my account** · Could · Area: Frontend, Backend, Database

- *As a* customer, *I want* to change my name and delete my account, *so that* I control my data.
- **Description:** not built; account deletion is listed as deferred in `docs/M2-PLAN.md`.
  Proposed enhancement.
- **Requirements:** edit name; delete account with confirmation; define what happens to credits,
  media and ledger rows.
- **Acceptance criteria:** a deleted account cannot log in; its media is removed; ledger rows are
  kept as the money rules require.
- **Dependencies:** owner decision on unused credits at deletion (Open); US-026.

### Epic E3 — Wallet and credits

**US-008 — Daily video limit outside production** · Must · Area: Backend, Frontend

- *As the* owner, *I want* test environments limited to 50 video approvals per customer per day,
  *so that* a mistake cannot run up provider costs.
- **Description:** decision D-046, task T-503. The setting exists; nothing enforces it.
- **Requirements:** count approvals per day at approval time; no limit in production; voices
  never limited.
- **Acceptance criteria:** the 51st approval in a day answers 429 `daily_limit_reached` and holds
  nothing; production with the same count succeeds; the screen explains the limit.
- **Dependencies:** none.

**US-009 — Staff correct a customer's balance** · Must · Area: Backend, Database

- *As a* staff member, *I want* to adjust a balance with a recorded reason, *so that* a customer
  charged for a video that was never made gets the credits back.
- **Description:** task T-602. Decision D-051 already promises this to customers.
- **Requirements:** admin-only action; reason required; written through the ledger as an
  `adjustment`; audit log entry.
- **Acceptance criteria:** a non-admin gets 403; the adjustment appears once in the customer's
  transactions; repeating the same request does not adjust twice.
- **Dependencies:** US-030.

### Epic E4 — Payments

**US-010 — Buy credits in Razorpay test mode** · Must · Area: Integration

- *As the* owner, *I want* one full purchase run against Razorpay's test mode, *so that* I know
  the payment code works before taking money.
- **Description:** tasks T-407 and T-558. Razorpay has never been called; four facts in
  `docs/RAZORPAY-FACTS.md` are unverified (key prefix, payments list, webhook encoding, retries).
- **Requirements:** owner approves the run; normal purchase, closed-tab, failed-then-paid cases.
- **Acceptance criteria:** each case credits the wallet exactly once; the four unverified facts
  are recorded as confirmed or corrected.
- **Dependencies:** owner's test keys and approval (Gate C).

**US-011 — Take a real payment** · Must · Area: Integration, Infrastructure

- *As a* customer, *I want* to pay with a real card or UPI and see my credits, *so that* I can
  use the product.
- **Description:** tasks T-560 and T-706. Whether these are one event or two is not stated.
- **Requirements:** live keys in production only; one real purchase; the fee actually deducted
  by Razorpay compared with the 2% plus GST assumed in decision D-062.
- **Acceptance criteria:** the purchase credits the wallet once; the amount settled to the owner
  equals the credits' price; a live key is refused outside production (already coded).
- **Dependencies:** US-010; US-034; owner approval.

**US-012 — Reverse credits when a payment is refunded** · Should · Area: Backend

- *As a* staff member, *I want* a refund issued in Razorpay to remove the credits once, *so that*
  the ledger matches the money.
- **Description:** task T-603, decision D-053. `refund` exists only as a ledger kind name.
- **Requirements:** detect the refund; write one `refund` entry; define behaviour when the
  credits are already spent (Open).
- **Acceptance criteria:** one refund removes the credits exactly once, even if notified twice.
- **Dependencies:** US-010; US-030.

**US-013 — Tax treatment and invoices** · Should · Area: Backend, Frontend

- *As a* business customer, *I want* a correct invoice for each purchase, *so that* I can account
  for it.
- **Description:** requirement R-20 needs verification. The owner answered "no GST on credits"
  (Q-03); decision D-062 leaves the tax question to an accountant.
- **Requirements:** accountant's ruling; an invoice or receipt per purchase if required.
- **Acceptance criteria:** the ruling is recorded as a decision; if invoices are required, each
  paid order has one the customer can download.
- **Dependencies:** accountant review (T-707).

### Epic E5 — Photos and assets

**US-014 — Use a landscape or square photo with the real provider** · Must · Area: Integration, Backend

- *As a* customer, *I want* a non-portrait photo to be made portrait for me, *so that* I am not
  turned away.
- **Description:** decision D-084, task T-624, requirement R-102. Today the real provider refuses
  such photos; only the mock reframes.
- **Requirements:** owner chooses a model and price; decide whether the customer pays; consent
  wording for an AI-altered photo; failure and refund rules.
- **Acceptance criteria:** a landscape photo yields a 3:4 portrait with the person whole; a
  failed reframe charges nothing; the customer is told the photo was changed.
- **Dependencies:** owner approval of model and cost (Gate C).

**US-015 — Reuse a photo I uploaded before** · Could · Area: Frontend, Backend, Database

- *As a* returning customer, *I want* to pick a previous photo, *so that* I do not upload the
  same one each time.
- **Description:** not built and not documented. Proposed enhancement. Photos are stored per job.
- **Requirements:** a personal photo library, private to the customer, under the same consent
  and 30-day retention rules.
- **Acceptance criteria:** a saved photo can start a new job; consent is still required per job;
  another customer can never see it.
- **Dependencies:** US-026; owner decision on retention of library photos (Open).

### Epic E6 — Scripts

**US-016 — Edit and rename saved scripts** · Could · Area: Frontend, Backend

- *As a* customer, *I want* to rename and edit a saved script, *so that* my library stays tidy.
- **Description:** deferred requirement R-73. Today a script can be reused or deleted only.
- **Requirements:** edit text and an optional title; past videos keep their own copy (D-017).
- **Acceptance criteria:** editing a script never changes a past video; the same length and
  language checks apply as for a new script.
- **Dependencies:** none.

### Epic E7 — Voices

**US-017 — Choose from the full voice catalogue** · Must · Area: Backend, Frontend

- *As a* customer, *I want* to choose among all 30 available voices with a short description of
  each, *so that* I find one that suits my video.
- **Description:** built on `voice-catalogue-30` (PR #1, commit `45efe3b`; 14 female, 16 male,
  with a `style` word) and `feat/voice-selection-ui` (PR #2, commit `79fbf57`), with the `style`
  contract/rendering fix on `fix/voice-style-field`. It supersedes D-071's five-per-gender limit
  and exposes `style` in `VoicePresetOut`.
- **Requirements:** fetch the configured catalogue from `GET /api/v1/config`; display every
  configured voice with its name, gender and style; allow selecting any supported voice and keep
  the selected `voice_preset_id` through the creation flow; preserve backward compatibility for the
  original 10 voice IDs.
- **Acceptance criteria:**
  - `GET /api/v1/config` lists all 30 configured presets with `id`, `name`, `gender`, `style`,
    `languages`, and `sample_languages`; each can be used for a job.
  - The frontend successfully fetches the available voice catalogue from the backend.
  - All configured voices are displayed with their correct names, gender and style.
  - Users can select any supported voice.
  - The selected voice ID is correctly maintained throughout the creation workflow.
  - Existing voice IDs (first 10 original presets) remain backward compatible.
  - The catalogue works without frontend or backend errors.
- **Dependencies:** US-002; database tests; frontend/backend merge verification (US-037).

**US-018 — Hear a real sample of each voice** · Must · Area: Integration, Frontend, Backend

- *As a* customer, *I want* "Play sample" to play the real voice, *so that* I know how my video
  will sound.
- **Description:** decision D-074. Preset sample clips are stored under
  `voice-samples/<id>/<language>.wav` and served by `GET /api/v1/voice-presets/{id}/sample`.
  With 30 voices and 3 languages, the full set is 90 clips. Mock clips verify the pipeline at zero
  cost; real Gemini TTS clips require owner approval (Gate C) before running `--confirm-paid-run`.
- **Requirements:** generate/store sample clips per voice and language; support play, pause,
  resume and replay controls on the voice selection screen; handle missing/unavailable clips
  gracefully without blocking voice selection; ensure sample playback never triggers a paid TTS
  generation call or credit charge.
- **Acceptance criteria:**
  - Every available voice has its corresponding sample audio on the server (90 clips across
    English, Hindi and Punjabi; mock tones verified locally, real Gemini clips pending Gate C
    owner approval).
  - Users can play and listen to samples from the voice selection screen.
  - Samples correspond to the correct voice and supported language.
  - Playback controls work correctly, including play, pause and replay.
  - Missing or unavailable samples are handled gracefully (disabled button when unadvertised,
    clear alert on 404/error while still allowing voice selection).
  - Sample playback does not trigger an unintended audio-generation charge or provider call.
  - The picker offers "Play sample" only where a clip exists (`sample_languages`).
- **Dependencies:** owner approval of the paid run (Gate C) for live Gemini clips; US-034 for the
  production server.

**US-019 — Reuse the voice of a failed video** · Should · Area: Backend, Frontend

- *As a* customer, *I want* to make a new video with a voice I already paid for when the video
  failed, *so that* I do not pay for the voice twice.
- **Description:** decisions D-043 and D-050, tasks T-516 and T-517. The routes answer 501.
  How this sits beside the newer voice picker is not documented.
- **Requirements:** list reusable voices; new job starts at review with no voice charge; script
  and language locked.
- **Acceptance criteria:** no `voice_charge` on the new job; price from the voice's length;
  another customer's voice answers 404.
- **Dependencies:** owner confirms it is still wanted (Open); design for the combined picker.

**US-020 — Voice cloning proven with the real provider** · Out of Scope (Current Release) / Future Work · Area: Integration

- *As a* customer, *I want* my cloned voice to work and sound like me, *so that* the 150 credits
  are worth paying.
- **Scope note:** User-recorded voice cloning / custom voice generation is **explicitly excluded
  from the current verification scope** and will be planned separately after preset voice
  selection and audio generation (`US-017`, `US-018`, `US-037`, `US-038`) are verified.
- **Description:** decision D-079, requirement R-94. Built on mock; off with the real provider.
  How the cloned voice id is passed to the speech model is unverified.
- **Future workflow expected to cover:** user records their own voice; recorded audio is uploaded
  and validated; voice sample is processed by the voice-cloning provider; custom voice is created
  and associated with the user's account; user generates and previews audio using their cloned
  voice instead of preset voices.
- **Requirements (when scheduled):** one owner-approved live clone with English and Hindi speech;
  confirm or fix the request field; then switch cloning on; review and expand US-020.
- **Acceptance criteria:** the live clone speaks in both languages; a refused clone returns the
  150 credits; cloning stays off until the test passes.
- **Dependencies:** owner approval (about $1.60 per `docs/M5.6-PLAN.md`); US-002 (D-080, D-081);
  preset voice verification complete.

### Epic E8 — Video generation and jobs

**US-021 — An agreed quality bar for videos** · Must · Area: Product decision

- *As the* owner, *I want* written criteria for a sellable video, *so that* the model tier and
  price are chosen on purpose.
- **Description:** question Q-18 is open; requirements R-60 to R-63 need verification. The
  standard model costs $0.0562 per second, the pro model $0.115 (`docs/FAL-VIDEO-FACTS.md`).
- **Requirements:** criteria for realism, resolution and face consistency; a live sample judged
  against them.
- **Acceptance criteria:** criteria recorded as a decision; one live video per language assessed
  and the result recorded.
- **Dependencies:** owner; a paid live run (Gate C).

**US-022 — A full-length branded video with the real provider** · Must · Area: Integration

- *As the* owner, *I want* one real video with cards, at the longest allowed length, *so that* I
  know the whole pipeline works before launch.
- **Description:** task T-705. The only live run so far was about 10 seconds. Joining real model
  output with cards, and the 60-second limit, are unverified (`docs/HLD.md` section 10).
- **Requirements:** owner approves the spend (about $3.37 for 60 seconds, arithmetic from
  `docs/FAL-VIDEO-FACTS.md`); record output size, frame rate and how failures are billed.
- **Acceptance criteria:** the video completes with cards; the charge equals the quoted price;
  the unverified facts are recorded.
- **Dependencies:** US-021; US-034; owner approval.

**US-023 — Cancel or redo a video** · Could · Area: Backend, Frontend

- *As a* customer, *I want* to cancel a video in progress or make it again without starting
  over, *so that* a mistake costs me less.
- **Description:** deferred requirements R-70 and R-71. Not built.
- **Requirements:** define what is charged on cancel, since the provider may already have
  billed (Open).
- **Acceptance criteria:** a cancelled job never captures credits twice; the customer is told
  exactly what was charged.
- **Dependencies:** provider cancellation behaviour, unverified; owner decision on charging.

### Epic E9 — Branding and banners

**US-024 — One agreed banner model** · Must · Area: Product decision, Backend, Frontend

- *As a* customer, *I want* banners to work one clear way, *so that* I know whether a banner is
  required and where it comes from.
- **Description:** decisions D-018 and D-058 (company clips behind an "Add banners" switch) and
  D-067 (the customer's own image, required) are all Confirmed. The code follows D-067; the
  templates code, several designs and tasks T-514, T-607 and T-611 follow the older model.
- **Requirements:** owner decides; the losing decision is marked superseded; unused code and
  designs are removed or kept on purpose.
- **Acceptance criteria:** one decision describes banners; designs, `docs/HLD.md` and the code
  agree with it; no route answers 501 for a banner field that will never be built.
- **Dependencies:** owner; affects US-032.

**US-025 — Names and credits in Punjabi and Hindi script** · Should · Area: Backend

- *As a* customer, *I want* the speaker's name and my credit line in Gurmukhi or Devanagari,
  *so that* the card matches the language of the video.
- **Description:** requirement R-101. Card text accepts English letters only; a suitable font and
  a rendering test are needed.
- **Requirements:** add fonts under a compatible licence; verify correct shaping on the server.
- **Acceptance criteria:** a Gurmukhi and a Devanagari name render correctly on a sample card
  made on the production image; English cards are unchanged.
- **Dependencies:** none technical; licence check for the fonts.

### Epic E10 — History, downloads and retention

**US-026 — Media is deleted after 30 days** · Must · Area: Backend, Infrastructure

- *As a* customer, *I want* my photos, voices and videos removed after 30 days as promised,
  *so that* my likeness is not kept longer than stated.
- **Description:** decision D-054, task T-606. Nothing deletes local photos, audio, banner copies
  or job folders. S3 relies on a bucket rule described in `docs/DEPLOY.md`.
- **Requirements:** a scheduled clean-up; job rows, script copies and ledger rows stay; the
  screens say the media has expired.
- **Acceptance criteria:** with a test clock, media older than 30 days is gone and newer media
  remains; an expired video answers 410; the clean-up can be run twice safely.
- **Dependencies:** US-034 (where files live).

**US-027 — Videos stored and served from the chosen storage** · Must · Area: Infrastructure, Integration

- *As a* customer, *I want* my video to play and download reliably, *so that* I can use it.
- **Description:** decision D-068 (S3), task T-703. Coded against a stub; a real bucket, its
  access rule and download from the browser are unverified.
- **Requirements:** a real private bucket; signed links; the download button works from the
  site's address.
- **Acceptance criteria:** only the owner of a video can fetch it; a link expires after an hour;
  if storage fails the customer still gets the video and the job is flagged (already coded).
- **Dependencies:** US-034.

### Epic E11 — Notifications

**US-028 — Feedback for actions that finish off-screen** · Should · Area: Frontend

- *As a* customer, *I want* a short message when something I did succeeds out of sight, such as
  deleting a script, *so that* I know it worked.
- **Description:** `docs/UX.md` section 7 requires a toast for these cases. The component exists
  but is never mounted (also noted in `docs/M3.5-PLAN.md`).
- **Requirements:** mount the provider; use it for the cases UX.md lists.
- **Acceptance criteria:** deleting a script and changing a password each show a toast for four
  seconds; screen readers announce it.
- **Dependencies:** none.

**US-029 — Know when a long-running job finishes** · Could · Area: Frontend, Backend

- *As a* customer, *I want* to be told inside the app when a video or cloned voice is ready or
  has failed, *so that* I need not keep the page open.
- **Description:** a "video ready" email exists. There is no email for a failed video or a
  finished clone, and no in-app notification. Proposed enhancement.
- **Requirements:** decide which events notify and by which channel (Open).
- **Acceptance criteria:** each chosen event produces exactly one notification; a failure
  message says what was charged.
- **Dependencies:** US-006.

### Epic E12 — Administration

**US-030 — Admin access and read-only views** · Must · Area: Backend

- *As a* staff member, *I want* to look up users, payments, ledger entries and flagged jobs,
  *so that* I can answer customer questions.
- **Description:** tasks T-600 and T-601. Only the `role` column and the `audit_log` table exist.
- **Requirements:** admin contract first; admin-only routes; the first admin set by a command
  (question Q-11).
- **Acceptance criteria:** a non-admin gets 403 on every admin route; flagged jobs can be listed;
  every admin read of personal data is audit-logged.
- **Dependencies:** none.

**US-031 — Reconciliation report** · Must · Area: Backend

- *As the* owner, *I want* a report comparing Razorpay payments with ledger purchases and listing
  flagged jobs, *so that* I can trust the money.
- **Description:** task T-604; the exit evidence of milestone M6.
- **Requirements:** a report for a chosen period; differences listed per payment.
- **Acceptance criteria:** for a test period the totals match; a deliberately missing credit is
  reported.
- **Dependencies:** US-030; US-010.

**US-032 — Manage banner templates** · Could · Area: Backend, Frontend

- *As a* staff member, *I want* to add and retire company banner clips, *so that* customers have
  current choices.
- **Description:** tasks T-607 and T-611. Only meaningful if company templates survive US-024.
- **Requirements:** as in `docs/MILESTONES.md` M6.
- **Acceptance criteria:** as in T-607.
- **Dependencies:** US-024 (may remove this story).

**US-033 — Admin console screens** · Could · Area: Frontend

- *As a* staff member, *I want* screens for the admin actions, *so that* I do not need the
  command line.
- **Description:** task T-610, marked Optional. Project rules say optional tasks are built only
  when the owner asks.
- **Requirements:** the same actions as US-009, US-030 and US-031.
- **Acceptance criteria:** each action works identically by screen and by command.
- **Dependencies:** US-030; owner request.

### Epic E13 — Production readiness

**US-034 — A chosen, repeatable production deployment** · Must · Area: Infrastructure

- *As the* owner, *I want* the product running on a chosen host with HTTPS, backups and a tested
  restore, *so that* customers can rely on it.
- **Description:** tasks T-559 and T-702; question Q-07 (hosting) is open. `docs/DEPLOY.md`
  describes a Linux server and a Render blueprint; `frontend/vercel.json` already points at
  `api.sptel.in`, yet T-559 is "To do".
- **Requirements:** decide the host and region; one documented deployment; nightly backup; a
  restore performed once.
- **Acceptance criteria:** the full flow works over HTTPS on the domain; a restore from backup
  has been done and recorded; exactly one backend instance runs.
- **Dependencies:** Q-07.

**US-035 — Security review, monitoring and alerts** · Must · Area: Backend, Frontend, Infrastructure

- *As the* owner, *I want* known weaknesses fixed and failures reported to me, *so that* money
  and customer photos are safe.
- **Description:** tasks T-701, T-704 and T-710; requirement R-97 (upload size checked late).
- **Requirements:** security review and dependency audit; error tracking; an alert for a failed
  payment and a failed job; content security policy; request-size limit at the proxy.
- **Acceptance criteria:** no open high-severity finding; a forced payment failure and job
  failure each raise an alert; no inline script beyond what Razorpay needs.
- **Dependencies:** US-034.

**US-036 — Legal and regulatory clearance** · Must · Area: Product decision

- *As the* owner, *I want* a lawyer's and an accountant's view on the wallet and tax, *so that*
  the product can be sold lawfully.
- **Description:** questions Q-12 (wallet registration) and Q-03/R-20 (GST); task T-707.
  The consent wording for likeness, voice and cloning also awaits legal review (D-045, D-080).
- **Requirements:** written answers recorded as decisions.
- **Acceptance criteria:** Q-12 is answered; the three consent texts are approved or replaced.
- **Dependencies:** external advisers.

### Epic E7 (Current Verification Scope) — Local Integration, Selected-Voice Generation & TTS Cost Spike

> **No Duplicate Creation:** Preset catalogue (`US-017`) and voice samples (`US-018`) are already defined above and verified as part of this scope. Voice cloning (`US-020`) remains out of scope for the current task (planned separately for the future custom voice workflow).

**US-037 — Validate Merged Frontend and Backend Locally** · Must · Area: Frontend, Backend, Integration Testing

- *As a* developer, *I want to* run and validate the merged frontend and backend locally, *so that*
  I can identify integration issues and ensure the existing application remains stable before
  proceeding with further development.
- **Requirements:** run the frontend and backend locally; verify backend startup and database
  connectivity; verify frontend-to-backend communication; check existing application functionality
  after the merge; verify voice-related API endpoints; identify and resolve merge-related issues.
- **Acceptance criteria:**
  1. Frontend starts successfully.
  2. Backend starts successfully.
  3. Database connectivity works.
  4. Frontend APIs communicate with the backend correctly.
  5. Existing core workflows work without blocking errors.
  6. No unexpected runtime or API errors occur during verification.
  7. Issues found during testing are documented and resolved.
- **Dependencies:** merged development branch, local environment configuration and database
  availability.

**US-038 — Generate Audio Using the Selected Voice** · Must · Area: Frontend, Backend, TTS Integration

- *As a* customer, *I want* the audio to be generated using my selected preset voice, *so that* the
  generated speech matches the voice I selected from the available voice catalogue.
- **Requirements:** pass the selected voice ID from frontend to backend; validate the selected
  voice and supported language; pass the correct voice ID to the TTS provider; generate audio using
  the selected voice; return the generated audio to the frontend for playback; handle unsupported
  voices and generation failures appropriately.
- **Acceptance criteria:**
  1. Customer can select an available preset voice.
  2. Frontend sends the correct voice ID to the backend.
  3. Backend uses the selected voice ID for TTS generation.
  4. Generated audio corresponds to the selected voice.
  5. Customer can preview the generated audio.
  6. Unsupported voice selections return appropriate errors.
  7. The system does not silently replace the selected voice with a default voice.
  8. Frontend-to-backend-to-TTS integration is successfully verified.
- **Dependencies:** US-017, US-018 and successful local frontend/backend validation (US-037).

**US-039 — Compare TTS-10 and TTS-30 Model Costs** · Must · Type: Technical Spike · Area: AI Integration, Cost Analysis

- **Objective:** Investigate and compare the cost of the previously integrated TTS-10 model and the
  newly integrated TTS-30 model to determine the impact on existing platform pricing.
- **Requirements:** identify the exact model IDs used in both integrations; verify official
  provider pricing for both models; identify their billing units and charging mechanisms; compare
  costs using equivalent text inputs and supported languages; calculate the estimated generation
  cost for representative script lengths; identify the percentage difference in cost; evaluate the
  impact on existing platform pricing and margins; prepare a cost comparison report for Shruti.
- **Acceptance criteria:**
  1. Both model prices are verified against provider documentation.
  2. Billing units are clearly documented.
  3. A comparable cost analysis is completed.
  4. Estimated cost per audio generation is calculated.
  5. Any pricing or margin impact is identified.
  6. The report includes supporting references and verification dates.
  7. Findings are shared with Shruti for pricing review.
- **Dependencies:** official provider pricing documentation and exact model identifiers.
- **Deliverable:** [docs/verification/SHRUTI_TTS_PRICING_SUMMARY.md](verification/SHRUTI_TTS_PRICING_SUMMARY.md).

## 12. Acceptance Criteria

Each story above carries its own criteria. These apply to every story, and come from the
project's existing rules rather than from this document.

| Standard | Source |
| --- | --- |
| The work has evidence, not a claim: tests run and results recorded with one of five statuses | `CLAUDE.md` section 10; `docs/README.md` |
| A mock test is never reported as a live result | `CLAUDE.md` section 4 |
| Any call to fal.ai or Razorpay is approved by the owner for that run, with its cost stated first | Decisions D-021, D-076 |
| Money actions are idempotent, and status and ledger change together | `backend/CLAUDE.md` "Rules that protect money" |
| Another user's data answers 404; secrets never reach the browser | `backend/CLAUDE.md`, `frontend/CLAUDE.md` |
| Every screen meets the nine-point definition of done and is seen at phone, tablet and desktop widths | `docs/UX.md` section 8 |
| A changed API response comes with regenerated frontend types | `backend/CLAUDE.md` "API conventions" |
| A changed decision is a new decision entry, never a silent contradiction | `docs/DECISIONS.md` header |

## 13. Proposed Development Roadmap

**DRAFT / PROPOSED FOR REVIEW.** These phases are proposals, not commitments. No dates or effort
figures are given: the repository records neither team size nor working hours
(`docs/MILESTONES.md`: "No dates are given").

The existing documents already state an order: responsive work first, then one deployed customer
flow, then the rest of milestone M5, then M6 and M7 (`docs/MILESTONES.md` overview; decision
D-069). The phases below keep that order.

| Phase | Goal | Stories | Deliverables | Depends on | Exit criteria |
| --- | --- | --- | --- | --- | --- |
| 1. Assessment and stabilisation | The team works from accurate records and settled decisions | US-001, US-002, US-004, US-024 | Corrected tracker and documents; decisions answered; one banner model; responsive close-out | Owner's time | No Proposed or Assumed decision without an owner note; four stale tasks have evidence; real-device check done |
| 2. Core product functionality | Documented features that are missing get built, on mock | US-008, US-017, US-019, US-026, US-028, US-030, US-009 | Daily limit; 30-voice catalogue; saved-voice reuse; media clean-up; admin access and adjustment | Phase 1 decisions | Each story's criteria met with mock evidence |
| 3. Complete workflows and integrations | Every outside service is proven once | US-006, US-010, US-014, US-018, US-020, US-021, US-022, US-027, US-034 | Chosen host with a first deployment; live email; Razorpay test run; real sample clips; reframe model; live clone; quality bar; full-length live video; real storage | Owner approval for each paid run; question Q-07 | Each integration has a recorded live result |
| 4. Production readiness | The service is safe to sell | US-005, US-011, US-012, US-013, US-031, US-035, US-036 | Backup and restore proven; security review; alerts; terms; real payment; refunds; reconciliation | Phase 3; legal and tax advice; questions Q-04, Q-12, Q-18 | One real payment and one real branded video on production; no high-severity finding |
| 5. Future improvements and scale | Enhancements the owner chooses | US-003, US-007, US-015, US-016, US-023, US-025, US-029, US-032, US-033 | As chosen | Owner request for each | Set per story when chosen |

Notes for the team:

- US-003 (CI) sits in Phase 5 only because it needs a hosted repository; it could move to
  Phase 1 if one exists.
- Phase 3 can run beside Phase 2: it waits on the owner, not on Phase 2 code.
- Deferred items with no story (teams, coupons, more languages, mobile app, several backend
  instances) would join Phase 5 if the owner asks.

## 14. Technical Implementation Plan

"Existing" is what the code has today. "Proposed" is this document's suggestion.

| Area | Existing | Proposed changes |
| --- | --- | --- |
| Frontend | Eight feature folders; shared component library; generated API types; responsive layouts | Saved-voice choice in the voice picker; daily-limit message; toasts; terms checkbox; optional admin screens; regenerate types for `style` |
| Backend | Thirteen routers; job state machine with ledger; mock and fal providers | Enforce daily limit; build `GET /voices` and saved-voice jobs; new `admin` package; media clean-up task; refund handling; remove or keep templates per US-024 |
| Database | 17 migrations, 13 tables | Terms acceptance columns; admin audit use; possibly columns for refunds. No change needed for the 30 voices (presets live in settings) |
| AI and third-party | fal.ai video, three voice models, cloning; Razorpay; Gmail; S3 | Choose a reframe model; verify clone voice field; confirm Razorpay facts; choose the email service; decide the video model tier |
| Infrastructure | Docker image, Caddy, server script, Render blueprint, Vercel config | Choose the host; backups and restore; request-size limit at the proxy; CI; monitoring |
| Testing | 50 backend test files, 55 frontend test files, 3 browser specs; all on mock | Documented local test database; CI; a short recorded checklist for each owner-approved live run |
| Security and operations | Hashed passwords and sessions, origin check, in-memory rate limits, consent records | Security review; content security policy; alerts; legal review of consent texts |

**Constraints that shape the work (Doc).**

- The job code is one "lane": features that change the job lifecycle are built one after another
  (`docs/MILESTONES.md`, "Parallel plan").
- Each milestone writes its API contract first, so backend and frontend can work in parallel.
- A second backend instance is not safe until pollers can claim jobs and rate limits move out of
  memory (decisions D-009, D-035).

## 15. Non-Functional Requirements

Requirements already in the repository, with their recorded class. None is added here.

| Topic | Requirement | Class and source |
| --- | --- | --- |
| Devices | Every screen works from 320 to 1920 px wide, portrait and landscape | Confirmed, R-88 |
| Usability | Validation at the field, loaders for every wait, state updates without refresh | Confirmed, R-79 to R-81 |
| Privacy | A customer sees only their own videos, files, scripts, wallet and payments | Assumed, R-12 |
| Consent | Likeness consent recorded per video; outputs labelled AI-generated | Assumed, R-14 |
| Secrets | Keys only in environment variables on the server | Assumed, R-58 |
| Uploads | Checked for type and size and re-encoded | Assumed, R-59 |
| Reliability | Jobs survive a restart and are never submitted for payment twice | Assumed, R-56 |
| Money | Integers only; credited exactly once | Decisions D-014, D-016 |
| Retention | Media kept 30 days | Decision D-054; R-74 needs verification |
| Scale | One backend instance; more is deferred | Deferred, R-33 |
| Cost control | No real provider or payment call without owner approval | Confirmed, R-95 |

**Not defined anywhere (Open):** availability target, response-time targets, expected number of
customers, backup retention period, supported browser versions beyond current Chrome and Safari.

## 16. Dependencies and Risks

| Risk | Why it matters | Evidence | Possible handling |
| --- | --- | --- | --- |
| Live behaviour differs from mock | Almost all verification is on mock services | Tracker: 85 tasks MOCK-VERIFIED, 24 VERIFIED of 151 | Phase 3 proves each integration once |
| Customers charged with no remedy | Unknown-outcome videos are charged and promised a staff check; no staff tool exists | D-005, D-051; no admin code | US-009 and US-030 before any real customer |
| Conflicting banner decisions | Work may be built to the wrong model | D-018, D-058, D-067 | US-024 first |
| Unverified provider facts | Billing of failures, output format, cloned-voice field | `docs/HLD.md` section 10; R-94 | Record them during approved live runs |
| Regulatory and tax exposure | A prepaid wallet may need registration; GST unclear | Q-12, R-20, R-21 | US-036 before taking real money |
| Single process | One failure stops API, polling and joining | D-009 | Accept for launch; revisit with measured load |
| Real cost of testing | Each live check costs money and needs approval | D-076 | Plan live checks as a short list with costs |
| Records lag the code | Planning from the tracker alone would repeat finished work | `docs/M3.5-PLAN.md` | US-001 |
| Media kept past 30 days | Breaks the promise made to customers | D-054; no clean-up code | US-026 |
| Unmerged work | The 30-voice branch is committed but not merged, and its database tests were not run in this review | Branch `voice-catalogue-30` | Run database tests; owner approval; merge |

External dependencies: fal.ai, Razorpay, an email service, AWS S3 (or the chosen storage),
Vercel, the hosting provider, a lawyer and an accountant.

## 17. Assumptions and Constraints

### 17.1 Confirmed facts from the repository

- The product is a paid, multi-user platform on prepaid credits (R-42, D-007).
- Prices: 10 credits per voice, 20 credits per second of video (D-038, D-006).
- Engineering tests on mock services only; live runs are the owner's call (D-076).
- No admin function, no media clean-up and no CI exist in the code.
- Razorpay has not been called; one live video and one live email are recorded.

### 17.2 Reasonable assumptions made by this document

- "Complete product" means the documented milestones M0 to M7 finished and proven live. The
  owner has not defined it.
- The code on `development` is the baseline; the unmerged `voice-catalogue-30` branch is
  treated as work in progress.
- Features found in code were not all executed for this document. Statuses rely on reading the
  code and on the tracker's recorded evidence.
- The customer's-own-banner model is what customers see today, because the code follows D-067.
  Which model is intended remains Open.

### 17.3 Proposed product enhancements (not requirements)

US-007, US-015, US-029 and the "possible enhancements" in section 9.3. Subscriptions, projects
and video editing are listed only because the brief asked about them; nothing in the repository
calls for them.

### 17.4 Constraints

- Project rules in `CLAUDE.md`, `backend/CLAUDE.md` and `frontend/CLAUDE.md` govern all work.
- Optional tasks are built only when the owner asks.
- `backend/.env` must not be opened by assistants or agents.
- No delivery dates can be given: team size and hours are unknown.

## 18. Open Questions and Clarifications

### 18.1 Decisions requiring product owner approval

| # | Decision | Reference |
| --- | --- | --- |
| 1 | Which banner model stands | D-018, D-058, D-067 |
| 2 | Thirty voices in place of five per gender | D-071; branch `voice-catalogue-30` |
| 3 | What makes a video good enough to sell; standard or pro model | Q-18 |
| 4 | Hosting provider and region | Q-07 |
| 5 | Email service and sender address | Q-04 |
| 6 | Wallet registration and GST | Q-12, R-20 |
| 7 | The AI reframe model, its cost and who pays | R-102, T-624 |
| 8 | Confirm or change D-080 and D-081; approve the 20 Proposed decisions | T-008 |
| 9 | Each paid live run: sample clips, clone test, full-length video, Razorpay test | D-076 |
| 10 | Whether saved-voice reuse (D-043) is still wanted | T-516, T-517 |
| 11 | Which enhancements in section 9.3, if any, are wanted | — |

### 18.2 Questions for the development team

1. Is the backend at `api.sptel.in` the deployment meant by task T-559? On which host?
2. Are tasks T-509, T-514 and T-515 finished? What evidence should the tracker carry?
3. Should the unused `templates` code and the 501 template fields be removed?
4. Is the real purchase in T-560 the same event as T-706?
5. What happened to decision D-082?
6. Is Windows without Docker, on PostgreSQL 14, a supported developer set-up?
7. Who owns the BE-Core lane (`backend/app/core/`) for the 30-voice change?
8. How should the saved-voice choice sit beside the newer voice picker?
9. Are there usage or load expectations that should set non-functional targets?

## 19. Recommended Next Steps

1. Review this draft with the team and correct any wrong finding in section 5.
2. Hold one decision session with the owner on the items in section 18.1, starting with banners.
3. Bring the tracker and stale documents up to date (US-001).
4. Run the PostgreSQL-backed tests for the `voice-catalogue-30` branch, then decide on merging.
5. Agree the list of paid live checks and their costs with the owner before Phase 3.
6. Re-issue this backlog as version 0.2 with the team's corrections before any estimating.

## Appendix A. What was and was not inspected

| Inspected | How |
| --- | --- |
| All documents under `docs/`, both `CLAUDE.md` rule files, `README.md` | Read; see `docs/REPOSITORY-ANALYSIS.md` for per-file detail |
| Backend packages, routes and settings | Read and searched; not every function read line by line |
| Frontend routes, feature folders, API client | Searched; components not read in full |
| Tracker files | Read by script |
| Voice code and its tests | Read closely; database-free tests run |

| Not inspected | Why |
| --- | --- |
| `backend/.env` | Forbidden by project rules |
| Any live service (fal.ai, Razorpay, production, S3) | Paid or production; not permitted |
| The full test suites | Most need PostgreSQL; only 83 database-free voice tests were run |
| The 44 design boards as rendered pictures | Text was extracted; they were not viewed in a browser |
| Git history beyond recent commit titles | Not needed for this assessment |
