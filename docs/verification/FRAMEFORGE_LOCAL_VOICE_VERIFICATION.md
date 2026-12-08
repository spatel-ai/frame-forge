# Frameforge local voice verification

Run on 2026-12-07 on branch `development` at commit `79fbf57`. Mock services only. No fal.ai or
Razorpay call was made, no audio was generated, `backend/.env` was not opened, and no database
was contacted.

**Final state (section 21, tenth run, branch `fix/voice-style-field`, uncommitted):** every
frontend and backend check passes. Backend: 1,001 tests passed, 0 failed, on `frameforge_test`;
Ruff, format and mypy clean. Frontend: lint, type check and 674 tests pass. Still open: the
existing Playwright suite (needs Docker), real voice samples (not available), paid generation
(not approved), and anything against the real provider (not verified).

**Earlier state (section 17, sixth run):** the database blocker is resolved. On the fix branch
the script reports 24 PASS, 3 FAIL, 1 BLOCKED. The backend suite ran against `frameforge_test`
(997 passed, 4 failed) and real jobs ran through the mock backend for the chosen voices. The
text below this paragraph describes the earlier runs, kept for the record.

**Earlier overall status: FAIL (one check) and BLOCKED (five checks).** Script run four:
22 PASS, 1 FAIL, 5 BLOCKED, exit code 1.

- The one FAIL is the API contract comparison: the backend sends a `style` field that the
  frontend's stored contract lacks and its code never reads (finding A).
- The five BLOCKED steps all need a database: no safe credential for a dedicated
  `frameforge_test` database is configured, so the backend could not be started and the
  database tests and the existing browser suite could not run.
- Everything else that can run without a database passed.

Earlier runs on the same day showed 0 FAIL only because the contract comparison was not yet a
step of the script; the mismatch was already recorded as a finding. The totals now include it.

Statuses used: PASS, FAIL, BLOCKED, NOT RUN, MOCK-VERIFIED, NOT VERIFIED, and for samples
NOT AVAILABLE and NOT APPROVED.

## 1. Environment summary

| Item | Value |
| --- | --- |
| Machine | Windows 10, PowerShell 5.1 |
| Tools found | git, node 24.14.0, npm 11.5.2, uv 0.13.12, ffmpeg, ffprobe |
| PostgreSQL | Service `postgresql-x64-14` is running locally; not contacted |
| Docker | Not installed |
| Script | `scripts/verify-local-voice-flow.ps1` with helpers `scripts/verify_voice_catalogue.py`, `scripts/verify-voice-browser.mjs` and `scripts/verify_voice_runtime.py` |
| Command | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-local-voice-flow.ps1` |
| Script result (fourth and latest run) | 22 PASS, 1 FAIL, 5 BLOCKED, 0 NOT RUN; exit code 1 |
| The FAIL | `contract:voice-preset-fields`: "backend sends [style] which the frontend's stored contract lacks; not read by voiceCatalog.ts: [style]" |
| The BLOCKED steps | `database:dedicated-test-db`, `backend:all-tests`, `backend:start`, `voice:running-system-flow`, `e2e:playwright` |
| Test-database variable | `FRAMEFORGE_TEST_DATABASE_URL` and `DATABASE_URL` are absent at shell, user and machine level (presence checked only) |
| PostgreSQL login rules | `pg_hba.conf` requires a password (scram-sha-256) for every local connection, so nothing can be listed without credentials |

## 2. Git and merge verification

| Check | Status | Evidence |
| --- | --- | --- |
| Current branch | PASS | `development` |
| Backend PR #1 merged | PASS | `45efe3b Merge pull request #1 from spatel-ai/voice-catalogue-30` |
| Frontend PR #2 merged | PASS | `79fbf57 Merge pull request #2 from spatel-ai/feat/voice-selection-ui` |
| No tracked file modified | PASS | `git status --porcelain --untracked-files=no` is empty, before and after the run |

Since the pre-voice commit `07ad216`, 19 files changed (9 backend, 10 frontend).

## 3. Backend test results

| Check | Status | Evidence |
| --- | --- | --- |
| `uv run ruff check .` | PASS | "All checks passed!" |
| `uv run ruff format --check .` | PASS | "136 files already formatted" |
| `uv run mypy` | PASS | "no issues found in 80 source files" |
| Voice tests that need no database | PASS | 83 passed, 1 deselected (`test_m56_settings.py`, `test_m56_provider.py`, one test of `test_m56_preset_jobs.py`) |
| Full backend suite (`uv run pytest`) | BLOCKED | Needs PostgreSQL; see section 11, blocker 1 |

## 4. Frontend test results

| Check | Status | Evidence |
| --- | --- | --- |
| `npm run lint` | PASS | Exit 0; 6 warnings, no errors |
| `npx tsc -b` | PASS | Exit 0, no output |
| `npx vitest run` | PASS | 55 test files, 673 tests passed |
| Voice tests alone | PASS | 4 test files, 67 tests passed |

## 5. Build results

| Check | Status | Evidence |
| --- | --- | --- |
| `npm run build` | PASS | "built in 3.91s"; output in `frontend/dist` (git-ignored) |

## 6. Local start-up and API health

| Check | Status | Evidence |
| --- | --- | --- |
| Frontend dev server | PASS | Answered 200 on port 5181; stopped by the script afterwards |
| Backend in mock mode | BLOCKED | The backend refuses to start without a reachable, migrated database |
| `/healthz` and `/api/v1/config` over HTTP | BLOCKED | Backend not started |
| Existing Playwright suite | BLOCKED | Its seeded backend (`frontend/e2e/scripts/e2e-backend.sh`) uses the Docker database |
| Browser check with a mocked API (no backend, database or Docker) | PASS | `scripts/verify-voice-browser.mjs` in headless Chromium: "female=14 male=16 playDisabled=16/16 sent=zubenelgenubi review=true audio=1 problems=0" |
| Real jobs through a running backend (`scripts/verify_voice_runtime.py`) | BLOCKED | Written but never run: it needs the backend, which needs the test database |

**Can browser tests run without the database or Docker?** The existing suite cannot: its global
set-up logs in a seeded account and looks up seeded videos through a running backend. A browser
check can run if every `/api` call is answered inside the test. The new script does that, using
the real `GET /api/v1/config` response (taken from the route with no database) as the catalogue.

## 7. Voice catalogue results

Checked by calling the function that builds the `voice_options` block of `GET /api/v1/config`
(`backend/app/jobs/routes.py`, `_voice_options`), not over HTTP.

| Check | Status | Evidence |
| --- | --- | --- |
| 30 voices, unique ids | MOCK-VERIFIED | `voices=30`, no duplicate id |
| 14 female, 16 male | MOCK-VERIFIED | `female=14 male=16` |
| Each entry carries id, name, gender, style | MOCK-VERIFIED | Compared entry by entry with `backend/app/core/config.py` |
| `GET /api/v1/config` through the real route | MOCK-VERIFIED | Called in-process with the mock provider and no database: status 200, 30 presets |
| Catalogue over HTTP from a running backend | BLOCKED | Backend not started |
| Real browser shows the 30-voice catalogue | MOCK-VERIFIED | Headless Chromium against the dev server with a mocked API: 14 cards under Female, 16 under Male |
| Selected voice stays selected | MOCK-VERIFIED | Same run: the chosen card was still checked after the photo and script were filled in |
| Frontend shows the catalogue; gender filter works | MOCK-VERIFIED | Vitest: "gender filters the voices and displays names, descriptions, and supported characteristics" (`VoicePicker.test.tsx`), against a mocked API |
| Voice selection is kept and reported | MOCK-VERIFIED | Vitest: "requires selecting a voice before reporting a preset choice and clears on incompatible language change" |
| Frontend against a live backend in a browser | BLOCKED | Needs the running backend |

