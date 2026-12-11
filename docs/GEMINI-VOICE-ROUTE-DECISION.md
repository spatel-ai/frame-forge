# US-048 — Gemini Voice Route Comparison, Limits & Decision

- **Decision:** Keep the **paid `fal.ai` Gemini route (`fal-ai/gemini-3.1-flash-tts`) as the default** unless the owner explicitly decides otherwise (`D-087`).
- **Fallback behind voice adapter (`Provider.synthesize_speech`):** **`Kokoro`** (already integrated via `AVATAR_VOICE=kokoro` for English & Hindi) or **`Piper`** (self-hosted open-source local TTS).
- **Benchmark verification status:** `MOCK-VERIFIED` (`20` sequential + `5` parallel harness verified in mock mode and with simulated `429` rate-limit injection; live `fal.ai` / AI Studio benchmark awaits explicit owner **Gate C** approval per `D-021`/`D-076`).

---

## 1. Route Comparison (AC 2 & AC 3)

| Dimension | Route A: Gemini via `fal.ai` (Default, Paid) | Route B: Google AI Studio Direct (Free Tier) |
|---|---|---|
| **Model / Integration** | `fal-ai/gemini-3.1-flash-tts` (already integrated in `FalProvider.synthesize_speech`) | Gemini API free tier (`generativelanguage.googleapis.com` / Google AI Studio project quota) |
| **Pricing** | `$0.05` per `1,000` characters (`Settings.gemini_model`, verified in `docs/FAL-VIDEO-FACTS.md`) | `$0.00` within free-tier quotas |
| **Rate Limits & Caps** | Queue/concurrency managed via `fal_client` (single attempt, `MAX_ATTEMPTS = 1`, `408`/`409`/`429` flagged cleanly without silent double-billing) | Tight per-project **RPM** (requests/min), **TPM** (tokens/min), and **RPD** (daily request caps resetting midnight PT); multiple keys share project quota |
| **Language & Voice Parity** | `30` named presets + `English (India)`, `Hindi (India)`, `Punjabi (India)` verified in adapter | Requires separate API client & key management |
| **Privacy & Terms (Critical)** | Commercial API call routed per project billing | **Free tier terms allow Google to use inputs (prompts/scripts) and outputs to provide and improve Google products**, including human review — **unacceptable default because customer scripts are private** |

---

## 2. Privacy & Default Route Decision (AC 3 & AC 4)

Because **customer scripts are private**, sending customer dialogue through Google AI Studio's unpaid free tier risks exposing customer scripts to Google product-improvement/training pipelines. Therefore:

1. **Default route:** Paid **`fal.ai` (`fal-ai/gemini-3.1-flash-tts`)** remains the default for preset voices and Punjabi synthesis unless the owner explicitly chooses otherwise.
2. **Fallback behind the `Provider` voice adapter (`backend/app/providers.py`):**
   - **Primary fallback (already implemented):** **`Kokoro`** (`AVATAR_VOICE=kokoro` -> `fal-ai/kokoro/american-english` & `fal-ai/kokoro/hindi`, `$0.02 / 1,000 chars`) behind `Provider.synthesize_speech`.
   - **Self-hosted local fallback option:** **`Piper`** (open-source offline neural TTS running inside backend infrastructure with zero third-party script sharing), pluggable directly behind `Provider.synthesize_speech` without changing job or UI routes.

---

## 3. 20 Sequential + 5 Parallel Benchmark (AC 1)

Benchmark CLI: [`backend/app/voice_presets/bench_limits.py`](../backend/app/voice_presets/bench_limits.py)

### Mock Run (`MOCK-VERIFIED`, `$0.00` spent)
Command executed:
```bash
cd backend
uv run python -m app.voice_presets.bench_limits
```

Observed output:

| Phase | Requests | Succeeded | Failed | 429 Rate Limits | Min (ms) | Avg (ms) | P50 (ms) | P95 (ms) | Max (ms) | Wall (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| sequential | 20 | 20 | 0 | 0 | 18.61 | 20.10 | 19.91 | 21.45 | 22.96 | 402.35 |
| parallel | 5 | 5 | 0 | 0 | 19.82 | 28.92 | 33.99 | 35.60 | 35.70 | 145.03 |

*Simulated `429` rate-limit capture (`tests/test_us048_voice_limits.py`), Gate C refusal (`exit code 2` without `--confirm-paid-run`), and `Provider` Kokoro fallback routing (`AVATAR_VOICE=kokoro`) all passed.*

### Live Benchmark Command (Pending Owner Gate C Approval)
When the owner approves the live run spend and `FAL_KEY` is present in `backend/.env`:
```bash
cd backend
AVATAR_PROVIDER=fal uv run python -m app.voice_presets.bench_limits \
  --confirm-paid-run \
  --report-md ../docs/GEMINI-VOICE-LIMITS-LIVE.md
```
