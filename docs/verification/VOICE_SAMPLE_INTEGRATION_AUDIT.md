# Frameforge Voice Sample Integration — Independent Read-Only Audit

**Audit Date:** 2026-12-08  
**Repository:** `frame-forge` (`fix/voice-style-field`)  
**Audit Scope & Mode:** Strictly read-only inspection of source code, git history, filesystem assets, raw WAV PCM audio bytes, and safe HTTP `GET` checks. Zero application files or earlier reports were modified, zero audio generation commands were executed, and zero paid provider (`fal.ai` / `Razorpay`) calls were made.

---

## Executive Summary

**Verdict: Zero real Gemini TTS voice samples exist in Frameforge. All 90 sample `.wav` files currently on disk are synthetic pure sine-wave test tones generated locally by `MockProvider`.**

1. **Catalogue vs Audio Assets:** All **30** Gemini TTS presets (**14** female, **16** male) and their style metadata (`Firm`, `Warm`, `Casual`, etc.) are wired cleanly in code ([config.py](../../backend/app/core/config.py#L36-L67)), API schemas ([schemas.py](../../backend/app/voice_presets/schemas.py#L10-L18)), and frontend components ([PresetCatalog.tsx](../../frontend/src/features/create/voice/PresetCatalog.tsx), [VoicePicker.tsx](../../frontend/src/features/create/voice/VoicePicker.tsx)). However, preset configuration contains **no embedded audio**, and git history across all branches contains **zero `.wav`, `.mp3`, `.ogg`, `.m4a`, or `.aac` sample files**.
2. **Forensic Audio Verification (`90 / 90` files):** The gitignored directory `backend/data/voice-samples/` contains **90** `.wav` files (`30` voices × `English`, `Hindi`, `Punjabi`), written locally on `2026-12-07` between `19:16:36` and `19:16:39`. Byte-for-byte comparison proves **`90 / 90` (`100%`) match `MockProvider`'s deterministic pure sine-wave generator** (`mock_tone_hz`), containing zero speech or Gemini vocal synthesis.
3. **What Clicking "Play sample" Plays:** The frontend `Play sample` control fetches `GET /api/v1/voice-presets/{id}/sample?language={language}`. Because `/api/v1/config` checks only whether `<voice_samples_dir>/<id>/<lang>.wav` exists on disk (without verifying speech vs tone), a backend pointing at local `backend/data/voice-samples/` enables all `Play sample` buttons and plays **Option C — a mock sine-wave tone**. On a clean git checkout or freshly built container where `/data/voice-samples/` is empty, **Play sample** stays disabled (`Option E — nothing because no sample exists`).
4. **Live Server Snapshot (`2026-12-08 05:38`):** During this audit, the Vite dev server (`::1:5173`) was listening while the local FastAPI backend (`127.0.0.1:8000`) was stopped, causing proxied `GET /api/v1/config` and `GET /api/v1/voice-presets/kore/sample?language=English` calls to return `HTTP 502 Bad Gateway`.

---

## 1. Voice Catalogue Audit

| Property | Audited Fact | Source Evidence |
| --- | --- | --- |
| **Total configured presets** | **30** | `_VOICE_PRESETS` in [config.py](../../backend/app/core/config.py#L36-L67) |
| **Gender split** | **14 Female**, **16 Male** | Female: `kore`, `zephyr`, `aoede`, `leda`, `despina`, `achernar`, `autonoe`, `callirrhoe`, `erinome`, `gacrux`, `laomedeia`, `pulcherrima`, `sulafat`, `vindemiatrix`; Male: `puck`, `charon`, `fenrir`, `orus`, `achird`, `algenib`, `algieba`, `alnilam`, `enceladus`, `iapetus`, `rasalgethi`, `sadachbia`, `sadaltager`, `schedar`, `umbriel`, `zubenelgenubi` |
| **Exact TTS provider model** | `fal-ai/gemini-3.1-flash-tts` | `Settings.gemini_model` in [config.py](../../backend/app/core/config.py#L164) |
| **Supported preset languages** | `English`, `Hindi`, `Punjabi` | Mapped to `"English (India)"`, `"Hindi (India)"`, `"Punjabi (India)"` via `preset_language_codes` ([config.py](../../backend/app/core/config.py#L260-L266)) |
| **Style metadata** | Required non-empty 1-word label on every preset (`Settings._check_voice_presets()`) | [config.py](../../backend/app/core/config.py#L399-L403) |
| **Provider mapping validity** | **30 / 30 valid** in code (`GEMINI_VOICES` matches `sorted(p.provider_voice for p in presets)`) | [test_m56_provider.py](../../backend/tests/test_m56_provider.py#L100-L112) |
| **API contract schemas** | `VoicePresetOut` (`id`, `name`, `gender`, `style`, `languages`, `sample_languages`) inside `ConfigOut.voice_options` | [schemas.py](../../backend/app/voice_presets/schemas.py#L10-L36), [schema.d.ts](../../frontend/src/api/schema.d.ts#L1338-L1369) |
| **Frontend catalogue & picker** | Normalizes `VoicePreset` (`characteristics` falls back to `[style]`, keeps `style` searchable); displays segmented gender tabs, search, summary bar, and scrollable rows | [voiceCatalog.ts](../../frontend/src/features/create/voice/voiceCatalog.ts#L45-L67), [VoicePicker.tsx](../../frontend/src/features/create/voice/VoicePicker.tsx), [PresetCatalog.tsx](../../frontend/src/features/create/voice/PresetCatalog.tsx) |

**Conclusion for §1:** The 30 voice IDs in the catalogue are **provider configuration options and metadata only**—they do not embed or bundle audio samples. Sample availability (`sample_languages`) depends completely on files present on the backend's local filesystem (`AVATAR_DATA_DIR`).

---

## 2. Repository Audio File & Waveform Forensic Audit

### 2.1 Complete Repository Asset Search
Searched all non-dependency repository directories (`backend/app`, `backend/assets`, `backend/data`, `backend/scripts`, `backend/tests`, `frontend/public`, `frontend/src`, `frontend/e2e`, `docs`, `scripts`) and full git commit history (`git log --all --stat -- '*.wav' '*.mp3' '*.ogg' '*.m4a' '*.aac'`):

- **`frontend/public/`:** `favicon.svg` only (**0** audio files).
- **`backend/assets/banners/`:** `start.mp4`, `end.mp4`, `overlay.png` only (video brand cards; **0** voice sample files).
- **`backend/scripts/`:** `add_banners.py`, `brand_samples.py` (video branding test utility using `render_brand_clips` + `compose`, unrelated to TTS voices), `make_banner_clips.py`, `README.md` (**0** voice samples or manifests).
- **Git commit history (all branches/commits):** **`0` audio sample files committed**; [.gitignore](../../.gitignore#L1-L12) ignores `backend/data/`.
- **Local untracked files under `backend/data/`:**
  1. **`backend/data/voice-samples/<preset_id>/<language>.wav`**: **90** `.wav` files (`30` presets × `3` languages), modified `2026-12-07 19:16:36` – `19:16:39`.
  2. **`backend/data/jobs/2df008eb8348470fb865c345cc4342d4/audio.wav`**: **1** `.wav` file from an earlier test video job (`106,710` bytes, modified `2026-12-07 17:37:46`). Inspection of its PCM samples shows `1ch / 16-bit / 16,000 Hz`, `3.333s`, zero-crossing pitch `537.90 Hz` -> matches `MockProvider`'s `mock_tone_hz("Zubenelgenubi") = 538.0 Hz` (`Zubenelgenubi` job audio in mock mode, NOT speech and NOT part of preset previews).

### 2.2 Bit-Exact Forensic Check on All 90 Voice Sample WAVs
Every file in `backend/data/voice-samples/` was decoded with Python's `wave` module and compared PCM-byte-for-PCM-byte against the formula in [providers.py](../../backend/app/providers.py#L480-L493):

`struct.pack("<h", int(6000 * math.sin(2 * math.pi * mock_tone_hz(preset.provider_voice) * i / 16000)))`

| Language | Sample Text Char Count (`voice_sample_texts`) | Duration (`chars / 15.0`) | Sample Frames (`16,000 Hz`) | Exact File Size (All 30 Voices) | Audio Format | Bit-Exact Match to `MockProvider` Sine Formula |
| --- | --- | --- | --- | --- | --- | --- |
| **English** | `55` chars | `3.667s` (`3.6666s`) | `58,666` | `117,376` bytes (`44 + 58666*2`) | `WAV` (`1ch / 16-bit / 16,000 Hz`) | **`30 / 30` bit-exact (`True`)** |
| **Hindi** | `48` chars | `3.200s` | `51,200` | `102,444` bytes (`44 + 51200*2`) | `WAV` (`1ch / 16-bit / 16,000 Hz`) | **`30 / 30` bit-exact (`True`)** |
| **Punjabi** | `64` chars | `4.267s` (`4.2666s`) | `68,266` | `136,576` bytes (`44 + 68266*2`) | `WAV` (`1ch / 16-bit / 16,000 Hz`) | **`30 / 30` bit-exact (`True`)** |

- **Manifests / Provenance Records:** No JSON/CSV sample manifest exists. Because all 90 files were written in ~3 seconds (`19:16:36`–`19:16:39` on `2026-12-07`) and are bit-for-bit identical to `MockProvider` sine-wave outputs across 30 deterministic pitches (`300.0 Hz` to `1227.0 Hz`), provenance is definitively **local mock generation (`AVATAR_PROVIDER=mock`)**, with **0 real speech clips**.

---

## 3. Backend Sample API Audit

1. **Discovery (`GET /api/v1/config`):**
   In `_voice_options()` ([routes.py](../../backend/app/jobs/routes.py#L201-L219)), `sample_languages` is built dynamically per preset by checking `(settings.voice_samples_dir / p.id / f"{lang}.wav").is_file()`.
   - **Key limitation:** The endpoint only checks filesystem presence of `<lang>.wav`—it does **not** inspect audio content or maintain a manifest distinguishing mock sine waves from real speech.
2. **Delivery (`GET /api/v1/voice-presets/{preset_id}/sample?language=...`):**
   Implemented in [voice_presets/routes.py](../../backend/app/voice_presets/routes.py#L19-L40) and [service.py](../../backend/app/voice_presets/service.py#L8-L14):
   - Requires authenticated login cookie (`CurrentUser` -> `401` if unauthenticated).
   - Validates `preset_id` against `settings.preset_by_id()` and `language` against `settings.languages` (`404 voice_not_available` otherwise).
   - Resolves strictly `<voice_samples_dir>/<preset.id>/<language>.wav` (path-traversal safe) and returns `FileResponse(path, media_type="audio/wav")` if present, else `404 sample_not_found` (`"This sample is not ready yet."`).
   - **Never calls `FalProvider` or `MockProvider` on request** (`D-074`) and **has no dynamic fallback tone**: if files are missing, it returns `404`.
3. **Storage & Persistence:**
   - Default `voice_samples_dir` is `<AVATAR_DATA_DIR>/voice-samples` (`backend/data/voice-samples` locally; `/data/voice-samples` in [Dockerfile](../../backend/Dockerfile#L12), [render.yaml](../../render.yaml#L25-L35), and [docker-compose.server.yml](../../docker-compose.server.yml#L37-L39)).
   - Because `backend/data/` is gitignored and `/data` is a mounted runtime volume, **any deployed/new environment starts with `0` sample files** until `make_samples` is executed directly into that environment's volume or pre-generated clips are copied there.
4. **Safe Runtime GET Check (`2026-12-08 05:38`):**
   - Port `::1:5173` (Vite frontend) was listening; port `127.0.0.1:8000` (backend) was not running (`Connection refused`), so proxied `GET http://localhost:5173/api/v1/config` and `GET http://localhost:5173/api/v1/voice-presets/kore/sample?language=English` returned `HTTP 502 Bad Gateway`.

---

## 4. Frontend "Play sample" Button Audit

### Separation of Flows
| Flow | Frontend Entry | API Route Called | Cost / Billing | Audio Source |
| --- | --- | --- | --- | --- |
| **Voice Sample Preview (Audited Here)** | `Play sample` / `Pause` / `Resume` / `Replay` / `Stop` in [PresetCatalog.tsx](../../frontend/src/features/create/voice/PresetCatalog.tsx#L216-L273) -> `useSamplePlayer.ts` -> `fetchSample()` | `GET /api/v1/voice-presets/{id}/sample?language=...` ([client.ts](../../frontend/src/api/client.ts#L123-L136)) | **Free (`0` credits, no provider call)** | Stored `<voice_samples_dir>/<id>/<lang>.wav` (currently `MockProvider` sine tones locally; `404`/disabled if ungenerated) |
| **Generated Job Voice Preview (Separate Flow)** | Form submit in [JobForm.tsx](../../frontend/src/features/create/JobForm.tsx) -> `createJob()` -> `<audio controls src={job.audio_url}>` in [ReviewScreen.tsx](../../frontend/src/features/create/ReviewScreen.tsx#L108) | `POST /api/v1/jobs` then `GET /api/v1/jobs/{job_id}/audio` ([jobs/routes.py](../../backend/app/jobs/routes.py#L629-L631)) | **`10 credits` deducted per job** | Synthesized per job via configured `AVATAR_PROVIDER` (`MockProvider` in mock mode, `FalProvider` when live) |

### Frontend Sample Logic Breakdown
- **Enablement Condition:** `hasVoiceSample(voice, language)` in [voiceCatalog.ts](../../frontend/src/features/create/voice/voiceCatalog.ts#L65-L67) (`Boolean(voice.sample_url) || voice.sample_languages.includes(language)`). When `false`, the `Play sample` button renders with `disabled={!sampleReady}` and displays `"No sample in {language} yet. You can still use the voice."` ([PresetCatalog.tsx](../../frontend/src/features/create/voice/PresetCatalog.tsx#L254-L280)).
- **Playback State Machine:** [useSamplePlayer.ts](../../frontend/src/features/create/voice/useSamplePlayer.ts) calls `fetchSample(...)` (`credentials: 'same-origin'` for relative URLs), converts the returned blob via `URL.createObjectURL(blob)` into `new Audio(url)`, and manages `'idle' | 'loading' | 'playing' | 'paused' | 'ended' | 'missing' | 'error'`. Starting another sample calls `stop()` first; HTTP `404` surfaces `"This sample is not ready yet. You can still use the voice."` cleanly.

**Direct Answer (What happens when a user clicks `Play sample`?):**
- Against a running local backend pointing to `backend/data/voice-samples/`: **C. A mock tone** (`MockProvider` deterministic single-frequency sine wave).
- On a clean checkout / freshly deployed server without generated samples: **E. Nothing because no sample exists** (`sample_languages` is `[]`, keeping every `Play sample` button disabled).
- Currently (`2026-12-08 05:38`, with `:8000` stopped): `Play sample` cannot load `/api/v1/config` (`HTTP 502`).
- It **never** plays **A (an actual Gemini-generated speech sample)** because no Gemini TTS samples exist anywhere in the codebase or storage.

---

## 5. Mock Audio vs Real TTS Audio Audit

- **How Mock Audio Is Generated ([providers.py](../../backend/app/providers.py#L114-L122), [#L468-L494](../../backend/app/providers.py#L468-L494)):**
  - `mock_tone_hz(preset_voice)` maps `"none"` -> `220.0 Hz`, and any `preset_voice` string -> `float(300 + zlib.crc32(preset_voice.encode()) % 1003)` (`30` unique frequencies in `[300, 1302] Hz`, verified unique by `test_every_preset_has_its_own_mock_pitch`).
  - `MockProvider.synthesize_speech()` generates a continuous, constant-amplitude (`6000` / `32767`) mono 16kHz 16-bit PCM sine wave whose length equals `max(1.0, len(text) / 15.0)` seconds. Different pitches are deliberately used solely so unit/E2E tests can tell voice IDs apart mathematically—none is human speech.
- **How Real TTS Audio Is Generated ([providers.py](../../backend/app/providers.py#L227-L290)):**
  - When `AVATAR_PROVIDER=fal`, `FalProvider.synthesize_speech()` invokes `fal_client.subscribe_async("fal-ai/gemini-3.1-flash-tts", arguments={"prompt": text, "voice": preset_voice, "language_code": language_code, "output_format": "wav"}, client_timeout=settings.voice_timeout_seconds)`, downloads the URL returned at `result["audio"]["url"]`, and returns `Speech`.
- **Source of Earlier Browser Audio:**
  - All audio heard or inspected in earlier browser verification (both `/api/v1/voice-presets/*/sample` preview clips and `backend/data/jobs/2df008eb8348470fb865c345cc4342d4/audio.wav` @ `537.90 Hz` from the `Zubenelgenubi` job) came strictly from `MockProvider` (`mock` mode), NOT `FalProvider`.

---

## 6. Sample Generation History & Pipeline Audit

Git history reveals the exact timeline:
1. **`5bbe27f` (`T-579`) & `ddca934` (`T-582`):** Added [make_samples.py](../../backend/app/voice_presets/make_samples.py) (`python -m app.voice_presets.make_samples`), [routes.py](../../backend/app/voice_presets/routes.py), and [service.py](../../backend/app/voice_presets/service.py).
2. **`b0e64e3` (`feat: add 30 Gemini TTS voice presets`, PR #1 `45efe3b`):** Expanded presets from 10 to 30 (`14` female, `16` male) and exposed `style` on `VoicePresetOut`.
3. **Safety Guard in `make_samples.py` ([lines 94-106](../../backend/app/voice_presets/make_samples.py#L94-L106)):**
   - Refuses paid runs (`provider.name != "mock"`) without `--confirm-paid-run` (`exit 2`, `0` API calls).
   - **Crucially:** Refuses paid runs whenever ANY local `.wav` file already exists (`len(run.skipped) > 0`) unless `--replace` is explicitly supplied (`"{N} clip(s) already exist and may be mock tones. Nothing was made. Run again with --replace..."`), preventing local mock WAV files from ever silently blocking or masquerading as real Gemini TTS clips.
4. **Deployment Files:** Neither `Dockerfile`, `docker-entrypoint.sh`, `render.yaml`, nor `docker-compose.server.yml` runs `make_samples`, and [backend/.env.example](../../backend/.env.example#L3-L5) defaults to `AVATAR_PROVIDER=mock` with empty `FAL_KEY`.

**Audit Determination:** Real paid `fal.ai` sample generation (`AVATAR_PROVIDER=fal` + `--confirm-paid-run`) has **never been run** (`FalProvider.synthesize_speech` is only tested with the `FakeFal` stub in [test_m56_provider.py](../../backend/tests/test_m56_provider.py#L20-L44)).

---

## 7. Voice-by-Voice Audit Matrix (All 30 Presets)

Notes across all 30 rows:
- **Sample File Exists?**: `Yes (local mock WAV)` in `backend/data/voice-samples/<id>/{English,Hindi,Punjabi}.wav` (`117,376` B / `102,444` B / `136,576` B, not committed to git); **0** exist in git or deployment builds.
- **Backend Sample API Available?**: Route & path resolution coded (`routes.py` -> `service.py`, requires login cookie); during this `2026-12-08 05:38` audit, backend `:8000` is stopped (`HTTP 502` on `/api/v1/*`), so **No (offline now; route ready)** — previously served HTTP `200 audio/wav` when mock backend `:8000` ran.
- **Frontend Play Button Enabled?**: Conditional — **Enabled against mock data dir (`sample_languages` populated by the 3 local mock WAVs)**; **Disabled (`!sampleReady`) in a clean repo / fresh deploy**; unreachable while `:8000` is stopped (`502`).
- **Playback Verified?**: Real speech playback: **No** (none exist). Bit-exact mock sine-wave PCM verified on disk for **all 90 clips** (`30 × 3`) in this audit; earlier mock UI playback exercised `zubenelgenubi` (`English`) and `kore` (`English`, `Hindi`).

| # | Voice ID | Gender | Style | Provider Voice ID | Sample File Exists? | Sample Contains Speech? | Language | Backend Sample API Available? | Frontend Play Button Enabled? | Playback Verified? | Final Classification |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `kore` | `female` | `Firm` | `Kore` | Yes (local gitignored mock WAVs) | No (`1199.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); mock UI earlier (`EN`/`HI`); no speech | `MOCK / TEST AUDIO` |
| 2 | `zephyr` | `female` | `Bright` | `Zephyr` | Yes (local gitignored mock WAVs) | No (`607.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 3 | `aoede` | `female` | `Breezy` | `Aoede` | Yes (local gitignored mock WAVs) | No (`447.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 4 | `leda` | `female` | `Youthful` | `Leda` | Yes (local gitignored mock WAVs) | No (`1181.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 5 | `despina` | `female` | `Smooth` | `Despina` | Yes (local gitignored mock WAVs) | No (`300.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 6 | `puck` | `male` | `Upbeat` | `Puck` | Yes (local gitignored mock WAVs) | No (`1119.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 7 | `charon` | `male` | `Informative` | `Charon` | Yes (local gitignored mock WAVs) | No (`1008.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 8 | `fenrir` | `male` | `Excitable` | `Fenrir` | Yes (local gitignored mock WAVs) | No (`852.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 9 | `orus` | `male` | `Firm` | `Orus` | Yes (local gitignored mock WAVs) | No (`912.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 10 | `achird` | `male` | `Friendly` | `Achird` | Yes (local gitignored mock WAVs) | No (`510.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 11 | `achernar` | `female` | `Soft` | `Achernar` | Yes (local gitignored mock WAVs) | No (`938.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 12 | `autonoe` | `female` | `Bright` | `Autonoe` | Yes (local gitignored mock WAVs) | No (`1099.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 13 | `callirrhoe` | `female` | `Easy-going` | `Callirrhoe` | Yes (local gitignored mock WAVs) | No (`1170.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 14 | `erinome` | `female` | `Clear` | `Erinome` | Yes (local gitignored mock WAVs) | No (`1227.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 15 | `gacrux` | `female` | `Mature` | `Gacrux` | Yes (local gitignored mock WAVs) | No (`562.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 16 | `laomedeia` | `female` | `Upbeat` | `Laomedeia` | Yes (local gitignored mock WAVs) | No (`1138.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 17 | `pulcherrima` | `female` | `Forward` | `Pulcherrima` | Yes (local gitignored mock WAVs) | No (`617.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 18 | `sulafat` | `female` | `Warm` | `Sulafat` | Yes (local gitignored mock WAVs) | No (`845.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 19 | `vindemiatrix` | `female` | `Gentle` | `Vindemiatrix` | Yes (local gitignored mock WAVs) | No (`961.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 20 | `algenib` | `male` | `Gravelly` | `Algenib` | Yes (local gitignored mock WAVs) | No (`674.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 21 | `algieba` | `male` | `Smooth` | `Algieba` | Yes (local gitignored mock WAVs) | No (`1154.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 22 | `alnilam` | `male` | `Firm` | `Alnilam` | Yes (local gitignored mock WAVs) | No (`866.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 23 | `enceladus` | `male` | `Breathy` | `Enceladus` | Yes (local gitignored mock WAVs) | No (`842.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 24 | `iapetus` | `male` | `Clear` | `Iapetus` | Yes (local gitignored mock WAVs) | No (`454.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 25 | `rasalgethi` | `male` | `Informative` | `Rasalgethi` | Yes (local gitignored mock WAVs) | No (`578.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 26 | `sadachbia` | `male` | `Lively` | `Sadachbia` | Yes (local gitignored mock WAVs) | No (`488.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 27 | `sadaltager` | `male` | `Knowledgeable` | `Sadaltager` | Yes (local gitignored mock WAVs) | No (`1191.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 28 | `schedar` | `male` | `Even` | `Schedar` | Yes (local gitignored mock WAVs) | No (`411.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 29 | `umbriel` | `male` | `Easy-going` | `Umbriel` | Yes (local gitignored mock WAVs) | No (`507.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); no live playback | `MOCK / TEST AUDIO` |
| 30 | `zubenelgenubi` | `male` | `Casual` | `Zubenelgenubi` | Yes (local gitignored mock WAVs) | No (`538.0 Hz` bit-exact mock sine) | English, Hindi, Punjabi | Coded; `:8000` offline (`502` now) | Conditional (only via mock disk files) | PCM verified (`90/90`); mock UI earlier (`EN`); no speech | `MOCK / TEST AUDIO` |

---

## 8. Final Conclusion (Direct Answers)

1. **Have we actually generated real Gemini TTS voice samples?**  
   **No.** `FalProvider` has never been run to generate voice samples (`0` live calls made).

2. **How many actual speech samples exist?**  
   **`0`** (zero across all 30 voices and all 3 languages).

3. **How many are mock/test audio?**  
   **`90`** `.wav` files in `backend/data/voice-samples/` (`30` voices × `3` languages) are **100% bit-exact `MockProvider` sine-wave test tones** (`+ 1` job audio WAV in `backend/data/jobs/2df008eb8348470fb865c345cc4342d4/audio.wav`, also a `537.90 Hz` `MockProvider` sine tone for `Zubenelgenubi`).

4. **Does each of the 30 voices have its own preview audio?**  
   Locally, yes—**only as a unique-frequency mock sine wave** (`300.0 Hz` to `1227.0 Hz` derived from `crc32(provider_voice)`). In git/clean builds, **no preview files exist at all (`0`)**.

5. **Is the frontend Play Sample button connected to actual speech?**  
   **No.** It is connected cleanly at the code/API level to `/api/v1/voice-presets/{id}/sample`, which currently serves **only local mock sine waves** (or returns `404` / renders disabled if no files are present on disk; currently `502` because `:8000` is stopped).

6. **What exact audio did we hear during earlier testing?**  
   Single-frequency continuous sine tones synthesized by `MockProvider` (`16,000 Hz`, 16-bit mono PCM, `3.2s`–`4.267s`, amplitude `6000`)—zero human voice or speech synthesis.

7. **What has already been implemented?**  
   - Backend 30-voice Gemini preset configuration & style validation ([config.py](../../backend/app/core/config.py)).
   - `FalProvider.synthesize_speech` request formatting for `fal-ai/gemini-3.1-flash-tts` ([providers.py](../../backend/app/providers.py#L248-L261)) and unit tests using a `FakeFal` stub ([test_m56_provider.py](../../backend/tests/test_m56_provider.py)).
   - Safe disk-only sample API & `make_samples.py` generator CLI with `--confirm-paid-run` / `--replace` safety gates ([make_samples.py](../../backend/app/voice_presets/make_samples.py), [routes.py](../../backend/app/voice_presets/routes.py)).
   - Full frontend Voice Selection UI (gender filter tabs, name/style search, persistent selection summary, compact scrollable list, `Play` / `Pause` / `Resume` / `Replay` / `Stop` controls, missing/error states) ([PresetCatalog.tsx](../../frontend/src/features/create/voice/PresetCatalog.tsx), [VoicePicker.tsx](../../frontend/src/features/create/voice/VoicePicker.tsx), [useSamplePlayer.ts](../../frontend/src/features/create/voice/useSamplePlayer.ts)).

8. **What is still missing?**  
   - **Actual live generation & verification of the 90 real Gemini TTS sample clips** (`~$0.25` estimated cost).
   - **Provenance guard / manifest** preventing local mock tones on `/data` from being mistaken for real speech by `_voice_options()` (because `routes.py` checks only `.is_file()`).
   - **Packaging / persistence plan** for getting those 90 real `.wav` files onto any persistent server `/data/voice-samples` volume (since `backend/data/` is gitignored and `Dockerfile`/`render.yaml` ship empty `/data`).

9. **What would be needed to complete real voice sample integration?**  
   1. Explicit owner **Gate C approval** for the paid `fal.ai` batch run (`~$0.25` for 90 requests; recommended first to test 1–2 clips live if verifying Indic byte billing).  
   2. Set `AVATAR_PROVIDER=fal` and valid `FAL_KEY` in the runtime environment (`AVATAR_DATA_DIR` pointing to the target media directory/volume).  
   3. Run `uv run python -m app.voice_presets.make_samples --replace --confirm-paid-run` (`--replace` is mandatory to overwrite the 90 existing mock sine tones).  
   4. Spot-listen and verify the generated `.wav` files contain actual English, Hindi, and Punjabi speech matching each voice's gender/style, and start/deploy the backend serving that populated `voice-samples` directory (never committing secrets; decide separately whether real read-only sample clips belong in committed `assets/` or persistent `/data` storage).