**Contract mismatch (see section 11, finding A).** The backend sends a `style` word for each
voice. The frontend does not read `style`; it looks for `description`, `characteristics` or
`tags`, and `sample_url`, none of which the backend sends. The voice cards therefore show no
description or style. The generated API types (`frontend/src/api/openapi.json`,
`schema.d.ts`) were not regenerated and do not contain `style`.

## 8. Sample playback results

| Question | Result | Status |
| --- | --- | --- |
| Sample files on disk (`backend/data/voice-samples/<id>/<language>.wav`) | 0 of 90 (30 voices × 3 languages) | FAIL as a product state; expected until the owner runs the paid clip command |
| Voices with at least one sample file | 0 of 30 | — |
| Catalogue advertises a sample only where a file exists | `sample_languages` is empty for all 30 and matches the disk | MOCK-VERIFIED |
| Sample URL works (`GET /api/v1/voice-presets/{id}/sample`) | Not requested: backend not started. By code it would answer 404 `sample_not_found` | BLOCKED |
| Play button wiring | Vitest: "Play fetches the sample with the language, plays it, and switches cleanly between cards"; "Play is disabled when the sample is missing for the language" | MOCK-VERIFIED |
| Play buttons in a real browser | All 16 "Play sample" buttons under Male were disabled, as they should be with no clip | MOCK-VERIFIED |
| Browser playback of a real clip | No clip exists to play | NOT VERIFIED |

Playable samples verified: **0**. No sample was created or synthesised.

## 9. Selected-voice end-to-end results

The chain was checked link by link. It was not run as one request through a live backend.

| Step | Status | Evidence |
| --- | --- | --- |
| 1–3. Open the picker, choose gender, select a voice | MOCK-VERIFIED | Vitest, `VoicePicker.test.tsx` |
| 4–5. Enter a script; frontend sends `voice_kind=preset` and `voice_preset_id=<id>` | MOCK-VERIFIED | Vitest: "preset sends kind and id"; "requires selecting a ready-made voice before submit and passes its preset id to createJob". Code: `frontend/src/api/client.ts:108-109` |
| 6. Backend accepts the id | MOCK-VERIFIED | `_check_voice_choice` called directly for `kore`, `sulafat`, `puck`, `zubenelgenubi`: accepted |
| 6b. Invalid id refused | MOCK-VERIFIED | `nobody`, `Kore` (wrong case) and an empty id each refused with 422 `voice_not_available`; none reached the provider |
| 7. Provider receives the exact voice | MOCK-VERIFIED | Fake fal client recorded model `fal-ai/gemini-3.1-flash-tts` with `voice` = `Kore`, `Sulafat`, `Puck`, `Zubenelgenubi` |
| 6→7 in the job service code, with a stub in place of the database store | MOCK-VERIFIED | `JobService._generate_audio` run for `kore`, `sulafat`, `puck`, `zubenelgenubi`: the mock provider received `Kore`, `Sulafat`, `Puck`, `Zubenelgenubi`, and each job moved to `audio_ready` with a price. The default voice sent no preset. An id no longer in the catalogue made no provider call, failed the job and returned the voice charge |
| 6→7 as an actual backend job (create, charge, store, generate) | BLOCKED | The existing tests (`test_m56_preset_jobs.py`, 32 cases) build their fixtures on PostgreSQL. The stub above does not exercise job creation, the 10-credit charge or the ledger |
| 1–5 in a real browser | MOCK-VERIFIED | Headless Chromium, mocked API: chose Male, selected Zubenelgenubi, filled photo and script, ticked consent, pressed "Make my voice"; the request body carried `voice_kind=preset`, `voice_preset_id=zubenelgenubi` |
| 8. Frontend handles the returned audio | MOCK-VERIFIED | Same run: the review screen ("Listen to the voice") appeared, the player requested `/api/v1/jobs/<id>/audio` once and loaded it (duration 1 s). The audio was a stand-in clip served by the test, not one made by the backend |
| 8. Frontend handles audio made by the running backend | BLOCKED | Needs the backend |

Two female and two male voices were exercised. The backend test suite also covers all 30 at the
provider level (`test_m56_provider.py`, part of the 83 passing tests).

**Does selected-voice generation work in mock mode?** Each link is MOCK-VERIFIED, and the
frontend and backend agree on the request fields. The full flow in one running system is BLOCKED.

## 10. TTS cost comparison

| Item | Finding | Kind |
| --- | --- | --- |
| Model for preset voices | `fal-ai/gemini-3.1-flash-tts` (`gemini_model` in `backend/app/core/config.py`) | Code |
| Model before and after the catalogue change | Unchanged: the change added entries to a list of voice names only | Code (diff `07ad216..79fbf57`) |
| Price | "$0.05 per 1000 characters" | Official: https://fal.ai/models/fal-ai/gemini-3.1-flash-tts/llms.txt, read 2026-12-07 |
| Billing unit | Characters of text | Official, same page |
| Voice as a price factor | The page lists `voice` as an option with 30 values and states one price; no per-voice price is given | Official, same page |
| Same script, different voice | Same estimated cost | Calculated |
| Longest script (800 characters) | 800 ÷ 1000 × $0.05 = $0.04 per voice generation | Calculated |
| Making all sample clips | Was 30 calls (10 voices × 3 languages), now 90 calls; each a short sentence | Calculated from the code; total cost not computed here |

Not verified: whether the character count includes style instructions or differs for Hindi and
Punjabi script; the actual amount billed on an invoice. No paid generation was made.

**Conclusion.** Going from 10 to 30 voices does not change the model or the per-generation
price. The only cost effect found is the one-off sample-clip run, which now needs three times
as many calls. What the customer pays is unchanged: 10 credits per voice.

## 11. Bugs and blockers

### Blockers (need owner or team action)

1. **No safe test-database address.** Neither `FRAMEFORGE_TEST_DATABASE_URL` nor `DATABASE_URL`
   is set in the shell, there is no password file, and `backend/.env` must not be read. A
   database named `frameforge_test` appears to exist (section 16), but it cannot be used
   without its role's credential. This
   blocks the full backend suite, starting the backend, every HTTP check and the browser tests.
   PostgreSQL asks for a password on every local connection, so the database's existence cannot
   be checked without one. To unblock, either set `FRAMEFORGE_TEST_DATABASE_URL` for the user
   account, or run the script once with `-SetupDatabaseCredential` (a masked prompt that saves
   the password encrypted for the Windows user, outside the repository). A prompt of that kind
   was started once during this work and cancelled unanswered; nothing was saved. The script
   accepts only a local database named exactly `frameforge_test`.
2. **The browser suite assumes Docker.** `frontend/e2e/scripts/e2e-backend.sh` creates its
   database inside the Docker container. It needs a non-Docker path before it can run here.
3. **No real sample clips.** Making them is a paid run that only the owner may approve
   (decision D-076). Until then no sample can be played.

### Findings

