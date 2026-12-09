// Browser check of the voice picker with NO backend and NO database: every /api call is answered
// here. The catalogue is the real GET /api/v1/config response (config.json from
// verify_voice_catalogue.py). Usage: node verify-voice-browser.mjs <site-url> <config.json> <out.json>
import { readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const require = createRequire(join(here, '..', 'frontend', 'package.json'))
const { chromium } = require('@playwright/test')

const [site, configPath, outPath] = process.argv.slice(2)
const config = JSON.parse(readFileSync(configPath, 'utf8'))
const PICK = { gender: 'Male', name: 'Zubenelgenubi', id: 'zubenelgenubi', style: 'Casual' }
const problems = []
const unexpected = []
const result = { site, presetsInConfig: config.voice_options.presets.length }
const check = (ok, message) => { if (!ok) problems.push(message) }

// A three-second 440 Hz mono WAV, standing in for the voice the backend would return.
function wav() {
  const rate = 16000, n = rate * 3
  const b = Buffer.alloc(44 + n * 2)
  b.write('RIFF', 0); b.writeUInt32LE(36 + n * 2, 4); b.write('WAVEfmt ', 8); b.writeUInt32LE(16, 16)
  b.writeUInt16LE(1, 20); b.writeUInt16LE(1, 22); b.writeUInt32LE(rate, 24); b.writeUInt32LE(rate * 2, 28)
  b.writeUInt16LE(2, 32); b.writeUInt16LE(16, 34); b.write('data', 36); b.writeUInt32LE(n * 2, 40)
  for (let i = 0; i < n; i++) b.writeInt16LE(Math.round(Math.sin((2 * Math.PI * 440 * i) / rate) * 12000), 44 + i * 2)
  return b
}

const now = new Date().toISOString()
const job = (status) => ({
  id: 'job-verify-1', status, language: 'English', script: 'Hello, this is a short test.',
  audio_duration_seconds: status === 'audio_ready' ? 1.0 : null, price_credits: status === 'audio_ready' ? 20 : null,
  charged_credits: 10, voice_credits: 10, video_credits: 0,
  audio_url: status === 'audio_ready' ? '/api/v1/jobs/job-verify-1/audio' : null, video_url: null, video_expired: false,
  error: null, failure_kind: null, voice_reusable: false, needs_review: false, consent_at: now, script_id: null,
  voice_from_job_id: null, start_template: null, end_template: null, banners_applied: null,
  voice_kind: 'preset', voice_preset_id: PICK.id, my_voice_id: null, voice_name: PICK.name, speaker_name: null,
  image_reframed: false, image_url: null, created_at: now, updated_at: now,
})
const page0 = { items: [], total: 0, page: 1, page_size: 20 }

const { makePng } = await import('../frontend/e2e/support/png.ts')
let posted = null
let audioServed = 0

function answer(route) {
  const req = route.request()
  const path = new URL(req.url()).pathname.replace('/api/v1', '')
  const json = (status, body) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
  if (path === '/config') return json(200, config)
  if (path === '/auth/me') return json(200, { id: 'u1', name: 'Verify', email: 'verify@example.com', email_verified: true, role: 'user', active_sessions: 1 })
  if (path === '/wallet') return json(200, { balance_credits: 1000, reserved_credits: 0, available_credits: 1000 })
  if (path === '/wallet/transactions' || path === '/scripts') return json(200, page0)
  if (path === '/my-voices') return json(200, { voices: [], max_voices: 5, used: 0 })
  if (path === '/banners') return json(200, { items: [] })
  if (path === '/account/credit') return json(200, { name: null, phone: null, tagline: null })
  if (path === '/voice-presets/zubenelgenubi/sample') {
    return route.fulfill({ status: 200, contentType: 'audio/wav', body: wav() })
  }
  if (path.startsWith('/voice-presets/')) return json(404, { detail: 'This sample is not ready yet.', code: 'sample_not_found' })
  if (path === '/jobs' && req.method() === 'POST') {
    posted = req.postData() ?? ''
    return json(201, job('audio_generating'))
  }
  if (path === '/jobs') return json(200, page0)
  if (path === '/jobs/job-verify-1') return json(200, job('audio_ready'))
  if (path === '/jobs/job-verify-1/audio') {
    audioServed += 1
    return route.fulfill({ status: 200, contentType: 'audio/wav', body: wav() })
  }
  unexpected.push(`${req.method()} ${path}`)
  return json(404, { detail: 'Not mocked in this check.', code: 'not_found' })
}

const field = (name) => (posted?.match(new RegExp(`name="${name}"\\r\\n\\r\\n([^\\r]*)`)) || [])[1] ?? null

const browser = await chromium.launch()
try {
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage()
  await page.route('**/api/v1/**', answer)
  await page.goto(`${site}/create`)
  await page.getByRole('heading', { name: 'Voice', exact: true }).waitFor({ timeout: 30000 })
  result.mockModePill = await page.getByText(/Mock mode/).first().isVisible()

  const pick = async (name) => {
    await page.locator('label').filter({ has: page.getByRole('radio', { name: new RegExp(`^${name}`) }) }).first().click()
  }
  const pickGender = async (gender) => {
    await page.getByRole('button', { name: /Voice gender/i }).click()
    await page.getByRole('option', { name: new RegExp(`^${gender}`) }).click()
  }
  await pick('Choose a ready-made voice')
  const cards = page.getByRole('radiogroup', { name: 'Ready-made voices' }).locator('label')
  await pickGender('Female'); await cards.first().waitFor()
  result.female = await cards.count()
  await pickGender('Male'); await cards.first().waitFor()
  result.male = await cards.count()
  const plays = page.getByRole('button', { name: /^Play the .* sample$/ })
  result.playButtons = await plays.count()
  result.playDisabled = await plays.evaluateAll((els) => els.filter((e) => e.disabled).length)
  const card = cards.filter({ hasText: PICK.name })
  result.styleShown = (await card.innerText()).includes(PICK.style)
  // If samples are not advertised, all buttons are disabled; if advertised, test play/pause/resume/replay/stop.
  if (result.playDisabled < result.playButtons) {
    const voiceGroup = page.getByRole('radiogroup', { name: 'Ready-made voices' })
    await voiceGroup.getByRole('button', { name: `Play the ${PICK.name} sample` }).click()
    await voiceGroup.getByRole('button', { name: `Pause the ${PICK.name} sample` }).waitFor({ timeout: 5000 })
    await voiceGroup.getByRole('button', { name: `Pause the ${PICK.name} sample` }).click()
    await voiceGroup.getByRole('button', { name: `Resume the ${PICK.name} sample` }).waitFor({ timeout: 5000 })
    await voiceGroup.getByRole('button', { name: `Replay the ${PICK.name} sample` }).click()
    await voiceGroup.getByRole('button', { name: `Stop the ${PICK.name} sample` }).waitFor({ timeout: 5000 })
    await voiceGroup.getByRole('button', { name: `Stop the ${PICK.name} sample` }).click()
    await voiceGroup.getByRole('button', { name: `Play the ${PICK.name} sample` }).waitFor({ timeout: 5000 })
    result.sampleControlsVerified = true
  }
  await card.click()
  result.selectedChecked = await card.getByRole('radio').isChecked()

  // Fill the rest of the form and submit; the POST body is what the backend would receive.
  await page.locator('input[type=file]').first().setInputFiles({ name: 'face.png', mimeType: 'image/png', buffer: Buffer.from(makePng(480, 640, [180, 120, 90])) })
  await page.getByLabel('Language').selectOption('English')
  await page.getByLabel('What should the person say?').fill('Hello, this is a short test.')
  result.stillSelectedAfterTyping = await card.getByRole('radio').isChecked()
  await page.getByRole('checkbox', { name: /photo|permission|agreed|rights/i }).first().check()
  await page.getByRole('button', { name: /^Make my voice/ }).click()
  await page.waitForURL(/\/create\/job-verify-1/, { timeout: 20000 })
  result.sent = { voice_kind: field('voice_kind'), voice_preset_id: field('voice_preset_id'), language: field('language') }
  check(result.sent.voice_kind === 'preset' && result.sent.voice_preset_id === PICK.id, `sent ${JSON.stringify(result.sent)}`)

  // The returned audio: the review screen shows a player and the browser can load the clip.
  await page.getByRole('heading', { name: 'Listen to the voice' }).waitFor({ timeout: 20000 })
  result.review = true
  const player = page.getByLabel('Voice preview')
  await player.waitFor()
  const media = await player.evaluate(async (el) => {
    const a = el.tagName === 'AUDIO' ? el : el.querySelector('audio')
    if (!a) return { found: false }
    if (a.readyState < 1) await new Promise((r) => { a.addEventListener('loadedmetadata', r, { once: true }); setTimeout(r, 8000) })
    return { found: true, src: a.currentSrc || a.src, readyState: a.readyState, duration: a.duration }
  })
  result.audio = { ...media, served: audioServed }
  check(media.found && media.readyState >= 1 && audioServed > 0, `audio not loaded: ${JSON.stringify(result.audio)}`)

  check(result.female === 14 && result.male === 16, `cards: ${result.female} female, ${result.male} male`)
  check(
    result.playDisabled === result.playButtons || result.sampleControlsVerified === true,
    'sample buttons enabled without passing playback controls check',
  )
  check(result.selectedChecked && result.stillSelectedAfterTyping, 'the selected voice was not kept')
} catch (e) {
  problems.push(`browser step failed: ${String(e).split('\n')[0]}`)
} finally {
  await browser.close()
}
result.unexpected = unexpected
result.problems = problems
writeFileSync(outPath, JSON.stringify(result, null, 1))
console.log(`female=${result.female} male=${result.male} playDisabled=${result.playDisabled}/${result.playButtons} ` +
  `sent=${result.sent?.voice_preset_id ?? '-'} review=${result.review ?? false} audio=${result.audio?.served ?? 0} problems=${problems.length}`)
process.exit(problems.length ? 1 : 0)
