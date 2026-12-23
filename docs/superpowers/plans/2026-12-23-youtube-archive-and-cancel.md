# YouTube: Archive and Cancel instead of Delete — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A customer can no longer delete a YouTube video. A finished video is archived, and can be restored. A queued video is cancelled, and its credits are returned. Nothing is ever deleted.

**Architecture:** Migration 0025 adds `youtube_jobs.archived_at` and a `cancelled` status. Three POST routes (`archive`, `restore`, `cancel`) replace `DELETE /youtube/jobs/{id}`, and the delete code path is removed. The single job list carries `archived_at`; the page splits it into the main list and an "Archived (N)" section.

**Tech Stack:** FastAPI, SQLAlchemy 2.1 Core, Alembic, PostgreSQL 17, pytest; React 19, TanStack Query 5, Vitest.

**Spec:** The design the owner approved in chat on 2026-12-23 is recorded as decision D-105 in `docs/DECISIONS.md` (Task 4).
- Sir: archive, never delete.
- A queued video shows Cancel: credits back, the card says Cancelled.
- A finished or failed video shows Archive, with no confirm step.
- Archived videos go into an "Archived (N)" section, each with Restore.
- An archived video still plays and downloads.
- The delete route is removed.

## Global Constraints

- Database changes go through Alembic only; never edit an applied migration (0024 is applied).
- Only `app/wallet/ledger.py` moves credits. The cancel's status change and `ledger.youtube_release` commit in one transaction. The status change is compare-and-set on `status = 'queued'`, and acts only if one row changed.
- Every query filters by the logged-in user. Another user's job returns 404 `job_not_found`.
- Errors are `{detail, code}` in plain words.
- Frontend:
  - Use only shared components and tokens.
  - Native controls, at least 44 px tall.
  - Tests use `.not.toBeNull()`, never jest-dom.
- After the route change, run `npm run gen:api` and commit `openapi.json` and `schema.d.ts`.

## Review Focus

1. **Cancel races the worker's claim.**
   - Cancel locks the row and changes it only while it is still `queued`.
   - If the worker claimed it first, cancel answers 409 `job_not_queued` and no credits move.
   - Test: `test_cancel_after_claim_is_refused_and_moves_no_credits`.
2. **Cancel pressed twice.**
   - The second press answers 200 with the cancelled job, and releases nothing more.
   - Test: `test_cancel_twice_releases_once`.
3. **Archiving a video that is still being made.**
   - Queued, planning, rendering and the like give 409 `job_not_finished`.
   - Test: `test_archive_refuses_unfinished_jobs`.
4. **Archive or restore pressed twice.**
   - Each is idempotent and answers 200.
   - Test: `test_archive_and_restore_are_idempotent_and_keep_everything`.
5. **Another user's job.**
   - Archive, restore and cancel all answer 404.
   - Test: `test_other_users_job_is_not_found`.

---

### Task 1: Migration 0025 and the store

**Files:**
- Create: `backend/migrations/versions/0025_youtube_archive_and_cancel.py`
- Modify: `backend/app/youtube/models.py`, `backend/app/youtube/db.py`
- Test: `backend/tests/test_youtube_archive.py` (new)

**Interfaces:**
- Produces in `db.py`:
  - `CANCELLED = "cancelled"`
  - `FINISHED_STATUSES = (COMPLETED, FAILED, CANCELLED)`
  - `YouTubeJobStore.set_archived(job_id: str, user_id: str, archived: bool) -> dict | None`
    - None means not found.
    - Raises `YouTubeJobConflict` when the status is not finished.
    - Sets `archived_at = now()` only if it is null; clears it on restore.
  - `YouTubeJobStore.cancel_owned(job_id: str, user_id: str, *, release_step: LedgerStep) -> dict | None`
    - Takes `FOR UPDATE`.
    - Already `cancelled` → return the row unchanged.
    - Not `queued` → raise `YouTubeJobConflict`.
    - Otherwise sets `status='cancelled'` and `error=None`, and calls `release_step(conn)` in the same transaction.
  - `delete_owned` is removed.

- [ ] **Step 1: Write the migration test.**
  - `test_archive_migration_adds_column_and_cancelled_status(empty_schema, admin_engine)`: upgrade to head.
    - `archived_at` exists and is nullable.
    - Inserting `status='cancelled'` succeeds.
    - Downgrade to 0024 turns the `cancelled` rows into `failed`, then drops the column.
  - Follow the pattern of `test_progress_migration_adds_and_drops_the_column` in `test_youtube_progress.py`.