| # | Finding | Severity | Where |
| --- | --- | --- | --- |
| A | Frontend ignores the backend's `style` field and expects `description`, `characteristics`/`tags` and `sample_url`, which the backend does not send. Voice cards show no style or description | Medium | `frontend/src/features/create/voice/voiceCatalog.ts`; `backend/app/voice_presets/schemas.py` |
| B | Generated API types were not regenerated after the backend change; `style` is missing | Low | `frontend/src/api/openapi.json`, `schema.d.ts`; rule in `backend/CLAUDE.md` "API conventions" |
| C | `README.md` is out of date: it says "No login", "No history", and lists only the default voices; it does not mention the voice catalogue | Low | `README.md` "Known limits" |
| D | `docs/HLD.md` section 5.6 still says "ten voices"; `docs/DEPLOY.md` says "about 30" clips from "10 voices"; decision D-071 says five voices per gender | Low | Those files |
| E | Six lint warnings (no errors), two of them in voice files (`VoicePicker.test.tsx:62`, `CloneVoiceDialog.tsx:89`) | Low | `npm run lint` output |

No unit or integration test failed. The one failing check is the contract comparison (finding A).
No application code was changed.

### Bug record: finding A, voice style is never shown

- **Backend contract:** `VoicePresetOut` has `id`, `name`, `gender`, `style`, `languages`,
  `sample_languages` (`backend/app/voice_presets/schemas.py:15`, filled at
  `backend/app/jobs/routes.py:210`). Confirmed in the generated OpenAPI document.
- **Frontend contract on disk:** `frontend/src/api/openapi.json` lists `gender`, `id`,
  `languages`, `name`, `sample_languages`. No `style`.
- **What the frontend reads:** `description`, `characteristics` or `tags`, `sample_url` or
  `sample_urls` (`frontend/src/features/create/voice/voiceCatalog.ts:54-56`), rendered at
  `PresetCatalog.tsx:153-156`. The backend sends none of these, and the frontend never reads
  `style`.
- **Observed in a browser:** with the real config response, the Zubenelgenubi card did not
  contain its style word "Casual" (`styleShown: false`).
- **Effect:** every card shows only the name. Selection, the request and generation are not
  affected.
- **Not fixed** in this verification. The two sides need to agree on one field set, and the
  frontend types need regenerating.

### Proposed smallest fix for finding A (not applied; needs approval)

Frontend only; the backend contract stays as merged.

| File | Change |
| --- | --- |
| `frontend/src/api/openapi.json`, `frontend/src/api/schema.d.ts` | Regenerate with `npm run gen:api`, so the stored contract gains `style`. Generated files; no hand edits |
| `frontend/src/features/create/voice/voiceCatalog.ts` | In `normalizeVoiceCatalog`, when the API gives no `characteristics` or `tags`, use the preset's non-empty `style` as the single characteristic. About three lines |
| `frontend/src/features/create/voice/VoicePicker.test.tsx` | One new test: a preset with `style: "Casual"` shows "Casual" on its card; a preset with an empty style shows none. Existing tests keep passing because the fallback applies only when no characteristics are given |
| `frontend/e2e/voice-helpers.ts` | Add the optional `style` field to the mock catalogue type (type only) |

Tests to run after the fix: `npm run check`, `scripts/verify-local-voice-flow.ps1` (the
contract step should turn PASS and the browser check should report the style as shown), and the
backend contract tests once a database is available. `PresetCatalog.tsx` needs no change: it
already renders characteristics as tags.

Alternative considered: have the backend send `description` and `characteristics`. That changes
a merged backend contract and its tests, so it is the larger change.

## 12. Files inspected

- Rules: `CLAUDE.md`, `backend/CLAUDE.md`, `frontend/CLAUDE.md`, `frontend/e2e/README.md`.
- Backend: `app/core/config.py`, `app/providers.py`, `app/jobs/routes.py`, `app/jobs/service.py`,
  `app/voice_presets/` (routes, service, schemas, make_samples), `tests/conftest.py`,
  `tests/test_m56_*.py`.
- Frontend: `src/features/create/voice/` (`VoicePicker.tsx`, `PresetCatalog.tsx`,
  `voiceCatalog.ts`, `types.ts`, `useSamplePlayer.ts`, `VoicePicker.test.tsx`),
  `src/features/create/JobForm.test.tsx`, `src/api/client.ts`, `src/api/openapi.json`,
  `e2e/global-setup.ts`, `e2e/scripts/e2e-backend.sh`.
- Not opened: `backend/.env`.

## 13. Tests not executed and why

| Test | Status | Reason |
| --- | --- | --- |
| Full backend suite, including `test_m56_jobs.py`, `test_m56_samples.py`, `test_m56_preset_jobs.py` (32 job cases) and the migration tests | BLOCKED | Blocker 1 |
| Backend start-up, `/healthz`, `/api/v1/config`, sample route over HTTP | BLOCKED | Blocker 1 |
| Playwright layout and voice flows | BLOCKED | Blockers 1 and 2 |
| `scripts/verify_voice_runtime.py` (real jobs through the running mock backend, pitch of the returned audio checked per voice) | BLOCKED | Blocker 1. The script has never been executed, so it may need fixes on first run |
| Browser playback of samples | NOT VERIFIED | Blocker 3 |
| Any live fal.ai or Razorpay call | NOT RUN | Forbidden without owner approval |

## 14. Final overall status

| Area | Status |
| --- | --- |
| Git and merge | PASS |
| Frontend lint, types, 673 unit tests, build | PASS |
| Backend lint, format, types, 83 database-free tests | PASS |
| Voice catalogue (30 voices: 14 female, 16 male) | MOCK-VERIFIED, in code and in a real browser |
| Browser voice selection (mocked API) | MOCK-VERIFIED |
| Selected voice to provider mapping, including the job service code with a stub store | MOCK-VERIFIED, link by link |
| Returned audio handled by the frontend | MOCK-VERIFIED with a stand-in clip |
| API contract comparison (voice `style` field) | FAIL (finding A) |
| Actual backend job generation (create, charge, store, generate in one running system) | BLOCKED until safely tested against `frameforge_test` |
| Backend database tests, backend start-up, existing Playwright suite | BLOCKED |
| Real voice samples | NOT AVAILABLE (0 of 90 clips exist) |
| Paid sample generation | NOT APPROVED (owner decision; not requested or run) |
| Sample playback in a browser | NOT VERIFIED |
| **Script totals** | **22 PASS, 1 FAIL, 5 BLOCKED** |
| **Overall** | **FAIL on the contract check; BLOCKED on everything that needs a database** |

The table above is the state of `development` at `79fbf57`.

## 15. After the style-field fix (branch `fix/voice-style-field`, not committed)

The owner approved the proposed fix for finding A. It was applied on a new local branch cut
from `development`; nothing is committed, pushed or merged, so `development` itself still has
the mismatch.

| File changed | Change |
| --- | --- |
| `frontend/src/api/openapi.json`, `frontend/src/api/schema.d.ts` | Regenerated with `npm run gen:api`; the only difference is the `style` field (5 lines each) |
| `frontend/src/features/create/voice/voiceCatalog.ts` | A preset's non-empty `style` becomes its single characteristic when no `characteristics` or `tags` are given |
| `frontend/src/features/create/voice/VoicePicker.test.tsx` | One new test for the style word; existing fixtures given `style: ''` |
| `frontend/src/features/create/JobForm.test.tsx` | Two fixtures given `style: ''` |
| `frontend/e2e/voice-helpers.ts` | Optional `style` added to the helper type |

