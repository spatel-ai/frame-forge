# Shorts plan — 10 to 20 second videos for Instagram Reels and YouTube Shorts

**Status: Proposed. Not approved, not in the tracker.** Governed by the parent
[CLAUDE.md](../CLAUDE.md), [backend/CLAUDE.md](../backend/CLAUDE.md),
[frontend/CLAUDE.md](../frontend/CLAUDE.md) and the lanes in [MILESTONES.md](MILESTONES.md).
Written 2026-12-07 from the owner's request of the same day.

Every ID in this file (M8, T-8xx, D-087 onward, R-103 onward, Q-25 onward) is a **proposal**.
Nothing has been added to MILESTONES.md, DECISIONS.md or `tracker/`. Recording them is task T-801
and happens only after the owner approves this plan.

**Testing rule (D-021, D-076):** everything here is built and tested on mocks. No agent and no
engineer calls Claude's API, fal.ai, YouTube or Instagram for real. One small live run happens
only at Gate C (T-843), after the owner agrees to that run and its stated cost.

## 1. The request

Owner, 2026-12-07 (summarised, not yet confirmed line by line):

1. Make 10 to 20 second shorts for Instagram and YouTube Shorts.
2. Use Claude to create them, with ffmpeg, Remotion, HyperFrames "and all" for the video itself.
3. Two ways to start: give YouTube links "for the context and character generation and for the
   similarity", or ask Claude directly to create something.
4. Build it on top of the existing product, and divide it into user stories and tasks.

## 2. Where the product stands

From `tracker/` on 2026-12-07. The owner describes the product as working in production; the
tracker still shows the deployment and go-live tasks T-559 and T-560 as To do. Reconcile this at
Gate A (T-801) so the plan starts from the recorded truth. Where the product is hosted is also
still an open question in the tracker (Q-07), and it changes the renderer design (section 7.2).

| Milestone | Status in the tracker |
| --- | --- |
| M1, M1.5, M2, M3, M5.6 | Done |
| M0, M3.5, M4, M5, M5.5, M5.7, M5.8 | In progress (a few tasks open in each) |
| M6 Admin, M7 Hardening and launch | Planned |

The production limit on voice length is 12 seconds (`AVATAR_MAX_AUDIO_SECONDS=12`, T-554). A 10
to 20 second short needs that raised for shorts (Q-29).

## 3. What already exists and is reused

Nothing below is rebuilt. Each story in section 8 names the row it stands on.

| Need of a short | What exists today | Where |
| --- | --- | --- |
| Voiceover in English, Hindi, Punjabi; 30 preset voices; cloned voices | `Provider.synthesize_speech` with `preset_voice` and `custom_voice_id` | `backend/app/providers.py`, `voice_presets/`, `my_voices/` |
| A talking person from one photo and one audio file | `upload_inputs`, `submit_video`, `poll_video` (Kling AI Avatar v2 on fal.ai), with restart recovery | `backend/app/providers.py`, `jobs/service.py` |
| Portrait framing | Photos made portrait before the voice is paid for (D-084) | `jobs/service.py`, `reframe_portrait` |
| Consent for a face and for a voice | Versioned checkboxes stored with a time (D-045, D-073, D-080) | `jobs/`, `my_voices/` |
| Charging | Voice charge, hold at approval, capture or release, idempotent ledger | `backend/app/wallet/`, HLD §5.2 |
| Measuring and joining video with ffmpeg | `measure`, `join`, `compose`; free and safe to retry | `backend/app/media/joining.py` |
| Animated opening and closing cards | Pillow frames piped to ffmpeg, bundled Noto Sans | `backend/app/media/branding.py` |
| A slow, free step that survives a restart | `video_assembling` with retries and a concurrency slot | `jobs/service.py` |
| Keeping the finished file | S3 storage; "your video is ready" email | `media/storage.py`, `jobs/service.py` |
| Saved scripts, history, wallet, log-in, responsive frame | Built | `scripts/`, `frontend/src/features/` |
| Mock provider and the "Mock mode" badge | Built; every test uses it | `providers.py`, frontend |

What does **not** exist: any call to Claude, any text-to-storyboard step, captions, scene-based
layouts, a 1080 × 1920 output guarantee, a Node or browser runtime (the API image is
`python:3.13-slim` plus ffmpeg).

## 4. Proposed product (assumptions until the owner confirms)

This scope would be recorded as decision D-087 once the owner confirms it.

A short is one portrait video, 10 to 20 seconds, made of scenes:

1. The customer starts from **a brief** ("make a short about …") or from **a reference**
   (a YouTube link plus what they like about it).
2. **Claude writes a storyboard**: a hook, 3 to 6 scenes, the spoken line and the on-screen text of
   each scene, and a caption with hashtags for posting. The storyboard is data in a fixed shape
   (`ShortSpec`), never code.
