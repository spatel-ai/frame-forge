# Working with Claude Code: rules for the owner

A checklist for running development with Claude Code across several projects (Frameforge,
Flyviman). Each rule says why it exists; most come from problems that actually happened.

**Levels:** **Must** = skip it and real damage follows (wrong repo, money, secrets, production).
**Should** = saves time and rework. **Nice** = polish.

---

## 1. One session, one project (Must)

| # | Rule | Why |
|---|------|-----|
| 1.1 | Open each project in its own terminal or VS Code window, started from that repo's folder. | Claude treats the folder it was started in as "the project". |
| 1.2 | Start every request with the project name: `Flyviman: …`, `Frameforge: …`. | On 2026-11-18 a Flyviman request was pasted into the Frameforge session. Claude found Flyviman on disk and pushed to its `main`. A name prefix would have shown the mismatch at once. |
| 1.3 | Put a "Session scope" section in every repo's `CLAUDE.md`: if a request doesn't fit this repo, stop and ask before touching anything else. | Memory rules only apply in one project. `CLAUDE.md` travels with the repo. |
| 1.4 | If Claude says "this is in another project", answer explicitly: "yes, work on X from here" or "no, stop". | Silence or a vague "ok" gets read as approval. |

## 2. Say clearly what you want (Should)

| # | Rule | Why |
|---|------|-----|
| 2.1 | Re-read a voice-dictated message before sending. | Several messages arrived cut off ("Once done,") or with misheard words ("Technotripes", "fmpeg"). Claude has to guess, and guesses can be wrong. |
| 2.2 | Name files by path, not "both files" or "that script". | "Both files are under backend" needed a search and a guess about which file was the banner. |
| 2.3 | State the end point: "show me", "commit only", "push for preview", or "merge to main". | Each one has a very different blast radius. |
| 2.4 | Give exact names, URLs and wording for anything public (brand names, footer text, links). | Claude will otherwise pick a reasonable guess, such as `technotribes.ai`. |
| 2.5 | Say up front whether something is a question ("which video is best?") or a task ("make it so"). | Questions get answers. Tasks get changes. |

## 3. Branches, `main` and production (Must)

| # | Rule | Why |
|---|------|-----|
| 3.1 | Write down, in each repo's `CLAUDE.md`, which branch deploys to production and how (automatic on push, or "Promote to Production" by hand). | Claude concluded "production follows `main`" from evidence that looked right but wasn't. The push to `main` did not reach the live domain. |
| 3.2 | Before Claude branches, have it run `git fetch` and branch from `origin/<branch>`, not the local copy. | Local Flyviman `main` was 42 commits behind GitHub, so the first branch was built on an old base. |
| 3.3 | Nothing goes to `main`, production or a shared remote without your explicit yes for that push. | Pushes are public and hard to undo. Frameforge already has this rule ("confirm before merging to development"); give every repo the same one. |
| 3.4 | Make sure each `CLAUDE.md` names the commit author and co-author rules. | Frameforge forbids co-author lines; Flyviman's history uses them. Claude has to know per repo. |
| 3.5 | Delete finished worktrees and branches regularly (`git worktree list`, `git worktree prune`). | Frameforge has about 55 worktrees. Old ones confuse searches ("which copy is current?") and each one holds about 1 GB of `node_modules`. |

## 4. Money, secrets and personal data (Must)

| # | Rule | Why |
|---|------|-----|
| 4.1 | Keep paid calls (fal.ai, Razorpay, any API that bills) behind an explicit approval rule in `CLAUDE.md`, with a mock as the default. | Frameforge does this well (D-021, D-076). Copy it to every project with paid APIs. |
| 4.2 | Deny `.env` files to Claude in `.claude/settings.json` (permissions `deny`), not only in words. | A written rule can be missed; a settings deny is enforced. |
| 4.3 | Never paste keys, tokens or passwords into the chat. | Chat text is stored in transcripts. |
| 4.4 | Have Claude keep customer media and personal data out of the repo; untracked test files belong in a git-ignored folder. | `backend/vido.mp4` and the photos of real people sat untracked in the repo, one `git add .` away from being committed. |
| 4.5 | For likeness and voice features, keep the consent rule in `CLAUDE.md` (Frameforge has one). | Legal exposure. |

