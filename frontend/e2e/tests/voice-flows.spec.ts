// Voice features end to end (T-595): ready-made voice, "Read it myself", voice cloning, the cap, 402, delete and layout.
// Real browser, real backend in MOCK mode. Chromium only (the fake microphone). Each test makes its own account so
// parallel workers never share a cap or a wallet.
// Run: see "Voice flows" in e2e/README.md (E2E_VOICE=1 npm run e2e -- --grep @g-voice --project=chromium-390)
import { execFileSync, spawnSync } from 'node:child_process'
import { mkdirSync } from 'node:fs'
import { expect, test, type BrowserContext, type Locator, type Page } from '@playwright/test'
import { login, SESSION_COOKIE } from '../support/api.ts'
import { BACKEND_DIR, BASE_URL, RESULTS_DIR } from '../support/env.ts'
import { makePng } from '../support/png.ts'

test.describe('voice flows', () => {
  test.use({ storageState: { cookies: [], origins: [] } })
  test.skip(({ browserName }) => browserName !== 'chromium', 'the fake microphone flags are Chromium only')
  // Opt-in: these flows need the voice backend recipe in e2e/README.md (sample clips, fast polling), not the layout seed.
  test.skip(!process.env.E2E_VOICE, 'set E2E_VOICE=1 and follow "Voice flows" in e2e/README.md')

  const DB_CONTAINER = process.env.E2E_DB_CONTAINER ?? 'avatar-db-1'
  const DB_NAME = process.env.E2E_DB_NAME ?? 'frameforge_e2e'
  const DB_URL = process.env.E2E_DATABASE_URL ?? `postgresql+psycopg://avatar:avatar_dev@127.0.0.1:5432/${DB_NAME}`
  const SHOTS = `${RESULTS_DIR}/voice`
  const PASSWORD = 'correct horse battery'

  type Account = { email: string; cookie: string }

  /** A fresh confirmed account with `credits`. Confirmed through the database (the log's link cannot be matched to an account when workers run in parallel). */
  async function makeAccount(context: BrowserContext, credits: number): Promise<Account> {
    const email = `e2e-voice-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`
    // The signup route allows only a few accounts an hour per address, so the account is a copy of the seeded one
    // (same password), already confirmed. Made with SQL in the e2e database only.
    execFileSync('docker', ['exec', DB_CONTAINER, 'psql', '-U', 'avatar', '-d', DB_NAME, '-c',
      `INSERT INTO users (id, name, email, password_hash, email_verified_at, created_at) SELECT md5(random()::text || clock_timestamp()::text), 'Voice Tester', '${email}', password_hash, now(), now() FROM users WHERE email = 'e2e-layout@example.com'`])
    if (credits > 0) {
      const r = spawnSync('uv', ['run', 'python', '-m', 'app.wallet.cli', 'grant', email, String(credits)], {
        cwd: BACKEND_DIR,
        env: { ...process.env, DATABASE_URL: DB_URL, AVATAR_ENV: 'development', USER_EMAIL: '', USER_EMAIL_PASSWORD: '' },
        encoding: 'utf8',
      })
      if (r.status !== 0) throw new Error(`grant failed: ${r.stderr}`)
    }
    const session = await login(email, PASSWORD)
    if (!session) throw new Error('cannot log in the new account')
    await context.addCookies([
      { name: SESSION_COOKIE, value: session.cookie, domain: new URL(BASE_URL).hostname, path: '/', expires: Math.floor(Date.now() / 1000) + 86400, httpOnly: true, secure: false, sameSite: 'Lax' },
    ])
    // Approving needs a banner (the mock backend has banners on), so every account gets one.
    const form = new FormData()
    form.set('name', 'Test banner')
    form.set('image', new Blob([makePng(640, 360, [40, 90, 200])], { type: 'image/png' }), 'banner.png')
    const banner = await fetch(`${BASE_URL}/api/v1/banners`, { method: 'POST', body: form, headers: { cookie: `${SESSION_COOKIE}=${session.cookie}` } })
    if (!banner.ok) throw new Error(`banner upload failed: ${banner.status}`)
    return { email, cookie: session.cookie }
  }

  const authed = (a: Account) => ({ cookie: `${SESSION_COOKIE}=${a.cookie}` })

  /** Opens /create and checks the mock guard and that the voice picker exists. */
  const formWarnings = new WeakMap<Page, string[]>()
  async function openCreate(page: Page) {
    const seen: string[] = []
    formWarnings.set(page, seen)
    page.on('console', (m) => {
      if (/cannot be a descendant of|cannot contain a nested/.test(m.text())) seen.push(m.text().slice(0, 120))
    })
    await page.goto('/create')
    await expect(page.getByText(/Mock mode/).first()).toBeVisible({ timeout: 20_000 })
    await expect(page.getByRole('heading', { name: 'Voice', exact: true })).toBeVisible()
  }

  async function fillBasics(page: Page, language: string, script: string) {
    await page.locator('input[type=file]').first().setInputFiles({ name: 'face.png', mimeType: 'image/png', buffer: Buffer.from(makePng(480, 480, [180, 120, 90])) })
    await page.getByLabel('Language').selectOption(language)
    await page.getByLabel('What should the person say?').fill(script)
  }

  /** Photo consent is the checkbox that is not about a voice. */
  async function tickPhotoConsent(page: Page) {
    await page.getByRole('checkbox', { name: /photo|permission|agreed|rights/i }).first().check()
  }

  /** The radio inside a card is visually hidden; the card's label is what a customer presses. */
  const pickVoice = async (page: Page, name: string) => {
    await page.locator('label').filter({ has: page.getByRole('radio', { name: new RegExp(`^${name}`) }) }).click()
    await expect(page.getByRole('radio', { name: new RegExp(`^${name}`) })).toBeChecked()
  }

  async function record(page: Page, seconds: number, scope: Page | Locator = page) {
    await scope.getByRole('button', { name: 'Start recording' }).click()
    await expect(scope.getByRole('timer')).toBeVisible()
    await page.waitForTimeout(seconds * 1000 + 300)
    await scope.getByRole('button', { name: 'Stop recording' }).click()
    await expect(scope.getByLabel('Your recording')).toBeVisible()
  }

  async function reachVideo(page: Page) {
    await expect(page.getByRole('heading', { name: 'Listen to the voice' })).toBeVisible({ timeout: 60_000 })
    await expect(page.getByLabel('Voice preview')).toBeVisible()
    const bannerCard = page.locator('label').filter({ has: page.getByRole('radio', { name: /Test banner/ }) })
    await bannerCard.click()
    await page.getByRole('button', { name: 'Approve and make video' }).click()
    await expect(page.getByRole('heading', { name: 'Your video is ready' })).toBeVisible({ timeout: 90_000 })
  }

  async function shot(page: Page, name: string, width: number) {
    mkdirSync(SHOTS, { recursive: true })
    await page.screenshot({ path: `${SHOTS}/${name}-${width}.png`, fullPage: true })
  }

  async function makeVoiceViaApi(a: Account, name: string): Promise<number> {
    // A WAV the mock provider accepts: 11 s of a 440 Hz tone (the mock fails a silent first second).
    const rate = 16000, n = rate * 11
    const buf = Buffer.alloc(44 + n * 2)
    buf.write('RIFF', 0); buf.writeUInt32LE(36 + n * 2, 4); buf.write('WAVEfmt ', 8); buf.writeUInt32LE(16, 16)
    buf.writeUInt16LE(1, 20); buf.writeUInt16LE(1, 22); buf.writeUInt32LE(rate, 24); buf.writeUInt32LE(rate * 2, 28)
    buf.writeUInt16LE(2, 32); buf.writeUInt16LE(16, 34); buf.write('data', 36); buf.writeUInt32LE(n * 2, 40)
    for (let i = 0; i < n; i++) buf.writeInt16LE(Math.round(Math.sin((2 * Math.PI * 440 * i) / rate) * 12000), 44 + i * 2)
    const cfg = (await (await fetch(`${BASE_URL}/api/v1/config`)).json()) as any
    const form = new FormData()
    form.set('name', name)
    form.set('voice_consent', 'true')
    form.set('voice_consent_version', cfg.voice_options.clone.consent_version)
    form.set('sample', new Blob([buf], { type: 'audio/wav' }), 'sample.wav')
    const res = await fetch(`${BASE_URL}/api/v1/my-voices`, { method: 'POST', body: form, headers: authed(a) })
    return res.status
  }

  async function listVoices(a: Account) {
    const res = await fetch(`${BASE_URL}/api/v1/my-voices`, { headers: authed(a) })
    return (await res.json()) as { voices: { id: string; name: string; status: string }[]; max_voices: number; used: number }
  }

  test('1 preset voice: play sample, make, approve, video @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    await makeAccount(context, 3000)
    await openCreate(page)
    await fillBasics(page, 'English', 'Hello, this is a short test of a ready-made voice.')
    await pickVoice(page, 'Choose a ready-made voice')
    await page.getByRole('button', { name: /Voice gender/i }).click()
    await page.getByRole('option', { name: /^Male/ }).click()
    const maleVoicesBox = page.getByRole('radiogroup', { name: 'Male voices' })
    expect(await maleVoicesBox.locator('label').count()).toBeGreaterThan(0)
    const sampleRes = page.waitForResponse((r) => r.url().includes('/api/v1/voice-presets/') && r.url().includes('/sample'))
    await maleVoicesBox.getByRole('button', { name: /^Play the .* sample$/ }).first().click()
    const res = await sampleRes
    expect(res.status()).toBe(200)
    expect(res.headers()['content-type']).toContain('audio')
    await expect(
      maleVoicesBox
        .getByRole('button', { name: /^Stop the .* sample$/ })
        .or(maleVoicesBox.getByRole('button', { name: /^Replay the .* sample$/ }))
        .or(maleVoicesBox.getByRole('button', { name: /^Play the .* sample$/ })),
    ).toBeVisible()
    await expect(page.getByRole('alert').filter({ hasText: /sample/i })).toHaveCount(0)
    await maleVoicesBox.locator('label').first().click()
    await tickPhotoConsent(page)
    const jobRes = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST')
    await page.getByRole('button', { name: /^Make my voice/ }).click()
    const job = await (await jobRes).json()
    expect(job.voice_kind).toBe('preset')
    expect(job.voice_preset_id).toBeTruthy()
    await reachVideo(page)
  })

  test('2 spoken script in Punjabi: record 3 s, consent, review with audio @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    await makeAccount(context, 3000)
    await openCreate(page)
    await fillBasics(page, 'Punjabi', 'ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਇਹ ਮੇਰੀ ਆਵਾਜ਼ ਹੈ।')
    await pickVoice(page, 'Read it myself')
    await record(page, 3)
    await page.getByRole('checkbox', { name: /my own voice/i }).check()
    await tickPhotoConsent(page)
    await page.getByRole('button', { name: /^Make my voice/ }).click()
    await expect(page.getByRole('heading', { name: 'Listen to the voice' })).toBeVisible({ timeout: 60_000 })
    await expect(page.getByLabel('Voice preview')).toBeVisible()
    const src = await page.getByLabel('Voice preview').getAttribute('src')
    expect(src).toBeTruthy()
    const audio = await page.request.get(src!)
    expect(audio.status()).toBe(200)
  })

  test('3 clone: record 11 s, ready, select, English job, video @g-voice', { tag: ['@g-voice'] }, async ({ page, context }, testInfo) => {
    test.setTimeout(240_000)
    const a = await makeAccount(context, 3000)
    await openCreate(page)
    await pickVoice(page, 'My voices')
    await page.getByRole('button', { name: 'Record a new voice' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Name this voice').fill('My test voice')
    await record(page, 11, dialog)
    await dialog.getByRole('checkbox', { name: /my own voice/i }).check()
    await dialog.getByRole('button', { name: /^Make this voice for/ }).click()
    // The mock clone fails when the first second of the recording is silent. Report what the Chromium fake mic does.
    const ready = dialog.getByText('Your voice is ready')
    const failed = dialog.getByText('We could not copy your voice')
    await expect(ready.or(failed)).toBeVisible({ timeout: 25_000 })
    if (await failed.isVisible()) {
      const detail = await dialog.locator('[role=alert], [class*=banner]').allTextContents()
      testInfo.annotations.push({ type: 'clone-failed', description: `mock clone refused the fake-mic recording: ${detail.join(' | ')}` })
      await shot(page, 'clone-failed', page.viewportSize()!.width)
    }
    await expect(ready, 'the mock clone should accept the fake-mic recording').toBeVisible()
    await dialog.getByRole('button', { name: 'Done' }).click()
    // Reopening gives an empty form, not the old "ready" screen.
    await page.getByRole('button', { name: 'Record a new voice' }).click()
    const again = page.getByRole('dialog', { name: 'Make a copy of your voice' })
    await expect(again.getByLabel('Name this voice')).toHaveValue('')
    await expect(again.getByRole('button', { name: 'Start recording' })).toBeVisible()
    await expect(again.getByText('Your voice is ready')).toHaveCount(0)
    await expect(again.getByRole('checkbox')).not.toBeChecked()
    await again.getByRole('button', { name: 'Cancel' }).click()
    await expect(again).toHaveCount(0)
    const mine = await listVoices(a)
    expect(mine.voices.map((v) => v.status)).toEqual(['ready'])
    await expect(page.getByLabel('My voice', { exact: true })).toContainText('My test voice')
    await fillBasics(page, 'English', 'Hello, this is my own cloned voice speaking.')
    await tickPhotoConsent(page)
    const jobRes = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST')
    await page.getByRole('button', { name: /^Make my voice/ }).click()
    expect((await (await jobRes).json()).voice_kind).toBe('my_voice')
    await reachVideo(page)
    expect(formWarnings.get(page), 'nested form console warnings').toEqual([])
  })

  // Same as 3 from "voice is ready" on: the voice is made through the API, because the dialog's own submit is broken (see test 3).
  test('3b clone voice made by API: select it, English job, video @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    test.setTimeout(240_000)
    const a = await makeAccount(context, 3000)
    expect(await makeVoiceViaApi(a, 'Api voice')).toBe(202)
    await expect.poll(async () => (await listVoices(a)).voices[0]?.status, { timeout: 60_000 }).toBe('ready')
    await openCreate(page)
    await fillBasics(page, 'English', 'Hello, this is my own cloned voice speaking.')
    await pickVoice(page, 'My voices')
    await expect(page.getByLabel('My voice', { exact: true })).toContainText('Api voice')
    const preview = page.waitForResponse((r) => r.url().includes('/preview'))
    await page.getByRole('button', { name: 'Play the Api voice preview' }).first().click()
    expect((await preview).status()).toBe(200)
    await tickPhotoConsent(page)
    const jobRes = page.waitForResponse((r) => r.url().endsWith('/api/v1/jobs') && r.request().method() === 'POST')
    await page.getByRole('button', { name: /^Make my voice/ }).click()
    expect((await (await jobRes).json()).voice_kind).toBe('my_voice')
    await reachVideo(page)
  })

  test('3c clone: a double press on "Make this voice" sends one POST and takes 150 credits once @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    const a = await makeAccount(context, 3000)
    const balance = async () => ((await (await fetch(`${BASE_URL}/api/v1/wallet`, { headers: authed(a) })).json()) as { balance_credits: number }).balance_credits
    const before = await balance()
    const posts: string[] = []
    page.on('request', (r) => { if (r.url().endsWith('/api/v1/my-voices') && r.method() === 'POST') posts.push(r.url()) })
    await openCreate(page)
    await pickVoice(page, 'My voices')
    await page.getByRole('button', { name: 'Record a new voice' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Name this voice').fill('Double voice')
    await record(page, 11, dialog)
    await dialog.getByRole('checkbox', { name: /my own voice/i }).check()
    await dialog.getByRole('button', { name: /^Make this voice for/ }).dblclick()
    await expect(dialog.getByText('Your voice is ready')).toBeVisible({ timeout: 40_000 })
    await page.waitForTimeout(1000)
    expect(posts, 'POST /my-voices count').toHaveLength(1)
    expect((await listVoices(a)).used).toBe(1)
    expect(before - (await balance()), 'credits taken').toBe(150)
  })

  test('4 cap: five voices disable the record button with its reason @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    test.setTimeout(180_000)
    const a = await makeAccount(context, 3000)
    for (let i = 1; i <= 5; i++) expect(await makeVoiceViaApi(a, `Voice ${i}`), `voice ${i} created`).toBe(202)
    expect((await listVoices(a)).used).toBe(5)
    await openCreate(page)
    await pickVoice(page, 'My voices')
    const record = page.getByRole('button', { name: 'Record a new voice' })
    await expect(record).toBeDisabled()
    await expect(page.getByText(/You have 5 voices, the most an account can keep/)).toBeVisible()
    // The server agrees: a sixth is refused.
    expect(await makeVoiceViaApi(a, 'Voice 6')).toBe(422)
  })

  test('5 fewer than 150 credits: the clone shows the 402 message @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    const a = await makeAccount(context, 100)
    await openCreate(page)
    await pickVoice(page, 'My voices')
    await page.getByRole('button', { name: 'Record a new voice' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.getByLabel('Name this voice').fill('Poor voice')
    await record(page, 11, dialog)
    await dialog.getByRole('checkbox', { name: /my own voice/i }).check()
    const post = page.waitForResponse((r) => r.url().endsWith('/api/v1/my-voices') && r.request().method() === 'POST')
    await dialog.getByRole('button', { name: /^Make this voice for/ }).click()
    expect((await post).status()).toBe(402)
    await expect(dialog.getByText(/credits/i).filter({ hasText: /100|150|enough/i }).first()).toBeVisible()
    expect((await listVoices(a)).used).toBe(0)
    await shot(page, 'clone-402', page.viewportSize()!.width)
    expect(formWarnings.get(page), 'nested form console warnings').toEqual([])
  })

  test('5b fewer than 150 credits: the server answers 402 with its message (API) @g-voice', { tag: ['@g-voice'] }, async ({ context }) => {
    const a = await makeAccount(context, 100)
    expect(await makeVoiceViaApi(a, 'Poor voice')).toBe(402)
    expect((await listVoices(a)).used).toBe(0)
  })

  test('6 delete: confirm, voice disappears, cap frees @g-voice', { tag: ['@g-voice'] }, async ({ page, context }) => {
    test.setTimeout(180_000)
    const a = await makeAccount(context, 3000)
    for (let i = 1; i <= 5; i++) expect(await makeVoiceViaApi(a, `Voice ${i}`)).toBe(202)
    await openCreate(page)
    await pickVoice(page, 'My voices')
    await expect(page.getByRole('button', { name: 'Record a new voice' })).toBeDisabled()
    await page.getByRole('button', { name: 'Delete Voice 3' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Delete voice' }).click()
    await expect(page.getByRole('button', { name: 'Delete Voice 3' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Record a new voice' })).toBeEnabled()
    await expect(page.getByText('Your saved voices (4 of 5)')).toBeVisible()
    const after = await listVoices(a)
    expect(after.used).toBe(4)
    expect(after.voices.map((v) => v.name)).not.toContain('Voice 3')
  })

  test('7 layout: picker and clone dialog, no sideways scroll, controls at least 44 px @g-voice', { tag: ['@g-voice'] }, async ({ page, context }, testInfo) => {
    await makeAccount(context, 3000)
    const width = (testInfo.project.metadata as { device: { width: number } }).device.width
    const sideways = () => page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }))
    const small = (scope: Page | ReturnType<Page['getByRole']>) =>
      (scope as Page).locator('button:visible, input:not([type=hidden]):visible, select:visible, textarea:visible, a:visible').evaluateAll((els) =>
        els
          .map((el) => {
            const box = (el as HTMLElement).getBoundingClientRect()
            let h = box.height
            // a checkbox or radio counts as its label
            if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
              const label = el.closest('label') ?? (el.id ? document.querySelector(`label[for="${el.id}"]`) : null)
              if (label) h = label.getBoundingClientRect().height
            }
            if (el instanceof HTMLInputElement && el.type === 'file') return null
            return h < 44 ? `${el.tagName.toLowerCase()} "${(el.textContent || (el as HTMLInputElement).value || el.getAttribute('aria-label') || el.getAttribute('name') || '').trim().slice(0, 40)}" ${Math.round(h)}px` : null
          })
          .filter(Boolean),
      )

    await openCreate(page)
    await pickVoice(page, 'Choose a ready-made voice')
    await shot(page, 'picker-preset', width)
    const presetSmall = await small(page.locator('form'))
    await pickVoice(page, 'My voices')
    await expect(page.getByRole('button', { name: 'Record a new voice' })).toBeVisible()
    await shot(page, 'picker-mine', width)
    await page.getByRole('button', { name: 'Record a new voice' }).click()
    const dialog = page.getByRole('dialog')
    await expect(dialog).toBeVisible()
    await page.waitForTimeout(300)
    await shot(page, 'clone-dialog', width)
    const dialogSmall = await small(dialog as unknown as Page)
    const s = await sideways()
    expect.soft(s.sw, `page scrollWidth ${s.sw} vs clientWidth ${s.cw}`).toBeLessThanOrEqual(s.cw)
    const dialogOverflow = await dialog.evaluate((el) => ({ sw: el.scrollWidth, cw: el.clientWidth }))
    expect.soft(dialogOverflow.sw, `dialog scrollWidth ${dialogOverflow.sw} vs clientWidth ${dialogOverflow.cw}`).toBeLessThanOrEqual(dialogOverflow.cw)
    expect.soft(formWarnings.get(page), 'nested form console warnings').toEqual([])
    expect.soft(presetSmall, 'controls under 44 px in the picker (preset)').toEqual([])
    expect.soft(dialogSmall, 'controls under 44 px in the clone dialog').toEqual([])
  })
})