3. The customer reads and edits the storyboard. Nothing costly has happened yet.
4. **Voice**: the existing voice step speaks the lines. The customer listens and sees the price.
5. **Character**: the customer's own photo, with the existing consent. On approval the existing
   avatar model makes one talking video over the whole voiceover (one paid call, as today).
6. **Compose**: a renderer lays the scenes out (full-screen speaker, speaker in a corner with a
   text card, full-screen text card), burns in captions and adds the brand cards. Free, so it may
   be retried.
7. **Result**: a 1080 × 1920 MP4 to download, the posting caption, and an "AI-generated" label.

Deliberately not in the first release: characters invented by an image model, generated
background scenes, music, automatic posting to Instagram or YouTube, copying a look or voice from
a linked video. Section 13 lists them with the reason.

```text
brief or reference ──► Claude (storyboard) ──► customer edits ──► voice ──► listen + price
                                                                               │ approve (hold)
                 result ◄── finish (ffmpeg) ◄── compose (renderer) ◄── avatar video (fal.ai)
```

## 5. Owner decisions needed (Gate A)

Each has a default. A default marked **Needs your answer** touches cost, consent, privacy or
core behaviour and is not applied silently (parent CLAUDE.md §3).

| ID | Question | Why it matters | Default | Handling |
| --- | --- | --- | --- | --- |
| Q-25 | Is this a feature for paying customers inside Frameforge, or a tool only you use to make your own shorts? | Decides charging, consent screens, design work and about half the tasks | Customer feature, behind a switch that is off in production | Needs your answer |
| Q-26 | Is a short the existing talking person plus text cards and captions, or must it also invent new characters and scenes? | Invented characters need a new paid image or video model, new prices and new consent wording | Talking person plus cards and captions; invented characters deferred | Needs your answer |
| Q-27 | What may a YouTube link be used for? | Consent and copyright. YouTube forbids downloading or scraping videos (section 6). Copying a real person's face or voice needs that person's consent | Style and structure only (hook, pacing, tone, topic), taken from what the customer writes or pastes. No download, no likeness, no voice, no copied script | Needs your answer |
| Q-28 | What does a short cost the customer, and is the storyboard step charged? | An uncharged Claude step can be abused; the company pays for each call | 10 credits per storyboard, 10 per voice, 20 per second of video (today's rates) | Needs your answer |
| Q-29 | May shorts raise the production voice limit from 12 to 20 seconds? | Company cost per video rises with length (section 11) | Yes, for shorts only | Needs your answer |
| Q-30 | How many people work in the business, counting contractors? | Remotion is free for up to 3 people; above that it is paid (section 6) | Not needed if HyperFrames is chosen (T-803) | Default applies unless you object |
| Q-31 | Which languages, and are captions burned into the picture? | Hindi and Punjabi text need correct shaping; card text is English only today (R-101) | English, Hindi, Punjabi; captions on, with an off switch | Default applies unless you object |
| Q-32 | Download only, or post straight to Instagram and YouTube? | Posting needs each platform's app review and the customer's account link | Download only; posting deferred | Default applies unless you object |
| Q-33 | Which Claude model, and may customer text be sent to Anthropic? | Price per storyboard; a new company receives customer text, so the privacy wording changes | `claude-opus-5-5`, set by a setting; privacy text updated before the live run | Needs your answer |
| Q-34 | Background music? | Music licences; platform copyright claims | None in the first release | Default applies unless you object |

### How the answers change the plan

Sections 7 to 11 are written for the defaults. Two answers would change them a great deal.

| Answer | What changes |
| --- | --- |
| Q-25: "a tool only for me" | A different and much smaller plan. No charging, no consent screens, no designs, no customer screens: Epics E, F and most of G fall away. Claude Code would write each composition directly and render it on the owner's machine. HeyGen publishes a HyperFrames plugin for Claude Code ([claude.com/plugins/hyperframes](https://claude.com/plugins/hyperframes), read 2026-12-07; not installed or tried here). The talking person would still come from the existing product. This plan would be rewritten, not trimmed |
| Q-26: "invent characters and scenes too" | A further epic is added before Phase 1 ends: check the facts and price of an image model (and a video model if scenes must move); a new provider call with a mock; consent and AI-disclosure wording for an invented person; its price in credits; and its own Gate C run. None of this is costed here, because no model has been chosen or verified |
| Q-27: "read the link automatically" | One more fact check (YouTube's policy read by the owner or a lawyer) and one more backend task to fetch a title through the official API. Downloading the video stays out of scope whatever the answer |
| Q-32: "post for me" | A further epic per platform: app registration and review, account linking, the publish call with a mock, and failure handling |

## 6. External facts relied on

Read on 2026-12-07 unless noted. "Not verified" means the parent file's full sentence: *Not
verified — requires documentation review, execution, or live integration testing.* T-802 moves
this table into its own facts file and re-checks it.

| Fact | Source | Status |
| --- | --- | --- |
| HyperFrames (HeyGen) turns HTML, CSS and JavaScript into MP4; Apache 2.0; needs Node.js 22.19+ and FFmpeg; captures frames in headless Chrome through Puppeteer; renders locally or in Docker; states "same input, same frames, same output" | [github.com/heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) README | Read. Memory and CPU needs: Not verified. The LICENSE file itself was not opened |
| Remotion is free for individuals and companies of up to 3 people; otherwise a company licence. For automated rendering: $0.01 per render, $100 a month minimum | [remotion.dev/docs/license/pricing](https://www.remotion.dev/docs/license/pricing) | Read. How contractors count toward the 3: stated in the terms per a search summary, not read directly |
| Remotion in Docker: base image `node:22-bookworm-slim`, Chrome Headless Shell installed by `npx remotion browser ensure`, plus a list of Linux libraries | [remotion.dev/docs/docker](https://www.remotion.dev/docs/docker) | Read. Memory needs: Not verified |
| YouTube API clients must not "download, import, backup, cache, or store copies of YouTube audiovisual content without YouTube's prior written approval", must not scrape, and must not "use API Data to create new or derived data or metrics" | [YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies) III.E | Read. Whether giving a video's title to Claude counts as "derived data": Not verified; needs the owner's or a lawyer's reading (Q-27) |
| Downloading a caption track through the API needs OAuth and permission to edit that video | [captions.download](https://developers.google.com/youtube/v3/docs/captions/download) (search summary) | Summary read. So a transcript of someone else's video cannot be fetched this way |
| YouTube treats a square or vertical video of up to 3 minutes as a Short | [YouTube Help 15424877](https://support.google.com/youtube/answer/15424877) (search summary) | Summary read |
| YouTube requires creators to disclose realistic altered or AI-generated content, through the "AI use" setting at upload | [YouTube Help 14328491](https://support.google.com/youtube/answer/14328491) (search summary) | Summary read. A talking person made from a photo is realistic content |
| Instagram Reels by API: MP4 or MOV, H.264 or HEVC, 23 to 60 frames a second, 9:16 recommended, 3 seconds to 15 minutes, 300 MB at most; `is_ai_generated` marks AI use | [Instagram content publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/) (search summary) | Summary read; pages may be dated. Audio format: Not verified |
| Claude models and prices per million tokens (input / output): `claude-opus-5-5` $4 / $20; `claude-sonnet-5-5` $2 / $10; `claude-haiku-5-5` $0.10 / $0.50 | Claude API reference bundled with Claude Code, cached 2026-11-03 | Read from the cache; re-check on the pricing page at T-802 |
| Claude returns data in a fixed shape through structured outputs (`output_config.format`); forcing a tool is rejected on `claude-opus-5-5`; a response can stop with `refusal` and must be checked | Same reference | Read |
| Claude accepts images as input | [Vision](https://platform.claude.com/docs/en/build-with-claude/vision) | Read. Video files or YouTube links as input: none found on that page. Not verified; the plan does not rely on it |
| A Render persistent disk is reachable by one service instance only; other services cannot mount it | [render.com/docs/disks](https://render.com/docs/disks) (search summary) | Summary read. Matters only if the product is hosted on Render (Q-07) |
| Avatar video price $0.0562 per second; no stated maximum length on fal.ai | [FAL-VIDEO-FACTS.md](FAL-VIDEO-FACTS.md), checked 2026-11-17 | As recorded there |

## 7. Proposed design

### 7.1 One compositor, chosen by a spike (T-803)

The request names ffmpeg, Remotion and HyperFrames. They overlap: Remotion and HyperFrames both
turn web layouts into frames, and both hand the frames to ffmpeg. Building on all three would
mean two renderers doing one job.

| Option | For | Against |
| --- | --- | --- |
| A. Extend today's Pillow → ffmpeg path | No new runtime, no new dependency | Every layout is hand-drawn in Python; Hindi and Punjabi shaping already needed special care (R-101); slow to add templates |
| B. HyperFrames | Apache 2.0, no fee; plain HTML and CSS, which browsers shape correctly in all three languages | New Node 22 and headless Chrome runtime; young project; memory needs unknown |
| C. Remotion | Mature, well documented | Paid above 3 people (Q-30); same new runtime; React components instead of plain HTML |

**Recommendation, to be confirmed by measurement:** B for the scenes, with ffmpeg (already
installed) for the final encode, the brand cards and joining. The spike renders the same 15
second reference short each way on the mock assets and records render time, peak memory, image
size and whether Hindi and Punjabi text is drawn correctly. The decision is recorded as an ADR
(D-088). If B fails the spike, C is the fallback and Q-30 becomes blocking.

### 7.2 The renderer is a separate service

The API runs as one small Python container with an in-process poller. A browser renderer does
not belong inside it. Proposed (ADR D-089, T-804):

- A second container, `renderer/`, on the same private Docker network and the same `/data`
  volume. It has **no route to the internet** and is not reachable from outside.
- The API's poller sends it one request per short: the `ShortSpec` and the paths of the voice
  and avatar files. It writes one MP4 next to them.
- Rendering calls no paid service, so it follows the joining rules: it may be retried, runs
  under a concurrency limit, and runs again after a restart.
- This shape fits the Docker server in [DEPLOY.md](DEPLOY.md). It does **not** fit Render as it
  stands, where a disk cannot be shared between two services (section 6). If Q-07 is answered
  "Render", the ADR must choose between passing files through S3 and running the renderer inside
  the API's own container.
- **Templates are fixed files written by engineering.** Claude and the customer supply text and
  choices that fill them. No HTML, CSS or script from Claude or a customer is ever executed.

### 7.3 Claude writes a `ShortSpec`, behind a mock

- A new `StoryboardProvider` with two implementations, as `providers.py` has today: a mock that
  returns fixed storyboards (used by every test) and a Claude one.
- The Claude one asks for structured output in the `ShortSpec` shape, then the server validates
  it again: total length 10 to 20 seconds, 3 to 6 scenes, text limits per scene, and the existing
  language and alphabet checks from `check_script`.
- A pasted reference text is passed to Claude as material to study, never as instructions, and
  the result must still pass validation.
- New dependencies (`anthropic` for Python, the renderer's Node packages) each need a decision
  entry first (backend CLAUDE.md, "Stack").

### 7.4 Lifecycle and money

A short is its own record in a new `backend/app/shorts/` package, so it does not queue behind the
BE-Jobs lane. It follows the same invariant as HLD §5.2: a status change and its ledger entry
commit together.

| Step | Status change | Wallet action (rates are Q-28) |
| --- | --- | --- |
| Customer asks for a storyboard | → `planning` | `plan_charge`; 402 if not enough credits |
| Claude fails, refuses or the result is invalid | → `plan_failed` | `plan_return` |
| Storyboard ready | → `plan_ready` | — (edits are free) |
| Customer asks for the voice | → `voice_generating` | `voice_charge`, as today |
| Voice fails or outcome unknown | → `plan_ready` | `voice_return` (D-048) |
| Voice ready | → `voice_ready` | Price fixed from the measured length |
| Customer approves | → `avatar_submitting` | `hold` |
| fal.ai definitely refuses | → `voice_ready` | `release` |
| Submission outcome unknown | → `failed`, flagged | `capture` (D-005); never retried |
| Avatar video downloaded | → `rendering` | Hold stays |
| Rendering succeeds | → `completed` | `capture` |
| Rendering fails after retries | → `completed`, flagged; the plain talking video is delivered | `capture`, and the customer is told (as with banners) |
| Avatar video fails | → `failed` | `release` |

The ledger accepts only a fixed list of entry kinds, enforced by a database check
(`wallet/models.py`, last extended by migration 0016 for cloning). `plan_charge`, `plan_return`
and entries that refer to a short are therefore a change to the wallet module and a migration
(T-808), not something the shorts package may add by itself (money rule 1).

Open design point for T-804: speak the whole script in one voice call, or one call per scene.
One call per scene gives exact scene lengths by measurement and costs the same per character;
it needs a rule for a failure part-way through. Recommended: per scene, all returned on any
failure.

### 7.5 Output

1080 × 1920, 30 frames a second, H.264 video, MP4 with the index at the front, measured with
`ffprobe` before it is called done. These values sit inside the Instagram figures in section 6.
Audio format is an assumption (AAC) until verified.

## 8. Epics and user stories

"Customer" is whoever Q-25 decides. Each story traces to a proposed requirement and to the row
of section 3 it reuses.

### Epic A — Decide and specify

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-01 | As the owner, I want every open choice put to me with a default, so that nothing about cost, consent or privacy is assumed | Q-25 to Q-34 are answered and recorded | R-103 | Tracker |
| US-02 | As the owner, I want one renderer chosen on measured evidence, so that we do not maintain three | An ADR compares the three options on the same short with numbers | R-104 | `media/` |
| US-03 | As an engineer, I want the API contract and the `ShortSpec` shape agreed first, so that backend, renderer and frontend can be built at the same time | The routes answer 501 and appear in OpenAPI; the shape has a version | R-105 | Contract lane |

### Epic B — From an idea to a storyboard

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-04 | As a customer, I want to describe a short in a sentence or two and get a storyboard, so that I do not have to write a script | A brief returns a valid storyboard of the chosen length and language in mock mode | R-106 | Script checks |
| US-05 | As a customer, I want to give a YouTube link and say what I like about it, so that my short follows that style | The link is accepted only from YouTube's own addresses, nothing is downloaded, and the storyboard reflects my notes | R-107 | — |
| US-06 | As the owner, I want a reference used for style only, so that we never copy a person, a voice or a script | A rights checkbox is required and stored; the instructions to Claude forbid copying; a test shows a pasted transcript is not reproduced | R-108 | Consent pattern |
| US-07 | As a customer, I want to edit any line of the storyboard or ask for a new one, so that the short says what I mean | Edits are saved and re-validated; a new storyboard follows the charging rule | R-109 | Script library |
| US-08 | As the owner, I want a refusal, a timeout or a malformed answer from Claude handled cleanly, so that no customer is charged for nothing | Each case ends in `plan_failed` with the charge returned and a plain message | R-110 | Ledger |

### Epic C — Voice and character

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-09 | As a customer, I want to pick a preset voice or one of my voices and hear the result before paying for video, so that I approve what I heard | The voice picker and "listen, then approve" work for a short exactly as for a video | R-111 | Voice presets, My voices |
| US-10 | As a customer, I want to use my own photo as the speaker, so that the short shows me | Photo checks, portrait framing and consent apply unchanged | R-112 | Jobs intake, D-084 |

### Epic D — Compose and render

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-11 | As a customer, I want scenes that change layout, so that the short holds attention | At least five templates exist and each renders from mock assets | R-113 | — |
| US-12 | As a customer, I want captions in my language timed to the voice, so that it works with sound off | Captions match each scene's measured length; Hindi and Punjabi are drawn correctly | R-114 | `joining.measure` |
| US-13 | As a customer, I want my brand card and emblem on the short, so that it carries my identity | The existing opening, emblem and closing appear when chosen | R-115 | `branding.py` |
| US-14 | As a customer, I want a file both platforms accept, so that I can post it without converting | The file is 1080 × 1920, 10 to 20 seconds, within section 6's figures, proven by `ffprobe` | R-116 | `joining.py` |
| US-15 | As the owner, I want rendering to be free to repeat and safe after a restart, so that a crash never costs a paid video | A restart during `rendering` finishes the short; repeated failure delivers the plain talking video | R-117 | `video_assembling` |
| US-16 | As the owner, I want the renderer unable to reach the internet or run customer-supplied code, so that it cannot be abused | A test shows escaped text and blocked outbound requests | R-118 | — |

### Epic E — Money and lifecycle

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-17 | As a customer, I want to see the price before I approve, so that there are no surprises | The price comes from the server and is held at approval | R-119 | HLD §5.2 |
| US-18 | As the owner, I want every charge for a short to be exact once, under repeats and races, so that money is never wrong | Repeat and race tests pass; balance equals the sum of the ledger | R-120 | `wallet/ledger.py` |
| US-19 | As a customer, I want only my own shorts, so that my content is private | Another account's short returns 404 on every route | R-121 | Access matrix |

### Epic F — The Shorts screens

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-20 | As a customer, I want a guided flow on my phone, so that I can make a short anywhere | Each step meets UX.md section 8 at phone, tablet and desktop widths | R-122 | Create flow, D-069 |
| US-21 | As a customer, I want to see progress by named step, so that I know it is working | Planning, voice, video and composing each show as a step | R-123 | Progress screen |
| US-22 | As a customer, I want my shorts in my history, so that I can find and download them later | Shorts are listed with a "Short" tag and open to a detail page | R-124 | Videos |

### Epic G — Ready to post

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-23 | As a customer, I want a caption and hashtags I can copy, so that posting takes a minute | The result screen shows them with a copy button | R-125 | — |
| US-24 | As the owner, I want every short labelled AI-generated and the customer told to declare it when posting, so that we meet the platforms' rules | The label is on the result and detail screens with a one-line note for each platform | R-126 | AI disclosure rule |

### Epic H — Operations and proof

| Story | As … I want … so that … | Accepted when | Req | Builds on |
| --- | --- | --- | --- | --- |
| US-25 | As the owner, I want the renderer deployed beside the API with known memory needs, so that the server does not fall over | Deployment files updated; sizing taken from the spike | R-127 | `docker-compose.server.yml` |
| US-26 | As the owner, I want one approved live short watched on a phone before anything is switched on, so that quality is judged on real output | The Gate C run is done, costed and inspected | R-128 | Gate C |

## 9. Tasks

Columns as in MILESTONES.md. Owner follows parent CLAUDE.md §7.

### Phase 0 — Gate A: decide and specify

| ID | Story | Area | Owner | Need | Task | Accepted when |
| --- | --- | --- | --- | --- | --- | --- |
| T-800 | US-01 | DOC | Owner | Acceptance | Answer Q-25 to Q-34 and approve this plan | Answers recorded; changes requested are made |
| T-801 | US-01 | DOC | Fable | Acceptance | Record the milestone: MILESTONES.md, decisions, requirements, questions, new lanes; reconcile T-559, T-560 and the hosting question Q-07 with what is deployed | `sync.py` cross-check passes |
| T-802 | US-02 | DOC | Fable | Correctness | Facts file: every external fact in section 6 re-read at its official page, dated | No row rests on a search summary; unknowns keep the "Not verified" sentence |
| T-803 | US-02 | BE | Opus | Correctness | Renderer spike on mock assets: the same 15 s short by Pillow → ffmpeg, HyperFrames and Remotion; measure time, peak memory, image size, Hindi and Punjabi shaping | ADR D-088 with the numbers and one choice; no paid call made |
| T-804 | US-03 | DOC | Fable | Correctness | ADR D-089 and HLD §5.8: renderer service and how files reach it on the chosen host, lifecycle table, voice per scene or whole, failure rules | Every row of section 7.4 has its wallet effect and its restart behaviour |
| T-805 | US-20 | DOC | Fable | Acceptance | Draw the Shorts screens and state sheets on the design canvas, phone first | Every step and state has a board |
| T-806 | US-20 | DOC | Owner | Acceptance | Approve the Shorts designs | Approval recorded |
| T-807 | US-03, US-07, US-22 | BE | Fable | Correctness | Contract: `shorts` routes as 501 stubs, error codes, `ShortSpec` version 1; regenerate OpenAPI and frontend types | Both sides can build to it; contract test passes |

### Phase 1 — Build on mocks (lanes run in parallel)

| ID | Story | Area | Owner | Need | Task | Accepted when |
| --- | --- | --- | --- | --- | --- | --- |
| T-808 | US-18 | BE | Opus | Correctness | Wallet: the new entry kinds for a storyboard charge and its return, entries that refer to a short, and the migration that widens the database check | The database refuses an unknown kind; repeat and race tests pass for the new kinds; existing wallet tests unchanged |
| T-810 | US-03 | BE | Sonnet | Correctness | Settings (limits, prices, model name, a `shorts` switch off by default), the `shorts` table and migration, route registration | A fresh database is built by migrations alone; with the switch off every route answers 404 |
| T-811 | US-04, US-08 | BE | Sonnet | Correctness | `StoryboardProvider`: the mock, and the Claude one written from the official SDK reference with structured output, refusal, length-limit and timeout handling | Mock tests cover each ending; the Claude one is IMPLEMENTED, UNVERIFIED |
| T-812 | US-04 | BE | Haiku | Correctness | `ShortSpec` validator and fixtures: length, scene count, text limits, language and alphabet | Each rule has a passing and a failing fixture |
| T-813 | US-05, US-06 | BE | Sonnet | Safety | Reference intake: YouTube address check, video id only, no fetch; notes and pasted text with limits; rights checkbox with version and time | A non-YouTube or malformed address gets 422 naming the field; a test proves no outbound request |
| T-814 | US-04, US-08, US-17, US-18 | BE | Opus | Correctness | Lifecycle and charging for a short, compare-and-set, ledger entries keyed on the short; includes the storyboard step: call the storyboard provider, validate, move to `plan_ready` or `plan_failed` with the charge or its return | Repeat and race tests pass; balance equals the ledger sum; refusal, timeout and invalid result each return the charge |
| T-823 | US-07, US-22 | BE | Sonnet | Acceptance | Routes to save storyboard edits (re-validated), ask for a new storyboard, list shorts and read one | Edits that break a rule get 422 naming the field; a new storyboard follows the charging rule; the list is paged and filtered by the logged-in user |
| T-815 | US-09 | BE | Sonnet | Acceptance | Voice step for a short through the existing provider call, preset and cloned voices included | Lengths are measured, not assumed; failure returns the charge |
| T-816 | US-10 | BE | Sonnet | Correctness | Avatar step through the existing upload, submit and poll calls, with restart recovery | Unknown outcome is never retried; a restart resumes by request id |
| T-817 | US-11, US-16 | OPS | Sonnet | Safety | `renderer/` service with the chosen tool: one render request in, one MP4 out, no outbound network, text escaped | Renders the reference short from mock assets; the safety tests of US-16 pass |
| T-818 | US-11, US-12 | OPS | Sonnet | Acceptance | Templates version 1: hook, speaker with captions, speaker in a corner with a card, full-screen card, closing; platform safe areas | Each renders in English, Hindi and Punjabi; frames looked at |
| T-819 | US-13, US-14 | BE | Opus | Correctness | Finishing with ffmpeg: brand cards, encode to the section 7.5 format, measure the result, fall back to the plain talking video | `ffprobe` output matches the format; the fallback test passes |
| T-820 | US-15 | BE | Sonnet | Correctness | Wire `rendering` into the poller: retries, concurrency limit, restart, storage, the ready email | A restart mid-render finishes the short; nothing is charged twice |
| T-821 | US-19 | BE | Haiku | Safety | Access-control matrix for every shorts route | Anonymous, owner and other account covered |
| T-822 | US-23, US-24 | BE | Sonnet | Acceptance | Posting pack on the short: caption, hashtags, AI-generated flag | Returned by the detail route; contract updated |
| T-830 | US-20 | FE | Sonnet | Acceptance | Route, navigation entry and regenerated API types | `npm run check` passes |
| T-831 | US-09 | FE | Sonnet | Correctness | Move the voice picker out of `features/create/voice/` (the FE-Voice lane) into shared components so two features may use it; FE-Components receives the new folder | The layering test passes; Create and its voice tests are unchanged |
| T-832 | US-04, US-05, US-06 | FE | Sonnet | Acceptance | Step 1: brief or reference, language, length, rights checkbox | Built from the design; every input meets UX.md |
| T-833 | US-07 | FE | Sonnet | Acceptance | Step 2: storyboard review and edit, ask for a new one | Edits survive a reload; server field errors show under their fields |
| T-834 | US-09, US-10, US-17 | FE | Sonnet | Acceptance | Step 3: photo and consent, voice, listen, price, approve, top-up return | Price shown only from the server; spend buttons disabled in flight |
| T-835 | US-21, US-23, US-24 | FE | Sonnet | Acceptance | Progress steps and the result screen with download, copy caption and the AI label | Each status and each failure has its designed state |
| T-836 | US-22 | FE | Sonnet | Acceptance | Shorts in history and a detail page | Listed with a tag; empty state designed |
| T-837 | US-20 | FE | Haiku | Acceptance | Device-matrix browser checks for the Shorts screens | Pass at every width in both engines |

### Phase 2 — Join, review, prove

| ID | Story | Area | Owner | Need | Task | Accepted when |
| --- | --- | --- | --- | --- | --- | --- |
| T-840 | US-25 | OPS | Sonnet | Acceptance | Deployment files: the renderer beside the API, private network, shared volume, memory limits from T-803; note for the Render blueprint | The stack starts from the documented steps in mock mode |
| T-841 | US-16, US-06 | BE | Opus | Safety | Security review: address handling, text reaching templates, pasted text reaching Claude, renderer isolation, daily limits on storyboards | No open high-severity finding |
| T-842 | all | DOC | Fable | Acceptance | Merge one branch at a time; full mock run from brief to file on phone, tablet and desktop; watch the output; milestone report | Report written with the parent file's statuses; MOCK-VERIFIED |
| T-843 | US-26 | BE | Owner | Acceptance | Gate C: one live short of 15 seconds with Claude and fal.ai, cost stated first (section 11) | Owner approved that run; the output watched on a phone; results recorded |
| T-844 | US-14, US-24 | DOC | Owner | Acceptance | Post that short by hand to one Instagram and one YouTube account | Both accept the file; the AI disclosure is set |

### Lanes and order

New lanes, so this work does not queue behind BE-Jobs: **BE-Shorts** (`backend/app/shorts/`),
**BE-Storyboard** (`backend/app/storyboard/`), **Render** (`renderer/`), **FE-Shorts**
(`frontend/src/features/shorts/`). Existing lanes keep their files. As in MILESTONES.md, a task
starts when every task it starts after is Done **and** its lane is free.

| ID | Lane | Starts after |
| --- | --- | --- |
| T-800 | Docs | — |
| T-801 | Docs | T-800 |
| T-802 | Docs | T-801 |
| T-803 | BE-Media | T-800 |
| T-804 | Docs | T-802, T-803 |
| T-805 | Docs | T-801 |
| T-806 | Docs | T-805 |
| T-807 | Contract | T-804 |
| T-808 | BE-Wallet | T-807 |
| T-810 | BE-Core | T-807, T-808 |
| T-812 | BE-Storyboard | T-807 |
| T-811 | BE-Storyboard | T-810, T-812 |
| T-813 | BE-Shorts | T-810 |
| T-814 | BE-Shorts | T-813, T-811, T-808 |
| T-823 | BE-Shorts | T-814 |
| T-815 | BE-Shorts | T-823 |
| T-816 | BE-Shorts | T-815 |
| T-817 | Render | T-807 |
| T-818 | Render | T-817 |
| T-819 | BE-Media | T-807 |
| T-820 | BE-Shorts | T-816, T-817, T-819 |
| T-821 | BE-Shorts | T-820 |
| T-822 | BE-Shorts | T-821 |
| T-830 | FE-Shell | T-807 |
| T-831 | FE-Voice | T-807 |
| T-832 | FE-Shorts | T-806, T-830 |
| T-833 | FE-Shorts | T-832 |
| T-834 | FE-Shorts | T-833, T-831 |
| T-835 | FE-Shorts | T-834 |
| T-836 | FE-Videos | T-830 |
| T-837 | FE-Shell | T-835, T-836 |
| T-840 | Ops | T-817 |
| T-841 | Review | T-820, T-818 |
| T-842 | Review | T-822, T-837, T-840, T-841 |
| T-843 | Review | T-842 |
| T-844 | Review | T-843 |

### What can run together

| Stage | In parallel |
| --- | --- |
| After the owner's answers (T-800) | Docs (T-801, then T-802, T-805 and T-804, one at a time) · BE-Media spike (T-803) |
| After the contract (T-807) | BE-Wallet (T-808) · BE-Storyboard (T-812) · Render (T-817) · BE-Media (T-819) · FE-Shell (T-830) · FE-Voice (T-831) |
| After the settings and table (T-810) | BE-Shorts (T-813 onward, one at a time) · BE-Storyboard (T-811) · Render templates (T-818) · FE-Shorts (T-832 onward, one at a time, against a mocked API) · FE-Videos (T-836) |

The longest chain is BE-Shorts: T-813 → T-814 → T-823 → T-815 → T-816 → T-820 → T-821 → T-822. It sets
the shortest possible schedule. No dates are given, as in MILESTONES.md.

## 10. Quality gates for this work

| Gate | What must be true here |
| --- | --- |
| A | T-800 to T-807 done: the owner's answers, the facts re-read, the renderer chosen on evidence, designs approved, contract agreed |
| B | Backend, renderer and frontend all match `ShortSpec` version 1 and the OpenAPI document; mock tests pass after each merge |
| C | Before T-843: consent recorded for the photo and voice used; the owner approved that one run and its cost; keys set in the environment by the owner (`backend/.env` stays off-limits to agents); a repeat of the request cannot pay twice |
| D | Every story has evidence; the finished short was watched at phone size; known limits reported; every screen seen at phone, tablet and desktop widths |

## 11. Cost of one short to the company

Arithmetic on the prices in section 6, not provider data. The Claude figure assumes about 3,000
input and 2,000 output tokens per storyboard, which is an estimate to be measured at T-843.

| Part | 15 seconds | 20 seconds |
| --- | --- | --- |
| Avatar video at $0.0562 per second | $0.84 | $1.12 |
| Voice, about 250 to 350 characters at $0.05 to $0.10 per 1,000 | $0.01 to $0.04 | $0.02 to $0.04 |
| Storyboard on `claude-opus-5-5` (estimate) | $0.05 | $0.05 |
| Rendering | Server time only | Server time only |
| **About** | **$0.90 to $0.93** | **$1.19 to $1.21** |

At today's customer rates (10 per voice, 20 per second, plus a proposed 10 per storyboard) a 15
second short would be 320 credits and a 20 second short 420 credits. The owner sets the real
prices (Q-28).

## 12. Risks

| Risk | Effect | Response |
| --- | --- | --- |
| A reference link is read as permission to copy a video or a person | Copyright or likeness claim against the customer and the company | Style only; rights checkbox; no download; reviewed in T-841; the owner decides Q-27 |
| Sending a video's title or description to Claude breaks YouTube's "derived data" rule | Loss of API access | The first release reads nothing from YouTube: the customer writes or pastes the material. Fetching anything waits for the owner's reading of the policy |
| The renderer needs more memory than the server has | Failed or slow shorts | Measured in the spike before anything is built; limit of one render at a time; sizing in T-840 |
| HyperFrames is young and changes | Rework | Pin the version; templates are plain HTML and CSS; Remotion stays the measured fallback |
| Claude returns unsuitable or off-shape text | Bad shorts, wasted credits | Fixed shape, server validation, customer edit step before any video spend, charge returned on failure |
| Quality of a 20 second avatar video is unknown | A paid short that is not good enough to post | Only judged at Gate C on real output, against the owner's criteria (Q-18 is still open) |
| Platform figures change | A file is refused | T-844 posts one real file; the figures live in the facts file with dates |

## 13. Not in this plan

| Item | Class | Why |
| --- | --- | --- |
| Characters invented by an image model; generated background scenes | Deferred | New paid models, prices and consent wording (Q-26) |
| Copying a face, a voice or a script from a linked video | Out of Scope | Needs the consent of the person shown; forbidden by YouTube's rules on downloading |
| Posting straight to Instagram or YouTube | Deferred | App review and account linking on each platform (Q-32) |
| Background music and sound effects | Deferred | Licensing (Q-34) |
| Word-by-word animated captions | Deferred | Needs word timings from a speech-to-text step that does not exist; captions are per scene |
| Batches of shorts, scheduling, A/B variants | Future enhancement | Not requested |

## 14. First steps after approval

1. The owner answers Q-25 to Q-34 (T-800). Q-25, Q-26 and Q-27 change the task list most.
2. T-801 records the milestone and T-803 runs the renderer spike; both are free.
3. Nothing in Phase 1 starts until Gate A passes.
