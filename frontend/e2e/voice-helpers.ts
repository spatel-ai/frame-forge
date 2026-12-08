// Helpers for voice tests (T-592). Chromium only: it gets a fake microphone from the flags in
// playwright.config.ts, so a test can "record" without a real device. WebKit has no such flag.
import type { BrowserContext, Page } from '@playwright/test'

/** The Chromium flags the config passes to the chromium-* projects (keep the two in step). */
export const FAKE_MIC_ARGS = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']

/** Allows the microphone for every page of the context, without a prompt. */
export async function grantMic(context: BrowserContext): Promise<void> {
  await context.grantPermissions(['microphone'])
}

export type Recording = { mimeType: string; bytes: number }

/**
 * Records the fake microphone for `seconds` in the page, with getUserMedia + MediaRecorder, and
 * returns what it recorded. Proves the fake mic works; the mime type is whatever the browser picks.
 */
export async function recordFor(page: Page, seconds: number): Promise<Recording> {
  return page.evaluate(async (ms) => {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    try {
      const recorder = new MediaRecorder(stream)
      const chunks: Blob[] = []
      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) chunks.push(event.data)
      }
      const stopped = new Promise<void>((resolve, reject) => {
        recorder.onstop = () => resolve()
        recorder.onerror = () => reject(new Error('MediaRecorder failed'))
      })
      recorder.start()
      await new Promise((resolve) => setTimeout(resolve, ms))
      recorder.stop()
      await stopped
      const blob = new Blob(chunks, { type: recorder.mimeType })
      return { mimeType: recorder.mimeType || blob.type, bytes: blob.size }
    } finally {
      stream.getTracks().forEach((track) => track.stop())
    }
  }, seconds * 1000)
}

/** The `voice_options` block of GET /api/v1/config (shape from backend/app/voice_presets/schemas.py). */
export type VoiceOptions = {
  presets: { id: string; name: string; gender: 'female' | 'male'; style?: string; languages: string[]; sample_languages: string[] }[]
  sample_texts: Record<string, string>
  spoken: { languages: string[]; consent_text: string; consent_version: string; max_seconds: number }
  /** Null while cloning is off (M5.6 Release B). */
  clone: null
}

/** The mock catalogue: the backend's own sample sentences and consent wording (config.py), two presets. */
export const MOCK_VOICE_OPTIONS: VoiceOptions = {
  presets: [
    { id: 'kore', name: 'Kore', gender: 'female', languages: ['English', 'Hindi', 'Punjabi'], sample_languages: ['English'] },
    { id: 'puck', name: 'Puck', gender: 'male', languages: ['English', 'Hindi', 'Punjabi'], sample_languages: [] },
  ],
  sample_texts: {
    English: 'Hello! This is how this voice will sound in your video.',
    Hindi: 'नमस्ते! यह आवाज़ आपके वीडियो में ऐसी सुनाई देगी।',
    Punjabi: 'ਸਤ ਸ੍ਰੀ ਅਕਾਲ! ਇਹ ਆਵਾਜ਼ ਤੁਹਾਡੀ ਵੀਡੀਓ ਵਿੱਚ ਇਸ ਤਰ੍ਹਾਂ ਸੁਣਾਈ ਦੇਵੇਗੀ।',
  },
  spoken: {
    languages: ['Punjabi'],
    consent_text: 'This is my own voice, and I agree to it being sent to our video provider to make this video.',
    consent_version: '2026-11-17',
    max_seconds: 60,
  },
  clone: null,
}

/**
 * Adds `voice_options` to the real GET /api/v1/config answer. The backend in e2e mode does not
 * send it yet, so the picker is hidden without this. `overrides` replace whole top-level keys
 * (presets, sample_texts, spoken, clone) of MOCK_VOICE_OPTIONS; nested fields are not merged.
 * Call before page.goto.
 */
export async function mockVoiceOptions(page: Page, overrides: Partial<VoiceOptions> = {}): Promise<void> {
  const voiceOptions = { ...MOCK_VOICE_OPTIONS, ...overrides }
  await page.route('**/api/v1/config', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    await route.fulfill({ response, json: { ...body, voice_options: voiceOptions } })
  })
}
