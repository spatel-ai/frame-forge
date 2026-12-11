# Voice Sample Verification Log

- **Status:** `MOCK-VERIFIED`
- **Branch:** `feat/voice-sample-verification`
- **Catalogue source:** `GET http://127.0.0.1:8000/api/v1/config` (`30` voices × `3` languages = `90` clips)
- **Listening sheet:** [VOICE-SAMPLE-LISTENING-SHEET.md](./VOICE-SAMPLE-LISTENING-SHEET.md)

Mock clips are synthetic tones (`make_samples.py` in mock mode), so this run verifies storage, configuration wiring, WAV integrity, and browser playback controls — **not** spoken voice or accent quality. Real spoken audio generation and human listening verdicts remain **pending Gate C**.

---

## 1. Automated Clip & Config Integrity (AC 1 & AC 2)

Command run against live `GET http://127.0.0.1:8000/api/v1/config`:

```bash
cd backend
uv run python -m app.voice_presets.check_samples \
  --config-url http://127.0.0.1:8000/api/v1/config \
  --mock \
  --listening-sheet-md ../docs/VOICE-SAMPLE-LISTENING-SHEET.md
```

Observed results:
- **Expected clips:** `90` (`30` presets × `English`, `Hindi`, `Punjabi`)
- **Passed:** `90 / 90` (`0` failed, `0` config or disk mismatches)
- **Exists & opens:** `90 / 90` readable PCM WAV files under `backend/data/voice-samples/<voice_id>/<Language>.wav`
- **Sample rate:** `16000 Hz` across all `90` clips
- **Duration:** `3.667 s` (`English`), `3.200 s` (`Hindi`), `4.267 s` (`Punjabi`)
- **Peak level:** `-14.75 dBFS` across all `90` clips (silence threshold `-40.0 dBFS`, `0` silent clips)

---

## 2. Browser Playback Verification (AC 3)

Verified in headless Chromium against the running frontend (`http://127.0.0.1:5173/create`) and backend (`http://127.0.0.1:8000`) at both mobile (`390 × 844`) and desktop (`1280 × 800`) viewports:

- **Tested voices (3 per language):** `Kore` (Female), `Zephyr` (Female), `Puck` (Male)
- **Tested languages:** `English`, `Hindi`, `Punjabi` (`9` combinations per viewport, `18` total)
- **Controls verified per combination:** `Play` -> `Pause` -> `Resume` -> `Replay` -> `Stop`
- **Console errors:** `0`
- **Page errors:** `0`

---

## 3. Listening Sheet (AC 4)

Generated a `90`-row listening sheet at [VOICE-SAMPLE-LISTENING-SHEET.md](./VOICE-SAMPLE-LISTENING-SHEET.md) recording existence, open status, sample rate, duration, peak level, technical pass/fail status, and the verdict column (`correct` / `wrong voice` / `distorted` / `wrong language`), with all `90` mock clips marked `tone only, not quality evidence`.

---

## 4. Backend Checks Summary

- `uv run ruff check .`: passed
- `uv run ruff format --check .`: passed (`138` files)
- `uv run mypy`: passed (`81` source files, `0` issues)
- `uv run pytest tests/test_m56_samples.py tests/test_m56_sample_checks.py -v`: `14 passed`

---

## 5. Pending Gate C — 90 Real Clips

The following `90` real clips (`30` voices × `3` languages) are **pending Gate C** (real TTS synthesis, `check_samples` verification without `--mock`, and human listening sign-off):

| # | Voice ID | English | Hindi | Punjabi |
|---:|---|---|---|---|
| 1 | `kore` | Pending Gate C | Pending Gate C | Pending Gate C |
| 2 | `zephyr` | Pending Gate C | Pending Gate C | Pending Gate C |
| 3 | `aoede` | Pending Gate C | Pending Gate C | Pending Gate C |
| 4 | `leda` | Pending Gate C | Pending Gate C | Pending Gate C |
| 5 | `despina` | Pending Gate C | Pending Gate C | Pending Gate C |
| 6 | `puck` | Pending Gate C | Pending Gate C | Pending Gate C |
| 7 | `charon` | Pending Gate C | Pending Gate C | Pending Gate C |
| 8 | `fenrir` | Pending Gate C | Pending Gate C | Pending Gate C |
| 9 | `orus` | Pending Gate C | Pending Gate C | Pending Gate C |
| 10 | `achird` | Pending Gate C | Pending Gate C | Pending Gate C |
| 11 | `achernar` | Pending Gate C | Pending Gate C | Pending Gate C |
| 12 | `autonoe` | Pending Gate C | Pending Gate C | Pending Gate C |
| 13 | `callirrhoe` | Pending Gate C | Pending Gate C | Pending Gate C |
| 14 | `erinome` | Pending Gate C | Pending Gate C | Pending Gate C |
| 15 | `gacrux` | Pending Gate C | Pending Gate C | Pending Gate C |
| 16 | `laomedeia` | Pending Gate C | Pending Gate C | Pending Gate C |
| 17 | `pulcherrima` | Pending Gate C | Pending Gate C | Pending Gate C |
| 18 | `sulafat` | Pending Gate C | Pending Gate C | Pending Gate C |
| 19 | `vindemiatrix` | Pending Gate C | Pending Gate C | Pending Gate C |
| 20 | `algenib` | Pending Gate C | Pending Gate C | Pending Gate C |
| 21 | `algieba` | Pending Gate C | Pending Gate C | Pending Gate C |
| 22 | `alnilam` | Pending Gate C | Pending Gate C | Pending Gate C |
| 23 | `enceladus` | Pending Gate C | Pending Gate C | Pending Gate C |
| 24 | `iapetus` | Pending Gate C | Pending Gate C | Pending Gate C |
| 25 | `rasalgethi` | Pending Gate C | Pending Gate C | Pending Gate C |
| 26 | `sadachbia` | Pending Gate C | Pending Gate C | Pending Gate C |
| 27 | `sadaltager` | Pending Gate C | Pending Gate C | Pending Gate C |
| 28 | `schedar` | Pending Gate C | Pending Gate C | Pending Gate C |
| 29 | `umbriel` | Pending Gate C | Pending Gate C | Pending Gate C |
| 30 | `zubenelgenubi` | Pending Gate C | Pending Gate C | Pending Gate C |
