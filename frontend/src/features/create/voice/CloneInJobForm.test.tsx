import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createJob, createMyVoice, getMyVoice, getWallet, listMyVoices, type Config, type MyVoice } from '../../../api/client'
import { JobForm } from '../JobForm'

vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  createJob: vi.fn(),
  createMyVoice: vi.fn(),
  getMyVoice: vi.fn(),
  listMyVoices: vi.fn(),
  getWallet: vi.fn(),
}))

const config: Config = {
  provider: 'mock', max_audio_seconds: 60, max_script_chars: 200, max_image_mb: 5, languages: ['English'],
  credits_per_second: 20, voice_price_credits: 10, payments: 'mock', razorpay_key_id: null,
  min_purchase_credits: 1000, max_purchase_credits: 10000, payment_fee_bps: 200, payment_fee_gst_bps: 0,
  support_email: null, consent_version: '2026-11-17', consent_text: 'I have permission.', daily_video_limit: 50,
  banners_enabled: true,
  voice_options: {
    presets: [], sample_texts: {},
    spoken: { languages: [], consent_text: 'x', consent_version: 'v1', max_seconds: 3 },
    clone: {
      consent_text: 'This is my own voice and I agree.', consent_version: 'cv1', languages: ['English'], max_seconds: 30,
      max_voices: 5, min_seconds: 1, price_credits: 150, sample_texts: { English: 'Welcome to our store.' },
    },
  },
}

const cloning: MyVoice = { id: 'n', name: 'Mine', status: 'cloning', languages: ['English'], failure_reason: null, created_at: '2026-11-18T00:00:00Z' }

class FakeRecorder {
  static isTypeSupported = (m: string) => m === 'audio/webm'
  state = 'inactive'
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  start() { this.state = 'recording' }
  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['abc'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

beforeEach(() => {
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
  })
  URL.createObjectURL = vi.fn(() => 'blob:test')
  URL.revokeObjectURL = vi.fn()
  vi.mocked(getWallet).mockResolvedValue({ available_credits: 500, reserved_credits: 0, balance_credits: 500 })
  vi.mocked(listMyVoices).mockResolvedValue({ voices: [], max_voices: 5, used: 0 })
  vi.mocked(getMyVoice).mockResolvedValue(cloning)
  vi.mocked(createMyVoice).mockResolvedValue(cloning)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('clone dialog inside the job form (T-595)', () => {
  it('R-93 submitting the clone dialog starts the clone, never the video job, and its DOM is outside the job form', async () => {
    const user = userEvent.setup()
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const { container } = render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <JobForm config={config} onCreated={vi.fn()} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    // The job form is fully filled in, so a submit that leaked to it would call createJob.
    await user.upload(screen.getByLabelText(/upload a photo/i), new File([new Uint8Array(10)], 'face.jpg', { type: 'image/jpeg' }))
    await user.type(screen.getByLabelText(/what should the person say/i), 'Hello')
    await user.click(screen.getByRole('checkbox', { name: 'I have permission.' }))

    await user.click(screen.getByRole('radio', { name: /My voices/ }))
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    const dialog = await screen.findByRole('dialog', { name: 'Make a copy of your voice' })
    const jobForm = container.querySelector('form') as HTMLFormElement
    expect(jobForm.contains(dialog)).toBe(false)
    expect(dialog.closest('form')).not.toBe(jobForm)
    expect(document.querySelectorAll('form form').length).toBe(0)

    await user.type(within(dialog).getByLabelText('Name this voice'), 'Mine')
    await user.click(within(dialog).getByRole('button', { name: 'Start recording' }))
    await within(dialog).findByRole('timer')
    await act(async () => { await new Promise((r) => setTimeout(r, 1100)) })
    await user.click(within(dialog).getByRole('button', { name: 'Stop recording' }))
    await user.click(within(dialog).getByRole('checkbox'))
    await user.click(within(dialog).getByRole('button', { name: /Make this voice for 150 credits/ }))

    await waitFor(() =>
      expect(createMyVoice).toHaveBeenCalledWith('Mine', expect.any(Blob), 'cv1', expect.any(String)),
    )
    expect(createJob).not.toHaveBeenCalled()
  })
})