The fixture edits were not in the original estimate: the regenerated type makes `style` a
required field, so nine existing test fixtures needed it to pass the type check. No backend
file changed.

Script run on the fix branch (fifth run): 21 PASS, 2 FAIL, 5 BLOCKED.

| Check | Status | Evidence |
| --- | --- | --- |
| API contract comparison | PASS | "both sides list: gender, id, languages, name, sample_languages, style" |
| Style shown on the voice card in a browser | MOCK-VERIFIED | Headless Chromium, mocked API: `styleShown: true` for Zubenelgenubi ("Casual") |
| Frontend unit tests | PASS | 55 files, 674 tests (one more than before) |
| Voice tests alone | PASS | 68 tests |
| Lint, type check, production build | PASS | Exit 0 each |
| Backend lint, format, types, 83 database-free tests | PASS | Unchanged |
| `git:branch` and `git:tracked-files-clean` | FAIL | Expected here: the script checks for `development` with no modified tracked files, and this run was on the uncommitted fix branch (6 files modified). Not a product failure |
| Database steps (5) | BLOCKED | Unchanged |

Statuses that did not change with the fix: actual backend job generation BLOCKED; real voice
samples NOT AVAILABLE; paid sample generation NOT APPROVED.

## 16. Ownership and status by priority (2026-12-07)

From today one owner is responsible for frontend and backend verification and integration
together. The earlier split (Developer 1 backend, Developer 2 frontend) no longer applies; the
style-field fix above was made under that single ownership.

| # | Priority | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Review merged frontend and backend together | Done | Sections 2, 7, 9, 12; 19 files changed since `07ad216` |
| 2 | API contract between the layers | PASS on the fix branch; FAIL on `development` | Script step `contract:voice-preset-fields`; sections 11 and 15 |
| 3 | Style-field fix on `fix/voice-style-field` | Applied and verified; not committed | Section 15; 6 frontend files modified |
| 4 | Gender filters, voice cards, voice selection | MOCK-VERIFIED | Unit tests (68 voice tests) and headless Chromium: 14 female, 16 male, selection kept |
| 5 | Sample playback where samples exist | Nothing to play | 0 of 90 clips exist; all Play buttons correctly disabled |
| 6 | Selected voice id from frontend through backend to Gemini TTS | MOCK-VERIFIED link by link; not as one live request | Browser sent `voice_preset_id=zubenelgenubi`; validation accepted it; job service code passed `Zubenelgenubi` to the provider; fake fal client received it on `fal-ai/gemini-3.1-flash-tts` |
| 7 | Generated audio returned and played by the frontend | MOCK-VERIFIED with a stand-in clip; BLOCKED with backend-made audio | Section 9 |
| 8 | All safe mock tests | Done for everything that needs no database | 674 frontend tests; 83 backend voice tests; lint, types, build |
| 9 | Database blockers | Narrowed: see below | — |
| 10 | TTS cost comparison | Done | Section 10: same model, $0.05 per 1,000 characters, voice is not a price factor |

**Database blocker, narrowed.** Without logging in, PostgreSQL's own on-disk list of database
names (`data/global/1262`, read for the name only) contains `frameforge_test` and
`frameforge_db`, and does not contain `frameforge_e2e`. So a dedicated test database appears to
exist already. Two cautions: that file can still hold the name of a database that was dropped,
and the role list was deliberately not read, because that file also holds password hashes. What
is missing is therefore only a safe way to supply the test role's credential:
`FRAMEFORGE_TEST_DATABASE_URL` is not set anywhere, and no password was read, guessed or
changed. No database was contacted or modified.

## 17. Database-dependent verification (sixth run, branch `fix/voice-style-field`)

Later the same day the database blocker was resolved. This section supersedes the BLOCKED
entries above for everything except the existing Playwright suite.

### Why the earlier connection failed

`FATAL: password authentication failed for user "avatar"` was not a PostgreSQL outage.

- `backend/app/core/config.py` reads `DATABASE_URL` from the process environment only and,
  when it is absent, falls back to the Docker default (role `avatar`, database `avatar`).
- Nothing in the application or in `backend/migrations/env.py` loads `backend/.env`; Alembic
  takes its address from `Settings().database_url`, and `alembic.ini` sets none.
- So any command started without `DATABASE_URL` in its environment tried the Docker default,
  which does not exist on this machine. PostgreSQL 14 was running throughout.
- The script passes the address to its child processes by setting `DATABASE_URL` in its own
  process environment; it is never written to a file or a log.

### How the credential was supplied

One Windows credential dialog, opened by the script, with the password masked. It was held in
memory for that run only. Nothing was saved (`%LOCALAPPDATA%\frameforge` does not exist), no
password was reset, `pg_hba.conf` was not touched, and no log contains the address.

### Connection evidence

| Check | Result |
| --- | --- |
| `current_database()` | `frameforge_test` |
| `current_user` | `frameforge_test` |
| Server version | 14.24 |
| CONNECT privilege | yes |
| CREATE privilege (needed for per-test schemas) | yes |
| Host | 127.0.0.1:5432 |

The development database `frameforge_db` was never contacted.

### Results

| Step | Status | Evidence |
| --- | --- | --- |
| Alembic migrations on `frameforge_test` | PASS | Upgraded to `0017` |
| Full backend suite | FAIL | 997 passed, 4 failed, in 16 min 47 s; the four are analysed below |
| Backend start in mock mode | PASS | `/healthz` 200; `provider=mock`, `payments=mock`; 30 presets over HTTP |
| Frontend to backend through the dev-server proxy | PASS | `GET /api/v1/config` through port 5181 returned the 30 presets, each with `style` |
| Real jobs through the running system (`scripts/verify_voice_runtime.py`) | PASS | 5 of 5 jobs reached `audio_ready`; details below |
| Browser check with a mocked API | PASS | Unchanged |
| Existing Playwright suite | BLOCKED | Its set-up script still creates its database through Docker |

Script totals: 24 PASS, 3 FAIL, 1 BLOCKED. Two of the three FAILs are the script's own git
checks (it expects `development` with no modified files; this run was on the uncommitted fix
branch). The third is the backend suite.

### Selected voice through a real job (mock provider)

Each job was created over HTTP through the frontend proxy, charged, stored and generated by the
running backend. The mock provider answers each voice with its own tone, so the pitch of the
audio the job returned shows which voice reached the provider.

| Chosen id | Job created | Stored preset | Job status | Provider voice | Expected pitch | Measured pitch | Audio |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `kore` | 201 | `kore` | `audio_ready` | Kore | 1199 Hz | 1198.8 Hz | 200, `audio/wav` |
| `sulafat` | 201 | `sulafat` | `audio_ready` | Sulafat | 845 Hz | 844.8 Hz | 200, `audio/wav` |
| `puck` | 201 | `puck` | `audio_ready` | Puck | 1119 Hz | 1118.8 Hz | 200, `audio/wav` |
| `zubenelgenubi` | 201 | `zubenelgenubi` | `audio_ready` | Zubenelgenubi | 538 Hz | 537.8 Hz | 200, `audio/wav` |
| default voice | 201 | none | `audio_ready` | none | 220 Hz | 219.8 Hz | 200, `audio/wav` |

- Invalid ids `nobody` and `Kore` (wrong case): 422 `voice_not_available`, nothing charged.
- Credits: 1,000 granted, 950 left, which is five voices at 10 credits each.
- Sample route for `kore`: 404 `sample_not_found`, and the catalogue advertises no sample.

