// Proves the fake microphone works in Chromium (T-592). Chromium only: WebKit has no fake-device flag.
// Run: npm run e2e -- --grep "@g-voice" --project=chromium-390 (lives in e2e/tests/ because testDir is there)
import { expect, test } from '@playwright/test'
import { grantMic, recordFor } from '../voice-helpers.ts'

test.describe('voice microphone', () => {
  test.use({ storageState: { cookies: [], origins: [] } })
  test.skip(({ browserName }) => browserName !== 'chromium', 'the fake microphone flags are Chromium only')

  test('the fake microphone records audio @g-voice', { tag: ['@g-voice', '@s-voice-mic'] }, async ({ page, context }, testInfo) => {
    const { engine, device } = testInfo.project.metadata as { engine: string; device: { id: string } }
    testInfo.annotations.push({ type: 'screen', description: 'voice-mic' })

    await grantMic(context)
    await page.goto('/login')
    const recording = await recordFor(page, 2)

    // The reporter (e2e/reporter/summary.ts) counts a run without a `checks` attachment as crashed,
    // so this run reports an empty check list instead.
    await testInfo.attach('checks', {
      body: JSON.stringify({ screen: 'voice-mic', group: 'voice', engine, device: device.id, loadFailure: null, results: [] }),
      contentType: 'application/json',
    })

    expect(recording.bytes, 'recorded bytes').toBeGreaterThan(1000)
    expect(recording.mimeType, 'recorded mime type').toContain('audio')
  })
})
