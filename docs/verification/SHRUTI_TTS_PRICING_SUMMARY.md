# US-039 — Frameforge TTS-10 vs TTS-30 Pricing & Margin Comparison Report (For Shruti)

**Story / Type:** `US-039` — Technical Spike (`Compare TTS-10 and TTS-30 Model Costs`)  
**Prepared:** 2026-12-07  
**Scope:** Compare TTS-10 and TTS-30 model pricing, billing mechanisms, equivalent per-generation script costs, percentage differences, and Frameforge margin impact.  
**Live Spend Notice:** `$0.00` spent preparing this report. All figures come from official `fal.ai` pricing/model documentation verified on `2026-12-07` and exact codebase configuration in [config.py](../../backend/app/core/config.py); no unapproved live `fal.ai` calls were made (`Gate C`, `D-076`).

---

## 1. Executive Summary & Clarifying "TTS-10" vs "TTS-30"

The Frameforge codebase contains **two** distinct comparisons relevant to "TTS-10 vs TTS-30":

1. **10-Voice Preset Catalogue (M5.6) -> 30-Voice Preset Catalogue (PR #1):**
   - **Per-generation cost change: `0.0%`.** Both the original 10-voice preset catalogue and the expanded 30-voice catalogue use the exact same provider model identifier: **`fal-ai/gemini-3.1-flash-tts`**, billed at **`$0.05` per `1,000` characters**. Selecting any of the 30 preset voices does **not** change per-generation TTS cost.
   - **One-off sample clip expansion (`+200.0%` sample batch cost):** Pre-generating 1 sample per voice across 3 languages increased from **30 clips** (`1,670` characters, `~$0.0835`) to **90 clips** (`5,010` characters, `~$0.2505`), a `+$0.1670` one-off delta (assuming Unicode character counting; see §7 for UTF-8 byte caveat). Actual fal.ai spend so far is **`$0.00`** (real sample generation awaits owner approval).

2. **Legacy Default TTS (`fal-ai/minimax/speech-02-hd`) vs Preset TTS (`fal-ai/gemini-3.1-flash-tts`):**
   - When no preset voice is passed, English and Hindi still default in `Settings` to **`fal-ai/minimax/speech-02-hd`** at **`$0.10` per `1,000` characters** (while Punjabi defaults to Gemini at `$0.05 / 1,000` characters).
   - Moving from MiniMax (`$0.10 / 1,000` chars) to Gemini (`$0.05 / 1,000` chars) **reduces per-generation TTS cost by `-50.0%`** (halving TTS cost).
   - An unused alternative default config (`AVATAR_VOICE=kokoro`, never run live) configures **`fal-ai/kokoro/american-english`** and **`fal-ai/kokoro/hindi`** at **`$0.02` per `1,000` characters**; Gemini is **`+150.0%`** higher (`2.5×` Kokoro), though Kokoro only supports 1 hardcoded voice each for English/Hindi and has no Punjabi support or 30-voice catalogue.

**Pricing & Margin Recommendation:** Keep customer voice pricing at **`10 credits` (`₹10`, since `₹1 = 1 credit`)** per generation for now if `fal.ai` bills Gemini by Unicode character (voice gross margin is **64.0%–95.7%** up to the 800-character app limit), **but run a single owner-approved paid invoice check on a Hindi/Punjabi sample** before scaling non-English usage—because if `fal.ai` counts UTF-8 bytes rather than Unicode characters on 3-byte Devanagari/Gurmukhi text, an 800-character Hindi/Punjabi script (`2,400` UTF-8 bytes) would cost `$0.1200` (`₹10.20–₹10.80`), exceeding the `₹10` standalone voice fee.

---

## 2. Exact Provider Model Identifiers, Pricing & Billing Mechanisms

Verified on **2026-12-07** against official `fal.ai` model pages, `/llms.txt`, and `fal.ai/pricing`:

| Role in Frameforge | Exact `fal.ai` Model Identifier | Official Unit Price | Billing Unit | Min Charge (`minimumUnits`) | Billing Channel | Verified Date & Reference |
| --- | --- | --- | --- | --- | --- | --- |
| **TTS-10 (M5.6 10 presets) & TTS-30 (PR #1 30 presets) + Punjabi default** | `fal-ai/gemini-3.1-flash-tts` | **`$0.05`** | Per `1,000 characters` | None (`null`) | Partner API (`provider_type: "partner"`, `is_partner_api: true`) | 2026-12-07 (`https://fal.ai/models/fal-ai/gemini-3.1-flash-tts`, `/llms.txt`) |
| **Legacy / no-preset default (English & Hindi)** | `fal-ai/minimax/speech-02-hd` | **`$0.10`** | Per `1,000 characters` | None (`null`) | Partner API (`provider_type: "partner"`, `is_partner_api: true`) | 2026-12-07 (`https://fal.ai/models/fal-ai/minimax/speech-02-hd`) |
| **Unused alternate config (`AVATAR_VOICE=kokoro`)** | `fal-ai/kokoro/american-english` & `fal-ai/kokoro/hindi` | **`$0.02`** | Per `1,000 characters` | None (`null`) | Native fal model (`provider_type: "fal"`, `is_partner_api: false`) | 2026-12-07 (`https://fal.ai/models/fal-ai/kokoro/american-english`, `.../kokoro/hindi`) |
| **Lip-sync avatar video (paired cost context)** | `fal-ai/kling-video/ai-avatar/v2/standard` | **`$0.0562`** | Per `second` of video | None (`null`) | Partner API (`provider_type: "partner"`, `is_partner_api: true`) | 2026-12-07 (`https://fal.ai/models/fal-ai/kling-video/ai-avatar/v2/standard`) |

Notes on configuration and scope:
- Source of exact identifiers in codebase: [backend/app/core/config.py](../../backend/app/core/config.py#L36-L67) (`_VOICE_PRESETS`: 10 original M5.6 voices + 20 new voices = 30 voices total: 14 female, 16 male) and [config.py](../../backend/app/core/config.py#L151-L173) (`gemini_model`, `minimax_model`, `kokoro_voices`, `video_model`).
- Every preset voice supports all three languages in `Settings.preset_language_codes`: `"English"` -> `"English (India)"`, `"Hindi"` -> `"Hindi (India)"`, `"Punjabi"` -> `"Punjabi (India)"`.
- Voice cloning (`fal-ai/minimax/voice-clone`, `clone_price_credits = 150`) is out of scope for the current release and excluded from preset TTS comparisons.

---

## 3. Equivalent Input Comparison (Sample Phrases Across Languages)

Using Frameforge's actual preset sample sentences in `Settings.voice_sample_texts` ([config.py](../../backend/app/core/config.py#L268-L274)), priced linearly at official rates (assuming `1 character = 1 Python code point`):

| Language | Sample Sentence Length (Code Points / UTF-8 Bytes) | Gemini TTS (`$0.05/1k`) | MiniMax Speech-02 HD (`$0.10/1k`) | Kokoro (`$0.02/1k`) | Notes |
| --- | --- | --- | --- | --- | --- |
| **English** | `55` chars (`55` bytes) | `$0.00275` | `$0.00550` (`+100.0%` vs Gemini) | `$0.00110` (`-60.0%` vs Gemini) | Supported by all three models |
| **Hindi** | `48` chars (`126` bytes) | `$0.00240` | `$0.00480` (`+100.0%` vs Gemini) | `$0.00096` (`-60.0%` vs Gemini) | UTF-8 byte count is `2.625×` code-point count |
| **Punjabi** | `64` chars (`168` bytes) | `$0.00320` | N/A (not used for Punjabi default) | N/A (not configured for Punjabi) | UTF-8 byte count is `2.625×` code-point count; Gemini-only |

### One-Off Preset Sample Catalogue Generation Cost (`TTS-10` vs `TTS-30`)

| Batch | Clips (`voices × 3 langs`) | Total Unicode Chars | Estimated Cost (Char-Billed @ `$0.05/1k`) | Upper Bound if UTF-8 Byte-Billed (`10,470` / `3,490` bytes) | INR Estimate (`₹85–₹90/USD`, Char-Billed) |
| --- | --- | --- | --- | --- | --- |
| **Previous 10-Voice Catalogue** | `30` requests | `1,670` chars (`550` EN + `480` HI + `640` PA) | **`$0.0835`** (`~$0.08`) | `$0.1745` | `₹7.10 – ₹7.52` |
| **New 30-Voice Catalogue** | `90` requests | `5,010` chars (`1,650` EN + `1,440` HI + `1,920` PA) | **`$0.2505`** (`~$0.25`) | `$0.5235` | `₹21.29 – ₹22.55` |
| **Delta (`10 -> 30` voices)** | **`+60` requests (`+200.0%`)** | **`+3,340` chars (`+200.0%`)** | **`+$0.1670` (`+200.0%`)** | `+$0.3490` | `+₹14.20 – ₹15.03` one-off |

*Actual usage as of `2026-12-07`: `0` real sample clips generated, `$0.00` billed.*

---

## 4. Per-Generation Cost Comparison Across Representative Script Lengths

Assumed exchange rate range for INR estimates: **`₹85 – ₹90` per USD** (`₹1 = 1 credit`; `Settings.max_script_chars = 800`).

| Script Length | Gemini TTS-10 & TTS-30 (`$0.05/1k`) | MiniMax Speech-02 HD (`$0.10/1k`) | Kokoro EN/HI (`$0.02/1k`) | Gemini vs TTS-10 (Gemini) | Gemini vs MiniMax | Gemini vs Kokoro |
| --- | --- | --- | --- | --- | --- | --- |
| **100 chars** (~7 s speech) | `$0.0050` (`₹0.43–₹0.45`) | `$0.0100` (`₹0.85–₹0.90`) | `$0.0020` (`₹0.17–₹0.18`) | `0.0%` | **`-50.0%`** | `+150.0%` |
| **250 chars** (~18 s speech) | `$0.0125` (`₹1.06–₹1.12`) | `$0.0250` (`₹2.12–₹2.25`) | `$0.0050` (`₹0.42–₹0.45`) | `0.0%` | **`-50.0%`** | `+150.0%` |
| **400 chars** (~29 s speech) | `$0.0200` (`₹1.70–₹1.80`) | `$0.0400` (`₹3.40–₹3.60`) | `$0.0080` (`₹0.68–₹0.72`) | `0.0%` | **`-50.0%`** | `+150.0%` |
| **500 chars** (~36 s speech) | `$0.0250` (`₹2.12–₹2.25`) | `$0.0500` (`₹4.25–₹4.50`) | `$0.0100` (`₹0.85–₹0.90`) | `0.0%` | **`-50.0%`** | `+150.0%` |
| **800 chars (app max)** | `$0.0400` (`₹3.40–₹3.60`) | `$0.0800` (`₹6.80–₹7.20`) | `$0.0160` (`₹1.36–₹1.44`) | `0.0%` | **`-50.0%`** | `+150.0%` |
| **1,000 chars (reference)** | `$0.0500` (`₹4.25–₹4.50`) | `$0.1000` (`₹8.50–₹9.00`) | `$0.0200` (`₹1.70–₹1.80`) | `0.0%` | **`-50.0%`** | `+150.0%` |

*(Speech-duration approximation above is grounded in [config.py](../../backend/app/core/config.py#L132) noting ~14 characters/second in live MiniMax English runs.)*

---

## 5. Impact on Frameforge Customer Pricing & Gross Margin

Current platform pricing in [config.py](../../backend/app/core/config.py#L170-L199):
- **Customer credit value:** `₹1 = 1 credit` (`D-007`)
- **Voice generation fee:** `10 credits` (`₹10` per voice generation, deducted upfront before audio preview)
- **Avatar video generation fee:** `20 credits/second` (`₹20/sec` vs Kling video COGS of `$0.0562/sec` ≈ `₹4.78–₹5.06/sec`)
- **Payment gateway handling:** Razorpay fees are grossed up onto the customer checkout amount (`payment_fee_bps = 200`, `payment_fee_gst_bps = 1800`) so Frameforge retains the net credit price.

### 5A. Standalone Voice Fee Margin (`₹10` Customer Price vs AI Cost @ `₹85–₹90/USD`)

| Script Length | Gemini TTS Margin @ `₹10` | MiniMax Margin @ `₹10` | Kokoro Margin @ `₹10` | Margin Gain Switching MiniMax -> Gemini |
| --- | --- | --- | --- | --- |
| **100 chars** | **95.5% – 95.7%** | 91.0% – 91.5% | 98.2% – 98.3% | `+4.2 – +4.5 pp` (`+₹0.42–₹0.45/gen`) |
| **250 chars** | **88.8% – 89.4%** | 77.5% – 78.8% | 95.5% – 95.7% | `+10.6 – +11.3 pp` (`+₹1.06–₹1.13/gen`) |
| **400 chars** | **82.0% – 83.0%** | 64.0% – 66.0% | 92.8% – 93.2% | `+17.0 – +18.0 pp` (`+₹1.70–₹1.80/gen`) |
| **500 chars** | **77.5% – 78.8%** | 55.0% – 57.5% | 91.0% – 91.5% | `+21.3 – +22.5 pp` (`+₹2.13–₹2.25/gen`) |
| **800 chars (app max)** | **64.0% – 66.0%** | 28.0% – 32.0% | 85.6% – 86.4% | **`+34.0 – +36.0 pp`** (`+₹3.40–₹3.60/gen`) |

> **Key margin insight:** On long scripts (`800` chars), Gemini leaves **`₹6.40–₹6.60`** contribution margin per voice (`64%–66%`), more than double MiniMax's **`₹2.80–₹3.20`** (`28%–32%`). Even if a user retries/regenerates audio once before approving video, Gemini easily remains profitable within existing pricing (under `10 cr` / generation, each retry pays `10 cr` anyway).

### 5B. Combined Video + Max-Length (`800`-char) Voice Economics

| Video Duration (`₹20/s` + `₹10` voice) | Customer Total | Video COGS (`$0.0562/s`) | Total COGS w/ Gemini (`+$0.04`) | Combined Margin w/ Gemini | Combined Margin w/ MiniMax (`+$0.08`) |
| --- | --- | --- | --- | --- | --- |
| **12 s** (initial deployment cap) | **`₹250`** | `$0.6744` | `$0.7144` (`₹60.72–₹64.30`) | **74.3% – 75.7%** | 72.8% – 74.4% |
| **30 s** | **`₹610`** | `$1.6860` | `$1.7260` (`₹146.71–₹155.34`) | **74.5% – 75.9%** | 73.9% – 75.4% |
| **60 s** (`max_audio_seconds = 60`) | **`₹1,210`** | `$3.3720` | `$3.4120` (`₹290.02–₹307.08`) | **74.6% – 76.0%** | 74.3% – 75.8% |

Because Kling video generation (`$0.0562/sec` ≈ `₹4.78–₹5.06/sec`) represents **>94%** of total job COGS, switching TTS models moves combined job gross margin by `0.2–1.5 percentage points`, while noticeably improving standalone audio-step buffer (`+34–36 pp` at 800 chars).

---

## 6. Pricing References & Verification Dates

1. **Gemini 3.1 Flash TTS (`fal-ai/gemini-3.1-flash-tts`):** Verified `2026-12-07` at `https://fal.ai/models/fal-ai/gemini-3.1-flash-tts` and `https://fal.ai/models/fal-ai/gemini-3.1-flash-tts/llms.txt` (`$0.05 / 1000 characters`, `minimumUnits: null`, partner API).
2. **MiniMax Speech-02 HD (`fal-ai/minimax/speech-02-hd`):** Verified `2026-12-07` at `https://fal.ai/models/fal-ai/minimax/speech-02-hd` (`$0.10 / 1000 characters`, `minimumUnits: null`, partner API).
3. **Kokoro EN & HI (`fal-ai/kokoro/american-english`, `fal-ai/kokoro/hindi`):** Verified `2026-12-07` at `https://fal.ai/models/fal-ai/kokoro/american-english` and `https://fal.ai/models/fal-ai/kokoro/hindi` (`$0.02 / 1000 characters`, `minimumUnits: null`, native fal model).
4. **Kling AI Avatar v2 Standard (`fal-ai/kling-video/ai-avatar/v2/standard`):** Verified `2026-12-07` at `https://fal.ai/models/fal-ai/kling-video/ai-avatar/v2/standard` (`$0.0562 / second`, `minimumUnits: null`, partner API).
5. **General fal.ai pricing overview:** Checked `2026-12-07` at `https://fal.ai/pricing`.

---

## 7. Unverified Items & Recommended Next Verification Step

The following items **cannot** be determined from static documentation and remain unverified without an owner-approved paid test run (`Gate C`):

1. **Indic Character Counting vs UTF-8 Bytes (High Risk Item for Hindi/Punjabi):** Official `fal.ai` model pages state `$0.05 per 1000 characters` without specifying Unicode code points vs UTF-8 bytes or punctuation/whitespace handling. In Hindi and Punjabi, each Devanagari/Gurmukhi character takes **3 UTF-8 bytes**. At the `800`-character script limit (`2,400` UTF-8 bytes), UTF-8 byte billing would triple Gemini's cost from `$0.0400` (`₹3.40–₹3.60`) to **`$0.1200` (`₹10.20–₹10.80`)**, resulting in a **`-2.0%` to `-8.0%` loss** on the standalone `₹10` voice charge (before video).
2. **Invoice Rounding & Taxes:** Whether `fal.ai` fractional request charges round per call or accumulate unrounded on the monthly invoice, plus applicable GST/FX conversion fees on USD card billing.
3. **Failed Generation Charges & Quality Comparison:** Whether failed partner-API TTS calls are billed by `fal.ai`, and subjective voice naturalness across English (India), Hindi (India), and Punjabi (India).

**Suggested Owner Action:** Approve the one-off sample generation run (`$0.25` estimated for all 90 clips; or first test 1 Hindi + 1 Punjabi clip at ~$0.01 total) and compare `fal.ai` dashboard usage units against character vs UTF-8 byte count before finalizing international/Indic pricing.