Status: **actual backend job generation is MOCK-VERIFIED** (mock provider, dedicated test
database). It is not verified against the real provider.

### The four failing backend tests

| Test | Cause | Kind |
| --- | --- | --- |
| `tests/test_m56_contract.py::test_shapes` | The test lists the exact fields of `VoicePresetOut` and does not include `style`, which the 30-voice change added. The test was not updated with that change and had never been run, because it needs PostgreSQL | **Real defect in the test suite**, introduced by PR #1 |
| `tests/test_api.py::test_core_does_not_import_from_feature_packages` | `UnicodeDecodeError`: the test reads source files with `read_text()` and no encoding, and Windows defaults to cp1252 | Windows environment |
| `tests/test_media.py::test_joined_file_is_readable` | Asserts POSIX file mode 0644; Windows reports 0666 | Windows environment |
| `tests/test_jobs.py::test_audio_duration_is_measured_from_wav_and_mp3` | "Could not measure the audio length" for an MP3 made by the local ffmpeg | Local ffmpeg build; not investigated further |

The three environment failures were not checked on Linux, where the project normally runs its
tests; calling them environment-only is a reading of the error messages, not a proof.
Nothing was changed to make any of the four pass.

### Test data left behind

The run created one throwaway account (`verify-<random>@example.com`), its five jobs and ledger
rows in the `public` schema of `frameforge_test`, and applied the migrations there. Per-test
schemas made by the suite were dropped by the suite. No other database was touched.

### Status after this run

| Item | Status |
| --- | --- |
| Database connection to `frameforge_test` | PASS |
| Backend database suite | FAIL: 997 passed, 4 failed (1 real, 3 Windows-related) |
| Actual backend job generation | MOCK-VERIFIED |
| Selected voice id from frontend proxy through backend to provider | MOCK-VERIFIED in one running system |
| Audio returned for a selected voice | MOCK-VERIFIED (backend-made mock audio, fetched over HTTP) |
| Browser playing backend-made audio | NOT VERIFIED (the browser check still uses a stand-in clip) |
| Browser voice selection | MOCK-VERIFIED |
| Existing Playwright suite | BLOCKED (Docker) |
| Real voice samples | NOT AVAILABLE |
| Paid sample generation | NOT APPROVED |
| Real fal.ai behaviour | NOT VERIFIED |

## 18. Contract test fix and the three other failures

### The stale contract test, fixed

`backend/tests/test_m56_contract.py::test_shapes` now expects `style` in `VoicePresetOut`, and
checks more than before: `style` is a string with default `""`, the required fields are
exactly `id`, `name`, `gender`, `languages`, `sample_languages`, and `gender` is limited to
`female` and `male`. No assertion was removed. The test needs no database; it was simply never
in the database-free subset. No application code or migration was changed.

### The three other failures, each reproduced without a database

| Test | Evidence | Conclusion |
| --- | --- | --- |
| `test_api.py::test_core_does_not_import_from_feature_packages` | Fails as run; passes with `PYTHONUTF8=1`. The test calls `source.read_text()` with no encoding (`tests/test_api.py:254`); this machine's default is cp1252. `app/core/config.py` and `app/core/mail_templates.py` are valid UTF-8 but not readable as cp1252, and the failing byte position (14942) is in `config.py`. The same file at the pre-voice commit `07ad216` already had such bytes | Test-only, Windows-only, and older than the voice work. The application itself is unaffected |
| `test_media.py::test_joined_file_is_readable` | The test asserts file mode 0644. On this machine `os.chmod(path, 0o644)` followed by `os.stat` reads 0666 | Test-only: Windows has no POSIX file modes. `app/media/joining.py:277` and `:314` do call `chmod`, which is simply ineffective on Windows |
| `test_jobs.py::test_audio_duration_is_measured_from_wav_and_mp3` | `ffprobe` measures the same MP3 correctly from a normal file (3.000000). `audio_duration_seconds` (`app/providers.py:83-94`) writes the audio to a `NamedTemporaryFile` and runs `ffprobe` on it while Python still holds it open; on Windows that gives "Permission denied", reproduced directly. After the file is closed `ffprobe` reads it | **A real application limitation on Windows, not only a test problem.** On a Windows host the backend cannot measure any non-WAV audio, so a provider voice returned as MP3 would fail with "Could not measure the audio length". WAV audio is unaffected. Not seen on Linux, where the documented deployment runs; not fixed here |

None of the three is caused by the voice catalogue or the style fix.

### Reruns against `frameforge_test` after the test fix (eighth run)

Credential entered once more in the Windows dialog, memory only; nothing saved. Connection
check as before: `current_database=frameforge_test`, `current_user=frameforge_test`, server
14.24, CONNECT and CREATE both yes.

| Run | Command (from `backend/`) | Result |
| --- | --- | --- |
| Contract file | `uv run pytest tests/test_m56_contract.py -q` | 9 passed, 0 failed |
| Voice tests | `uv run pytest tests/test_m56_contract.py tests/test_m56_jobs.py tests/test_m56_preset_jobs.py tests/test_m56_provider.py tests/test_m56_samples.py tests/test_m56_settings.py tests/test_m57_provider.py -q` | 180 passed, 0 failed, in 2 min 26 s |
| Full backend suite | `uv run pytest -q` | **998 passed, 3 failed**, in 16 min 15 s |

The three failures are the ones analysed above (`test_core_does_not_import_from_feature_packages`,
`test_joined_file_is_readable`, `test_audio_duration_is_measured_from_wav_and_mp3`). Compared
with the sixth run (997 passed, 4 failed), the only change is `test_shapes`, which now passes.

A seventh run in between tested nothing: the three test groups were passed to the script as one
argument, pytest rejected it as a usage error, and the script stopped. That was a mistake in
how the script was called, corrected before the eighth run.

| Item | Status |
| --- | --- |
| Stale contract test | PASS |
| Voice-related backend tests on PostgreSQL | PASS (180 of 180), including the 32 preset job cases and the 90-clip sample tests |
| Full backend suite on this Windows machine | FAIL: 998 passed, 3 failed, none related to voices |
| MP3 length measurement on a Windows host | FAIL as an application behaviour (`app/providers.py:83-94`); open for a decision |

## 19. MP3 length measurement fixed (ninth run)

The owner approved a fix. `audio_duration_seconds` in `backend/app/providers.py` now closes its
temporary file before `ffprobe` opens it and deletes it afterwards (in a `finally`), instead of
handing `ffprobe` a file Python still holds open. Behaviour on Linux is unchanged; no other
application code, test or migration was touched.

| Check | Status | Evidence |
| --- | --- | --- |
| Before the fix, on this machine | FAIL | WAV measured 3.0 s; MP3 raised "Could not measure the audio length" |
| After the fix, direct call | PASS | WAV 3.0 s; MP3 3.0 s; non-audio bytes still refused; 0 temporary files left behind |
| Ruff check, Ruff format, mypy | PASS | "All checks passed!"; "no issues found in 80 source files" |
| `uv run pytest tests/test_jobs.py -q` on `frameforge_test` | PASS | 33 passed, 0 failed |
| Full backend suite on `frameforge_test` | FAIL | **999 passed, 2 failed**, in 17 min 2 s |

The two remaining failures are the test-only Windows cases from section 18:
`test_core_does_not_import_from_feature_packages` (source read without an encoding) and
`test_joined_file_is_readable` (POSIX file mode). Neither reflects an application defect.