## 5. Evidence over claims (Must)

| # | Rule | Why |
|---|------|-----|
| 5.1 | Ask "how did you verify that?" whenever Claude says done, live or works. | "Vercel reported success" was true, but the live site hadn't changed. |
| 5.2 | Expect each report to separate tested, not tested and assumed. | Frameforge's status words (VERIFIED, MOCK-VERIFIED, …) are a good standard. Use them everywhere. |
| 5.3 | For UI work, ask for screenshots at phone, tablet and desktop sizes, in light and dark. | Visual bugs don't show up in unit tests. |
| 5.4 | Check public-facing changes on a real phone before calling them done. | Emulators don't show real scrolling, network speed or notch behaviour. |

## 6. Permissions and modes (Should)

| # | Rule | Why |
|---|------|-----|
| 6.1 | Use auto mode only in a repo whose `CLAUDE.md` has the stop rules above. | Auto mode means fewer approval prompts, so the written rules carry more weight. |
| 6.2 | Allow-list safe read-only commands (`/fewer-permission-prompts`), and keep `git push`, deploys and paid scripts on "ask". | You approve the risky actions, not hundreds of harmless ones. |
| 6.3 | Remember that plan mode pauses background agents. Resume them after you approve. | Already in Frameforge memory. |
| 6.4 | Interrupt early (Esc) when Claude is heading the wrong way, and say why. | The reason becomes a saved rule; a bare interruption doesn't teach anything. |

## 7. Memory and `CLAUDE.md` hygiene (Should)

| # | Rule | Why |
|---|------|-----|
| 7.1 | Repo-wide rules go in `CLAUDE.md` (shared, committed). Your personal preferences go in memory. | Memory is per-project and per-machine; teammates and cloud sessions don't see it. |
| 7.2 | Say "remember this" or "from now on" when a correction should last. | Otherwise it may only apply to the current task. |
| 7.3 | Review the memory folder monthly and delete outdated rules. | Frameforge memory already has one reversed rule ("desktop-only", reversed by D-069). Stale rules mislead. |
| 7.4 | Keep `CLAUDE.md` short and specific. Long policy text gets skimmed. | A 20-line "Must" list beats 300 lines of principles. |

## 8. Long sessions and context (Should)

| # | Rule | Why |
|---|------|-----|
| 8.1 | Start a fresh session for each unrelated task (`/clear`, or a new window). | Today's session mixed banners, video analysis and a different website. Old context leaks into new decisions. |
| 8.2 | After a long session, ask for a written handover (status, open items, branches) before closing. | The next session starts with nothing except files and memory. |
| 8.3 | Keep one task per agent or worktree, and merge one at a time. | Already the Frameforge and Flyviman flow. Keep it. |

## 9. Costs and agents (Should)

| # | Rule | Why |
|---|------|-----|
| 9.1 | Approve multi-agent runs ("lead", workflows) deliberately; they cost many times a single session. | Usage is billed. |
| 9.2 | Match the model to the task: small and well-defined → cheaper model; architecture → stronger model. | Already in the Frameforge `CLAUDE.md`. |

---

## Minimum set to do this week

1. Add the "Session scope" block to the Frameforge and Flyviman `CLAUDE.md` files (1.3).
2. Write down each repo's production branch and deploy method (3.1).
3. Add `.env` denies in `.claude/settings.json` for every repo (4.2).
4. Add a "push and merge need my explicit yes" rule to Flyviman (3.3).
5. Prune old worktrees in Frameforge (3.5) and move test media out of the repo (4.4).
6. Start requests with the project name (1.2).