- [ ] **Step 2: Run it.** Expected: FAIL, revision 0025 is missing.
- [ ] **Step 3: Write migration 0025** (down_revision "0024").
  - Upgrade:
    - Add `archived_at DateTime(timezone=True)`, nullable.
    - Drop and recreate `ck_youtube_jobs_status` with `'cancelled'` added.
  - Downgrade:
    - `UPDATE youtube_jobs SET status='failed' WHERE status='cancelled'`.
    - Recreate the old constraint.
    - Drop the column.
  - Mirror the column and the constraint in `models.py`.
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Store tests.** Add Review Focus 1, 2 and 4 at the store level. Expected: FAIL. Implement `set_archived` and `cancel_owned`, remove `delete_owned`. Expected: PASS.
- [ ] **Step 6: Commit.**

### Task 2: Service and routes

**Files:**
- Modify: `backend/app/youtube/service.py`, `backend/app/youtube/routes.py`, `backend/app/youtube/schemas.py`
- Test: `backend/tests/test_youtube_archive.py`

**Interfaces:**
- Consumes: Task 1.
- Produces:
  - `YouTubeStatus` gains `"cancelled"`.
  - `YouTubeJobOut.archived_at: datetime | None`.
  - `YouTubeService.archive_job(user_id, job_id) -> YouTubeJobOut`
  - `YouTubeService.restore_job(user_id, job_id) -> YouTubeJobOut`
  - `YouTubeService.cancel_job(user_id, job_id) -> YouTubeJobOut`
  - Routes, each with `response_model=YouTubeJobOut`:
    - `POST /api/v1/youtube/jobs/{job_id}/archive`
    - `POST /api/v1/youtube/jobs/{job_id}/restore`
    - `POST /api/v1/youtube/jobs/{job_id}/cancel`
  - Errors: 404 `job_not_found`, 409 `job_not_finished` (archive and restore), 409 `job_not_queued` (cancel).
  - `DELETE /api/v1/youtube/jobs/{job_id}` and `delete_job` are removed.

- [ ] **Step 1: Write the route tests** through `TestClient`:
  - Review Focus 3 and 5.
  - Archive a completed job: `archived_at` is set, `video_url` is still present, and the S3 object and the folder are untouched.
  - Cancel a queued job: wallet `reserved_credits` drops by `credits_held`, the status is `cancelled`, and one release row exists in the ledger.
  - `DELETE` gives 405.
  - Expected: FAIL.
- [ ] **Step 2: Implement** the service and routes. Messages:
  - "Only a finished video can be archived."
  - "This video has already started, so it can no longer be cancelled."
  - Expected: PASS.
- [ ] **Step 3: Run the existing YouTube suites.** They must still pass; drop or rewrite any delete tests.
- [ ] **Step 4: Commit.**

### Task 3: Frontend

**Files:**
- Modify: `frontend/src/api/client.ts`, `frontend/src/features/youtube/YouTubePage.tsx` (+ its CSS module), `frontend/src/features/youtube/YouTubePage.test.tsx`
- Regenerate: `frontend/src/api/openapi.json`, `frontend/src/api/schema.d.ts`

**Interfaces:**
- Consumes: the Task 2 routes.
- Produces: `archiveYouTubeJob(id)`, `restoreYouTubeJob(id)` and `cancelYouTubeJob(id)`, each `Promise<YouTubeJob>`. `deleteYouTubeJob` is removed.

- [ ] **Step 1: Write the tests** (replace the delete test):
  - **Completed card:** shows "Archive" and no "Delete". A click calls `archiveYouTubeJob('yt-1')`. The card leaves the main list, and a button "Show archived (1)" appears. Opening it shows the card with "Restore". Restore calls `restoreYouTubeJob`.
  - **Queued card:** "Cancel video" → "Confirm cancel" / "Keep it". Confirm calls `cancelYouTubeJob` and refetches the wallet. The pill reads "Cancelled".
  - **Rendering card:** has none of these buttons.
  - Expected: FAIL.
- [ ] **Step 2: Run** `npm run gen:api`, then implement:
  - `STATUS_TONE.cancelled = 'neutral'`, label "Cancelled".
  - Split `items` on `archived_at`.
  - "Show archived (N)" / "Hide archived" is a `Button variant="quiet"`.
  - Archived cards render with the same card layout.
  - One error banner: "Could not update video".
  - Expected: PASS.
- [ ] **Step 3: Run** `npm run check` (lint, types, all tests). Expected: all pass.
- [ ] **Step 4: Browser check.** Use the mock e2e backend at 320, 768 and 1440 px: no sideways scroll, and buttons at least 44 px.
- [ ] **Step 5: Commit.**

### Task 4: Decision and notes

- [ ] Add **D-105** to `docs/DECISIONS.md` with Status, Choice, Alternatives, Why, Trade-off and Validation.
  - Trade-off to record: S3 storage only grows; a retention policy is the owner's later call. The job list's 50-row limit now counts archived jobs.
- [ ] Run `python3 docs/tracker/sync.py`. Expected: "cross-check passed".
- [ ] Commit.