Backend suite history on `frameforge_test`: 997 passed / 4 failed, then 998 / 3 after the
contract test fix, now 999 / 2.

Not verified: the fix on Linux (reasoned from the code, not run there), and a real MP3 voice
from the provider (no paid call was made).

Uncommitted changes on `fix/voice-style-field`: six frontend files, `backend/tests/test_m56_contract.py`
and `backend/app/providers.py`.

## 20. The two Windows-only test failures, made cross-platform

Both fixes are test-only. Neither test needs a database, so no credential was requested.

| Test | Change | Assertions kept? |
| --- | --- | --- |
| `tests/test_api.py::test_core_does_not_import_from_feature_packages` | `source.read_text()` became `source.read_text(encoding="utf-8")` | Unchanged on every platform. Python source is UTF-8; the test no longer depends on the machine's locale |
| `tests/test_media.py::test_joined_file_is_readable` | On POSIX it still asserts mode 0644 exactly. On Windows, which has no POSIX permission bits, it asserts what Windows reports for a normal writable file (0666) and that the file is readable and writable | Unchanged on POSIX. On Windows the 0644 check cannot hold by design, so a platform-appropriate check replaces it there only |

| Check | Status | Evidence |
| --- | --- | --- |
| The two tests | PASS | `uv run pytest "tests/test_api.py::test_core_does_not_import_from_feature_packages" tests/test_media.py::test_joined_file_is_readable -q`: 2 passed |
| All of `tests/test_media.py` | PASS | 24 passed |
| Ruff check and format on both files | PASS | "All checks passed!"; "2 files already formatted" |
| Full backend suite after these two fixes | NOT RUN | It needs the test database and another credential entry. Expected 1,001 passed and 0 failed, from the ninth run (999 passed, 2 failed) plus these two; that is an expectation, not a result |
| The same two tests on Linux | NOT VERIFIED | Not run there. The POSIX branch is the original assertion |

No application code changed in this step.

Uncommitted tracked changes now (10 files): `backend/app/providers.py`,
`backend/tests/test_api.py`, `backend/tests/test_m56_contract.py`, `backend/tests/test_media.py`,
and the six frontend style-fix files. Nothing is staged, committed, pushed or merged; `HEAD`
is still `79fbf57`.

## 21. Final full run after all fixes (tenth run, 2026-12-07)

Branch `fix/voice-style-field`, `HEAD` `79fbf57`, 10 tracked files modified, nothing staged.
Database target confirmed before any test ran: `current_database=frameforge_test`,
`current_user=frameforge_test`, server 14.24, CONNECT and CREATE both yes, host 127.0.0.1.
Credential entered in the Windows dialog and held in memory only.

| Check | Command | Result | Status |
| --- | --- | --- | --- |
| Full backend suite | `uv run pytest -q` (from `backend/`, on `frameforge_test`) | **1,001 passed, 0 failed**, in 17 min 9 s | PASS |
| Ruff check | `uv run ruff check .` | "All checks passed!" | PASS |
| Ruff format | `uv run ruff format --check .` | "136 files already formatted" | PASS |
| Mypy | `uv run mypy` | "no issues found in 80 source files" | PASS |
| Frontend check | `npm run check` (lint, type check, unit tests) | Exit 0; 55 test files, **674 passed, 0 failed** | PASS |

No test was skipped, deselected or weakened for this run. Backend suite history today on
`frameforge_test`: 997 / 4 failed, 998 / 3, 999 / 2, now 1,001 / 0.

What this does and does not show:

- All automated frontend and backend checks pass on this Windows machine with the mock
  provider, mock payments and the dedicated test database.
- Not run in this final pass: the verification script's start-up, runtime and browser steps
  (last run in section 17, before the two provider and test fixes), and the production build.
- Still BLOCKED: the existing Playwright suite (its set-up needs Docker).
- Still NOT AVAILABLE / NOT APPROVED: real voice samples; paid sample generation.
- Still NOT VERIFIED: anything against real fal.ai or Razorpay, and these changes on Linux.

## 22. Post-fix smoke verification (eleventh run, 2026-12-07)

Branch `fix/voice-style-field`, all 10 modified files in place. Run with
`-PromptDatabaseCredential -SkipBackendSuite`: one Windows credential dialog, memory only;
database confirmed as `frameforge_test` (role `frameforge_test`, server 14.24, CONNECT and
CREATE yes). The full backend suite was deliberately not rerun (it passed in section 21).
Script totals: 24 PASS, 2 FAIL, 1 BLOCKED, 1 NOT RUN. The two FAILs are the script's git checks
for `development` with no modified files, expected on this uncommitted branch.

| # | Item | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Frontend production build | PASS | `npm run build`: "built in 4.16s" |
| 2 | Backend in mock mode | PASS | `/healthz` 200; `provider=mock`, `payments=mock`; 30 presets over HTTP |
| 3 | Frontend and API proxy | PASS | Dev server 200 on port 5181; `GET /api/v1/config` through it returned 30 presets, each with `style` |
| 4 | Selected-voice runtime flow | PASS | 5 of 5 jobs reached `audio_ready`; table below |
| 5 | Mock audio reaching the review player | Partly: see note | Backend-made audio fetched through the frontend proxy: 200, `audio/wav`, correct pitch. Review player in a browser loaded a clip (duration 1 s), but that clip was the test's stand-in |
| 6 | MP3 duration through the mock flow | Not applicable to the mock flow | The mock provider returns WAV, so the MP3 path is not exercised by a mock job. It is covered by `tests/test_jobs.py::test_audio_duration_is_measured_from_wav_and_mp3` (passing in the 1,001-test run) and the direct call in section 19 (MP3 3.0 s) |
| 7 | Browser voice-selection check | PASS | Headless Chromium, mocked API: 14 female and 16 male cards; style word shown (`styleShown: true`); sent `voice_kind=preset`, `voice_preset_id=zubenelgenubi`; review screen reached |
| — | API contract comparison | PASS | "both sides list: gender, id, languages, name, sample_languages, style" |
| — | Existing Playwright suite | BLOCKED | Needs Docker |

Runtime flow, real jobs through the running mock backend:

| Chosen id | Gender | Provider voice | Job status | Expected pitch | Measured pitch | Audio |
| --- | --- | --- | --- | --- | --- | --- |
| `kore` | female | Kore | `audio_ready` | 1199 Hz | 1198.8 Hz | 200, `audio/wav` |
| `sulafat` | female | Sulafat | `audio_ready` | 845 Hz | 844.8 Hz | 200, `audio/wav` |
| `puck` | male | Puck | `audio_ready` | 1119 Hz | 1118.8 Hz | 200, `audio/wav` |
| `zubenelgenubi` | male | Zubenelgenubi | `audio_ready` | 538 Hz | 537.8 Hz | 200, `audio/wav` |
| default voice | — | none | `audio_ready` | 220 Hz | 219.8 Hz | 200, `audio/wav` |

Invalid ids `nobody` and `Kore` were refused with 422 `voice_not_available`; 950 of 1,000
credits remained.

**Note on item 5.** No single test yet plays backend-made audio inside a browser. The two
halves are each verified: the backend's audio arrives through the frontend's proxy, and the
review player loads and reads an audio clip. Joining them needs a browser run against the live
mock backend, which the existing Playwright suite would do but cannot here (Docker).

**Later the same day: login page showed "Request failed (502)".** Root cause: the frontend dev
server was running on port 5173 but no backend was listening on port 8000, so the Vite proxy
(target `http://127.0.0.1:8000`, correct) had nothing to forward to. The login route
`POST /api/v1/auth/login` exists. Fix: backend started in mock mode on `frameforge_test`
(script option `-StartServers`) and left running. Evidence: `/healthz` 200; config through the
proxy shows mock provider, mock payments, 30 presets; login API through the proxy 200 for the
local test account and 401 for a wrong password; browser login reached Home. No application
file changed.

**Integrated browser check against the running frontend and mock backend (same day).** Real
browser, real backend on `frameforge_test`, logged in as the local test account; no API mocked.

| # | Item | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Log in | PASS | Landed on Home |
| 2 | Open the creation workflow | PASS | `/create`, "Mock mode" pill shown |
| 3 | Female and Male filters | PASS | Female shows 14 cards, Male shows 16 |
| 4 | All 30 cards with style labels | PASS | Every card shows its name and style, for example "Kore Firm", "Sulafat Warm", "Puck Upbeat", "Zubenelgenubi Casual"; all 30 match the backend catalogue |
| 5 | Select female and male voices | PASS | Sulafat selected under Female; Zubenelgenubi selected under Male; switching gender clears the previous choice |
| 6 | Selection kept through the form | PASS | Zubenelgenubi still selected after the photo, script and consent were filled in |
| 7 | Script and safe test image | PASS | A plain generated 480×640 PNG and a short script were accepted by the form |
| — | Sample buttons | As expected | All 30 "Play sample" buttons disabled; no clips exist |
| 8 | Frontend sends the selected voice id | BLOCKED for this account | The "Make my voice · 10 credits" button is disabled, so no request is sent |
| 9 | Mock generation and backend audio in the review player | BLOCKED for this account | Same blocker |

**Exact blocker for items 8 and 9.** The page shows "Confirm your email to make videos". The
local test account's email is unconfirmed, so the submit button stays disabled (the account
also has 0 credits, and a voice costs 10). Email verification was not bypassed and no credits
were granted. Item 8 is already MOCK-VERIFIED by other means (mocked-API browser check and the
runtime flow); item 9 remains NOT VERIFIED in a real browser. To unblock, the account needs
its email confirmed through the normal link (printed in the backend log in development) and
test credits, both of which are owner decisions for this account.

**Unblocked browser generation test (same day, owner-authorised).**

Correction to the blocker above: the submit button was disabled in that run because the consent
box had not actually been ticked by the test script, not only because of the unconfirmed email.
The page did show "Confirm your email to make videos", and the server would have refused the
job, but the stated cause of the disabled button was incomplete.

| Step | Status | Evidence |
| --- | --- | --- |
| Safety | PASS | Config through the proxy: `provider=mock`, `payments=mock`; database confirmed as `frameforge_test` on 127.0.0.1 before the grant |
| Email confirmation | PASS | The one confirmation link in the backend's development log was for `localtest@example.com` and pointed to `http://localhost:5173/verify-email`. It was submitted to the app's own `POST /api/v1/auth/verify-email`: 204. No field was edited in the database; the token was not printed |
| Test credits | PASS | Official development-only command `python -m app.wallet.cli grant localtest@example.com 10` (it refuses outside `AVATAR_ENV=development`): "Granted 10 credits. Balance: 10, available: 10." Wallet API then showed 10 |
| Female then male voice | PASS | Sulafat selected under Female, then Zubenelgenubi under Male |
| Script, image, consent, submit | PASS | One request: `POST /api/v1/jobs` answered 201 |
| Voice id sent by the real frontend | PASS | Request body: `voice_kind=preset`, `voice_preset_id=zubenelgenubi`; the job stored the same id and shows voice name "Zubenelgenubi" |
| Voice reached the mock provider | MOCK-VERIFIED | The audio the review player loaded has pitch 537.9 Hz; the mock provider's tone for "Zubenelgenubi" is 538 Hz |
| Backend audio in the browser review player | MOCK-VERIFIED | "Listen to the voice" screen; the player's source is `/api/v1/jobs/<job>/audio` from the running backend, 106,710 bytes, duration 3.33 s |
| Playing the audio | Partly | `play()` was accepted and the player was not paused, but its position had not advanced after 1.2 s in the hidden browser pane (muted). Audible playback was not confirmed by a person |
| Job status | PASS | `audio_ready`, 3.33 s, video price 67 credits (not approved, so not held) |
| Credit deduction | PASS | Wallet 10 before, 0 after: one voice at 10 credits; nothing reserved |

Remaining limitations: one voice and one job were generated in the browser (the other voices
are covered by the runtime check); the video step was not run (it needs a banner and 67 more
credits); playback was not heard by a person; everything is on the mock provider.

**Browser audio playback and paid-sample gate (latest, same day).**

| Item | Status | Evidence |
| --- | --- | --- |
| Mock audio played in the browser review player | PASS | Existing mock job's review screen: source `/api/v1/jobs/<job>/audio`, HTTP 200, `audio/wav`, not muted, volume 1, position advanced to 1.46 s after 2 s, duration 3.33 s, no media error. Not confirmed by ear |
| Real voice samples | NOT VERIFIED | 0 of 90 exist. Estimate: 90 requests, 5,010 characters, about $0.25 at $0.05 per 1,000 characters |
| Paid sample generation | NOT APPROVED | The owner answered "Not now" on 2026-12-07. The fal.ai key is also not available to engineering |
| Real fal.ai voice generation | NOT VERIFIED | No paid call made |

Pricing summary for sharing: `docs/verification/SHRUTI_TTS_PRICING_SUMMARY.md`.

No new defect was found. No application code was changed in this step; the only edit was a
`-SkipBackendSuite` option in the verification script. Both servers were stopped by the script.
Nothing is staged, committed, pushed or merged.

---

## Addendum — 2026-12-07 Final Integration, Playback Controls & Mock Runtime Verification

### 1. User Story & Scope Updates (`docs/FRAMEFORGE_PROJECT_SCOPE_AND_USER_STORIES_DRAFT.md`)
- Kept **US-017** (30-voice catalogue fetch, names/gender/style, backward-compatible IDs, selection persistence) and **US-018** (per-voice language samples, play/pause/replay controls, missing-sample handling, zero-charge guarantee) with extended verification criteria (no duplicate stories created).
- Added **US-037** (Validate Merged Frontend and Backend Locally), **US-038** (Generate Audio Using the Selected Voice), and **US-039** (Compare TTS-10 and TTS-30 Model Costs; see `docs/verification/SHRUTI_TTS_PRICING_SUMMARY.md`).
- Kept **US-020** (Voice Cloning / Custom Voice Generation) explicitly excluded under **Out of Scope (Current Release) / Future Work** (`39` total user stories).

### 2. Sample Playback Control Implementation & Regression Fix
- Implemented persistent `pause`, `resume`, `replay`, and `stop` controls without re-fetching blobs in `frontend/src/features/create/voice/useSamplePlayer.ts`, wired into `PresetCatalog.tsx`, `PresetCatalog.module.css`, and `VoicePicker.tsx`.
- Fixed an async token race between `pause()` and `startElement()` (`replay`/`resume`) so clicking `Pause` while `el.play()` is starting keeps `paused` state rather than hitting an interrupted `AbortError` -> `error` transition.
- Added unit/component test coverage in `frontend/src/features/create/voice/VoicePicker.test.tsx` (`R-90 supports play, pause, resume, replay, and stop controls without re-fetching` and the pause-during-replay race test) and updated `frontend/e2e/tests/voice-flows.spec.ts`.
- Expanded `scripts/verify_voice_catalogue.py`, `scripts/verify_voice_runtime.py`, `scripts/verify-voice-browser.mjs`, and `backend/tests/test_m56_preset_jobs.py` (`test_all_ninety_preset_language_combinations_and_unsupported_language`) to cover all `90` `(30 presets × 3 languages)` combinations plus unsupported voice/language refusals (`Tamil`, `nobody`, `Kore`, empty string).

### 3. Latest Post-Edit Verification Results (`2026-12-07`)

| Check | Outcome | Observed Result |
| --- | --- | --- |
| Live backend health & DB connectivity (`GET http://127.0.0.1:8000/healthz`) | **PASS** | `{"status":"ok"}` (executes `SELECT 1` against local PostgreSQL) |
| Live config & 30-voice catalogue (`GET http://localhost:5173/api/v1/config`) | **PASS (MOCK)** | `provider=mock`, `payments=mock`, `presets=30` (`14` female, `16` male), `all_3_samples=True`, `all_styles=True` |
| Mock sample generation (`python -m app.voice_presets.make_samples`, `AVATAR_PROVIDER=mock`) | **PASS (MOCK)** | `90` WAV files on disk under `backend/data/voice-samples/` (`30` voices × `3` languages); re-run skipped all `90` cleanly; `$0.00` spent |
| Catalogue & 90-pair service verification (`scripts/verify_voice_catalogue.py` w/ `AVATAR_DATA_DIR=backend/data`) | **PASS (MOCK)** | `voices=30 female=14 male=16 with_sample_file=30 mapping_rows=8 problems=0`; `nobody` and unsupported `Tamil` rejected with `ProviderError` without fallback |
| Live HTTP `/api/v1/voice-presets/{id}/sample` check (earlier run across all 90 clips, unchanged backend) | **PASS (MOCK)** | `HTTP_SAMPLES_OK checked=90 wallet_before=0 wallet_after=0`; `404 voice_not_available` for `nobody` and `kore?language=Tamil`; wallet remained `0` |
| Backend static checks (`uv run ruff check .`, `ruff format --check .`, `mypy`) | **PASS** | `All checks passed!`, `136 files already formatted`, `Success: no issues found in 80 source files` |
| Backend no-DB `pytest` subset (`112` selected, `1` migration test deselected) | **PASS** | `111 passed, 1 deselected, 1 warning in 16.93s` |
| Frontend lint (`npm run lint`) | **PASS** | `0` errors (`6` pre-existing warnings), `177` files |
| Frontend typecheck + build (`npm run build`: `tsc -b && vite build`) | **PASS** | Exit `0`, `292 modules transformed`, built in `578ms` |
| Frontend unit/component suite (`npx vitest run --maxWorkers=2`) | **PASS** | `Test Files 55 passed (55)`, `Tests 676 passed (676)` in `143.39s` *(unconstrained default worker pool timed out earlier on Windows; `--maxWorkers=2` ran full suite)* |
| Headless Chromium E2E script (`node scripts/verify-voice-browser.mjs http://localhost:5173 ...`) | **PASS (MOCK)** | `female=14 male=16 playDisabled=0/16 sent=zubenelgenubi review=true audio=1 problems=0` (`styleShown: true`, `sampleControlsVerified: true`, `selectedChecked: true`, `stillSelectedAfterTyping: true`, `audio.readyState: 4`) |
| Live browser verification (`http://localhost:5173`, `BROWSER_HOST_FACTS` verified, screenshot `final_step_53.png`) | **PASS (MOCK)** | Signup `201`, `Mock mode` pill, `Female (14)` + `Male (16)` style pills, English `zubenelgenubi` (`117376` B `audio/wav`) & Hindi `kore` sample playback (`Play`/`Pause`/`Resume`/`Replay`/`Stop`), `390x844` zero horizontal overflow, `0` console errors, `0` unexpected `>=400` responses, wallet unchanged at `0` credits |
| PostgreSQL-backed `pytest` suite (`test_all_ninety_preset_language_combinations_and_unsupported_language`, `test_migration_adds_and_removes_the_voice_columns`, full DB suite) & `verify_voice_runtime.py` | **BLOCKED** | `FRAMEFORGE_TEST_DATABASE_URL` / `DATABASE_URL` not configured in shell environment (`backend/.env` restricted); requires owner credential setup or `scripts/verify-local-voice-flow.ps1 -PromptDatabaseCredential` |
| Live `fal.ai` TTS generation & 90 real sample clips | **NOT VERIFIED / BLOCKED** | Awaits explicit owner Gate C approval (`~$0.25` estimated for 90 clips; see `docs/verification/SHRUTI_TTS_PRICING_SUMMARY.md`) |

---

## Addendum — 2026-12-07 Voice Selection UI Redesign Verification

Redesigned `Choose a ready-made voice` in `frontend/src/features/create/voice/` (`types.ts`, `voiceCatalog.ts`, `VoicePicker.tsx`, `PresetCatalog.tsx`, `PresetCatalog.module.css`) from tall cards to compact horizontal rows inside a bounded scrollable list (`max-height: 320px`), with `Female (14)` / `Male (16)` segmented gender tabs, name/style search, empty search state + `Clear search`, and filter-persistent selection (`Selected voice: <Name> · <Style> · <Gender>`). Backend, database, migrations, and provider code were not changed.

| Check | Outcome | Observed Result |
| --- | --- | --- |
| Frontend check (`npm run check -- --maxWorkers=2`) | **PASS** | `npm run lint`: `0` errors (`6` pre-existing warnings, `177` files); `tsc -b`: exit `0`; `vitest run --maxWorkers=2`: `Test Files 55 passed (55)`, `Tests 678 passed (678)` in `142.82s` *(unconstrained `vitest run` without `--maxWorkers=2` timed out starting Vitest worker forks on Windows in an earlier run)* |
| Frontend production build (`npm run build`) | **PASS** | `tsc -b && vite build` exited `0`, `292` modules transformed in `626ms` |
| Playwright browser script (`node scripts/verify-voice-browser.mjs http://localhost:5173 ...`) | **PASS (MOCK)** | `female=14 male=16 playDisabled=0/16 sent=zubenelgenubi review=true audio=1 problems=0` (`styleShown: true`, `sampleControlsVerified: true`, `selectedChecked: true`, `stillSelectedAfterTyping: true`, `unexpected: []`) |
| Interactive live browser check (`http://localhost:5173`, `BROWSER_HOST_FACTS` verified, screenshot `final_step_89.png`) | **PASS (MOCK)** | `Female (14)` & `Male (16)` compact horizontal rows with styles; `max-height: 320px` internal scrolling (`scrollHeight` ~`738.4px`); selection persistence (`Kore` preserved across `Male (16)` switch & search); search by style (`Warm`) & name (`zub`); empty state (`No matching voices` + `Clear search`); `Zubenelgenubi` sample controls (`Play`/`Pause`/`Resume`/`Replay`/`Stop`); zero horizontal overflow & `>=44px` controls at `1280x900`, `390x844`, and `320x640`; `0` console errors; `0` unexpected `>=400` responses; wallet `0 credits` |


