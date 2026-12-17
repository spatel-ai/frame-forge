import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  createMyVoice,
  deleteMyVoice,
  getMyVoice,
  getWallet,
  listMyVoices,
  type MyVoice,
  type MyVoices,
} from '../../../api/client'
import { myVoicesRefetchInterval } from './myVoices'
import type { VoiceChoice, VoiceOptions } from './types'
import { VoicePicker } from './VoicePicker'

vi.mock('../../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/client')>()),
  listMyVoices: vi.fn(),
  createMyVoice: vi.fn(),
  getMyVoice: vi.fn(),
  deleteMyVoice: vi.fn(),
  getWallet: vi.fn(),
}))

const clone = {
  consent_text: 'This is my own voice and I agree.',
  consent_version: 'cv1',
  languages: ['English', 'Hindi'],
  max_seconds: 30,
  max_voices: 5,
  min_seconds: 2,
  price_credits: 150,
  sample_texts: { English: 'Welcome to our store.' },
}
const options: VoiceOptions = {
  presets: [],
  sample_texts: {},
  spoken: { languages: [], consent_text: 'x', consent_version: 'v1', max_seconds: 3 },
  clone,
}

const voice = (over: Partial<MyVoice>): MyVoice => ({
  id: 'v1',
  name: 'Shop voice',
  status: 'ready',
  languages: ['English', 'Hindi'],
  failure_reason: null,
  created_at: '2026-11-18T00:00:00Z',
  ...over,
})
const list = (voices: MyVoice[], used = voices.length): MyVoices => ({ voices, max_voices: 5, used })

class FakeRecorder {
  static isTypeSupported = (m: string) => m === 'audio/webm'
  state = 'inactive'
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  start() {
    this.state = 'recording'
  }
  pause() {
    this.state = 'paused'
    this.ondataavailable?.({ data: new Blob(['part1-'], { type: 'audio/webm' }) })
  }
  resume() {
    this.state = 'recording'
  }
  requestData() {
    if (this.state === 'recording') {
      this.ondataavailable?.({ data: new Blob(['part2'], { type: 'audio/webm' }) })
    }
  }
  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['abc'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}
const play = vi.fn().mockResolvedValue(undefined)

function renderPicker(opts: VoiceOptions = options, language = 'English', onChoice: (c: VoiceChoice | null) => void = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <VoicePicker options={opts} language={language} script="My script" onChange={onChoice} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { client, onChoice, user: userEvent.setup() }
}

const chooseMine = (user: ReturnType<typeof userEvent.setup>) => user.click(screen.getByRole('radio', { name: /My voices/ }))

/** Records for `seconds` of fake time, then stops. */
async function record(user: ReturnType<typeof userEvent.setup>, seconds: number) {
  await user.click(screen.getByRole('button', { name: 'Start recording' }))
  await screen.findByRole('timer')
  await act(async () => {
    await new Promise((r) => setTimeout(r, seconds * 1000 + 100))
  })
  if (screen.queryByRole('button', { name: 'Stop recording' })) await user.click(screen.getByRole('button', { name: 'Stop recording' }))
  await screen.findByRole('button', { name: 'Record again' })
}

beforeEach(() => {
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
  })
  vi.stubGlobal('Audio', class { play = play; pause = vi.fn(); onended = null })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, blob: async () => new Blob(['wav']) }))
  vi.mocked(getWallet).mockResolvedValue({ available_credits: 500, reserved_credits: 0, balance_credits: 500 })
  vi.mocked(listMyVoices).mockResolvedValue(list([voice({})]))
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('My voices (T-593)', () => {
  it('R-93 hidden when clone is null', () => {
    renderPicker({ ...options, clone: null })
    expect(screen.queryByRole('radio', { name: /My voices/ })).toBeNull()
    expect(listMyVoices).not.toHaveBeenCalled()
  })

  it('R-93 shown only for clone languages', () => {
    renderPicker({ ...options, clone: { ...clone, languages: ['English'] } }, 'Hindi')
    expect(screen.queryByRole('radio', { name: /My voices/ })).toBeNull()
  })

  it('R-93 the option is shown for a clone language and a ready voice is chosen', async () => {
    const onChoice = vi.fn()
    const { user } = renderPicker(options, 'English', onChoice)
    await chooseMine(user)
    expect(await screen.findByRole('option', { name: 'Shop voice' })).not.toBeNull()
    await waitFor(() => expect(onChoice).toHaveBeenLastCalledWith({ kind: 'my_voice', myVoiceId: 'v1' }))
    await user.click(screen.getAllByRole('button', { name: 'Play the Shop voice preview' })[0])
    await waitFor(() => expect(play).toHaveBeenCalled())
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v1/my-voices/v1/preview')
  })

  it('R-93 the list renders each status and only ready voices can be chosen', async () => {
    vi.mocked(listMyVoices).mockResolvedValue(
      list([
        voice({ id: 'a', name: 'Ready one' }),
        voice({ id: 'b', name: 'Busy one', status: 'cloning' }),
        voice({ id: 'c', name: 'Broken one', status: 'failed', failure_reason: 'Too noisy.' }),
        voice({ id: 'd', name: 'Review one', status: 'needs_review' }),
      ]),
    )
    const { user } = renderPicker()
    await chooseMine(user)
    const items = await screen.findAllByRole('listitem')
    expect(items).toHaveLength(4)
    expect(within(items[0]).getByText('Ready')).not.toBeNull()
    expect(within(items[1]).getByText('Being made')).not.toBeNull()
    expect(within(items[2]).getByText('Could not be made')).not.toBeNull()
    expect(within(items[3]).getByText('Being checked')).not.toBeNull()
    expect(screen.getAllByRole('option')).toHaveLength(1)
  })

  it('R-93 empty state with the record action when no voice is ready', async () => {
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    const { user } = renderPicker()
    await chooseMine(user)
    expect(await screen.findByText('Make a copy of your voice')).not.toBeNull()
    expect((screen.getByRole('button', { name: 'Record a new voice' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('R-93 the record button is disabled at the cap, using max_voices from the server', async () => {
    vi.mocked(listMyVoices).mockResolvedValue(list([voice({})], 5))
    const { user } = renderPicker()
    await chooseMine(user)
    const btn = (await screen.findByRole('button', { name: 'Record a new voice' })) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(screen.getByText(/the most an account can keep/)).not.toBeNull()
  })

  it('R-93 the dialog blocks submit without a name, a long enough sample and consent', async () => {
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    const { user } = renderPicker()
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    expect(screen.getByText('Making a copy of your voice costs 150 credits.')).not.toBeNull()
    expect(await screen.findByText('Your balance: 500 credits.')).not.toBeNull()
    expect((screen.getByRole('checkbox') as HTMLInputElement).checked).toBe(false)
    const submit = screen.getByRole('button', { name: /Make this voice for 150 credits/ })
    await user.click(submit)
    expect(createMyVoice).not.toHaveBeenCalled()
    expect(screen.getByText(/Give the voice a name/)).not.toBeNull()
    expect(screen.getByText(/Record your voice reading the paragraph/)).not.toBeNull()
    expect(screen.getByText(/Tick the box to confirm/)).not.toBeNull()
    // Too short: stopped at once, under min_seconds.
    await user.type(screen.getByLabelText('Name this voice'), 'Mine')
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await user.click(await screen.findByRole('button', { name: 'Stop recording' }))
    expect((await screen.findAllByText(/under 2 seconds/)).length).toBeGreaterThan(0)
    await user.click(screen.getByRole('checkbox'))
    await user.click(submit)
    expect(createMyVoice).not.toHaveBeenCalled()
  })

  async function submitClone(user: ReturnType<typeof userEvent.setup>) {
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    await user.type(screen.getByLabelText('Name this voice'), 'Mine')
    await record(user, 2)
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))
  }

  it('R-93 polling ready selects the voice and refreshes the wallet and the list', async () => {
    const { user, onChoice } = renderPicker()
    vi.mocked(createMyVoice).mockResolvedValue(voice({ id: 'new', name: 'Mine', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValueOnce(voice({ id: 'new', name: 'Mine', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValue(voice({ id: 'new', name: 'Mine', status: 'ready' }))
    await submitClone(user)
    expect(createMyVoice).toHaveBeenCalledWith('Mine', expect.any(Blob), 'cv1', expect.any(String))
    expect(await screen.findByText(/This can take a minute/)).not.toBeNull()
    vi.mocked(listMyVoices).mockResolvedValue(list([voice({ id: 'new', name: 'Mine' })]))
    expect(await screen.findByText('Your voice is ready', {}, { timeout: 5000 })).not.toBeNull()
    expect(getMyVoice).toHaveBeenCalledWith('new')
    expect(vi.mocked(getWallet).mock.calls.length).toBeGreaterThan(1)
    await waitFor(() => expect(onChoice).toHaveBeenLastCalledWith({ kind: 'my_voice', myVoiceId: 'new' }))
  }, 15000)

  it('R-93 polling failed shows the server reason and makes no claim about credits', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockResolvedValue(voice({ id: 'new', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValue(voice({ id: 'new', status: 'failed', failure_reason: 'The recording was too noisy.' }))
    await submitClone(user)
    expect(await screen.findByText('We could not copy your voice')).not.toBeNull()
    expect(screen.getByText(/too noisy/)).not.toBeNull()
    expect(screen.queryByText(/credits were returned/)).toBeNull()
  }, 15000)

  it('R-93 polling failed without a reason uses neutral text and points to the wallet', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockResolvedValue(voice({ id: 'new', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValue(voice({ id: 'new', status: 'failed', failure_reason: null }))
    await submitClone(user)
    expect(await screen.findByText(/See your wallet for any credits returned/)).not.toBeNull()
    expect(screen.queryByText(/were returned\./)).toBeNull()
  }, 15000)

  it('R-93 polling needs_review shows the server message, not a fixed credits claim', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockResolvedValue(voice({ id: 'new', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValue(voice({ id: 'new', status: 'needs_review', failure_reason: 'Staff are checking it.' }))
    await submitClone(user)
    expect(await screen.findByText('We are checking this voice')).not.toBeNull()
    expect(screen.getByText('Staff are checking it.')).not.toBeNull()
    expect(screen.queryByText(/credits are safe/i)).toBeNull()
  }, 15000)

  it('R-93 an unknown outcome (network error) never says nothing was charged and refreshes the voices', async () => {
    const { NetworkError } = await vi.importActual<typeof import('../../../api/client')>('../../../api/client')
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockRejectedValue(new NetworkError())
    await submitClone(user)
    expect(await screen.findByText(/could not confirm whether your voice copy started/)).not.toBeNull()
    expect(screen.queryByText(/Nothing was charged/)).toBeNull()
    expect(vi.mocked(listMyVoices).mock.calls.length).toBeGreaterThan(1)
  }, 15000)

  it('R-93 a 4xx refusal still says nothing was charged; a 500 does not', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockRejectedValue(new ApiError(500, 'Server broke.', 'server_error'))
    await submitClone(user)
    expect(await screen.findByText(/could not confirm whether your voice copy started/)).not.toBeNull()
    expect(screen.queryByText(/Nothing was charged/)).toBeNull()
  }, 15000)

  it('R-93 a 4xx refusal says nothing was charged', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockRejectedValue(new ApiError(400, 'Bad thing.', 'other_refusal'))
    await submitClone(user)
    expect(await screen.findByText(/Bad thing\. Nothing was charged\./)).not.toBeNull()
  }, 15000)

  it('R-93 polling stops when getMyVoice errors, and a 404 says the voice is gone', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockResolvedValue(voice({ id: 'new', status: 'cloning' }))
    vi.mocked(getMyVoice).mockRejectedValue(new ApiError(404, 'Not found.', 'not_found'))
    await submitClone(user)
    expect((await screen.findAllByText('This voice is no longer available.')).length).toBeGreaterThan(0)
    const calls = vi.mocked(getMyVoice).mock.calls.length
    await new Promise((r) => setTimeout(r, 2600))
    expect(vi.mocked(getMyVoice).mock.calls.length).toBe(calls)
  }, 15000)

  it('R-93 reopening the dialog after success shows an empty form', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockResolvedValue(voice({ id: 'new', name: 'Mine', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValue(voice({ id: 'new', name: 'Mine', status: 'ready' }))
    await submitClone(user)
    expect(await screen.findByText('Your voice is ready', {}, { timeout: 5000 })).not.toBeNull()
    await user.click(screen.getByRole('button', { name: 'Done' }))
    await waitFor(() => expect(screen.queryByText('Your voice is ready')).toBeNull())
    await user.click(await screen.findByRole('button', { name: /Record a new voice/ }))
    expect((screen.getByLabelText('Name this voice') as HTMLInputElement).value).toBe('')
    expect(screen.queryByText('Your voice is ready')).toBeNull()
  }, 15000)

  it('R-93 closing the dialog mid-recording stops the microphone tracks', async () => {
    const stopTrack = vi.fn()
    vi.mocked(navigator.mediaDevices.getUserMedia).mockResolvedValue({ getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream)
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    const { user } = renderPicker()
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await screen.findByRole('button', { name: 'Stop recording' })
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(stopTrack).toHaveBeenCalled())
  })

  it('R-93 a pending microphone request that resolves after the dialog closed does not record', async () => {
    const stopTrack = vi.fn()
    let resolve!: (s: MediaStream) => void
    vi.mocked(navigator.mediaDevices.getUserMedia).mockReturnValue(new Promise((r) => (resolve = r)))
    const started = vi.spyOn(FakeRecorder.prototype, 'start')
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    const { user } = renderPicker()
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    await act(async () => resolve({ getTracks: () => [{ stop: stopTrack }] } as unknown as MediaStream))
    expect(stopTrack).toHaveBeenCalled()
    expect(started).not.toHaveBeenCalled()
  })

  it.each([
    ['402 insufficient_credits shows the shortfall and Add credits', new ApiError(402, 'You need 150 credits and have 20.', 'insufficient_credits'), /You need 150 credits and have 20/],
    ['403 email_not_verified', new ApiError(403, 'Confirm your email first.', 'email_not_verified'), /Confirm your email first\./],
    ['422 voice_limit_reached', new ApiError(422, 'You already have 5 voices.', 'voice_limit_reached'), /You already have 5 voices/],
  ])('R-93 %s', async (_t, err, text) => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockRejectedValue(err)
    await submitClone(user)
    expect((await screen.findAllByText(text)).length).toBeGreaterThan(0)
    if (err.status === 402) expect(screen.getByRole('link')).not.toBeNull()
  }, 15000)

  it('R-93 delete asks first, then calls DELETE and refreshes the list', async () => {
    const { user } = renderPicker()
    await chooseMine(user)
    vi.mocked(deleteMyVoice).mockResolvedValue(undefined)
    await user.click(await screen.findByRole('button', { name: 'Delete Shop voice' }))
    expect(screen.getByText(/Deleting removes your copy here. Our voice provider may keep its copy/)).not.toBeNull()
    expect(deleteMyVoice).not.toHaveBeenCalled()
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    await user.click(screen.getByRole('button', { name: 'Delete voice' }))
    await waitFor(() => expect(vi.mocked(deleteMyVoice).mock.calls[0][0]).toBe('v1'))
    await waitFor(() => expect(vi.mocked(listMyVoices).mock.calls.length).toBeGreaterThan(1))
  })

  it('R-93 double-clicking submit while cloning is in flight sends only one request', async () => {
    let resolveCreate!: (v: MyVoice) => void
    vi.mocked(createMyVoice).mockReturnValue(new Promise((r) => (resolveCreate = r)))
    const { user } = renderPicker()
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    await user.type(screen.getByLabelText('Name this voice'), 'Mine')
    await record(user, 2)
    await user.click(screen.getByRole('checkbox'))
    const submit = screen.getByRole('button', { name: /Make this voice for 150 credits/ }) as HTMLButtonElement
    await user.click(submit)
    expect(submit.disabled).toBe(true)
    expect(screen.getByText('Creating voice…')).not.toBeNull()
    await user.click(submit)
    expect(createMyVoice).toHaveBeenCalledTimes(1)
    await act(async () => resolveCreate(voice({ id: 'new', name: 'Mine', status: 'ready' })))
  }, 15000)

  it('R-93 live highlights spoken words and blocks incomplete script even when duration passes', async () => {
    let lastSpeech: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class FakeSpeechRecognition {
      continuous = false
      interimResults = false
      lang = ''
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null = null
      onerror: ((e: { error: string }) => void) | null = null
      onend: (() => void) | null = null
      start() {
        lastSpeech = this
      }
      stop() {}
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', FakeSpeechRecognition)

    const { user } = renderPicker()
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    expect(screen.getByText('Spoken: 0 of 4 words')).not.toBeNull()

    await user.type(screen.getByLabelText('Name this voice'), 'Mine')
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await screen.findByRole('timer')
    expect(screen.getByText('Welcome').className).toMatch(/wordCurrent/)
    expect(screen.getByText('to').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText('our').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText('store.').className).not.toMatch(/wordCurrent/)

    // Emit partial speech ("Welcome to"): only 2 of 4 words highlighted.
    await act(async () => {
      lastSpeech?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Welcome to' } }],
      })
    })
    expect(screen.getByText('Spoken: 2 of 4 words')).not.toBeNull()
    expect(screen.getByText('Welcome').className).toMatch(/wordSpoken/)
    expect(screen.getByText('Welcome').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText('Welcome').getAttribute('data-word')).toBe('Welcome')
    expect(screen.getByText('to').className).toMatch(/wordSpoken/)
    expect(screen.getByText('to').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText('our').className).toMatch(/wordCurrent/)
    expect(screen.getByText('our').className).not.toMatch(/wordSpoken/)
    expect(screen.getByText('store.').className).not.toMatch(/wordSpoken/)
    expect(screen.getByText('store.').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText('store.').getAttribute('data-word')).toBe('store.')

    // Chrome revises the interim transcript before finalizing: underline stays on "our" and spoken highlights remain.
    await act(async () => {
      lastSpeech?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Welcome' } }],
      })
    })
    expect(screen.getByText('Welcome').className).toMatch(/wordSpoken/)
    expect(screen.getByText('to').className).toMatch(/wordSpoken/)
    expect(screen.getByText('our').className).toMatch(/wordCurrent/)
    expect(screen.getByText('store.').className).not.toMatch(/wordCurrent/)

    // Wait >= min_seconds (2s) and stop without finishing the script.
    await act(async () => {
      await new Promise((r) => setTimeout(r, 2100))
    })
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    await screen.findByRole('button', { name: 'Record again' })
    expect(screen.getByText('Welcome').className).toMatch(/wordSpoken/)
    expect(screen.getByText('to').className).toMatch(/wordSpoken/)
    expect(screen.getByText('our').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText(/Read the complete script aloud before submitting \(2 of 4 words spoken\)/)).not.toBeNull()
    expect(screen.getByRole('region', { name: 'Your recording' })).not.toBeNull()

    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))
    expect(createMyVoice).not.toHaveBeenCalled()

    // Re-record and speak the full script -> submission succeeds.
    await user.click(screen.getByRole('button', { name: 'Record again' }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await screen.findByRole('timer')
    await act(async () => {
      lastSpeech?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Welcome to our store' } }],
      })
      await new Promise((r) => setTimeout(r, 2100))
    })
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(screen.getByText('All script words spoken.')).not.toBeNull()

    vi.mocked(createMyVoice).mockResolvedValueOnce(voice({ id: 'new', name: 'Mine', status: 'ready' }))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))
    await waitFor(() => expect(createMyVoice).toHaveBeenCalledTimes(1))
  }, 15000)

  it('R-93 shows honest unsupported notice when SpeechRecognition is unavailable', async () => {
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    const { user } = renderPicker()
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    expect(screen.getByText(/Live word highlighting is unavailable in this browser/)).not.toBeNull()
  })

  it('R-93 re-enables the clone button on API failure so the user can retry', async () => {
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockRejectedValueOnce(new ApiError(500, 'Server error', 'server_error'))
    await submitClone(user)
    const submit = (await screen.findByRole('button', { name: /Make this voice for 150 credits/ })) as HTMLButtonElement
    expect(submit.disabled).toBe(false)
  }, 15000)

  it('R-93 supports pause and resume recording while preserving audio chunks and speech progress', async () => {
    const instances: Array<{
      onresult:
        | ((e: {
            resultIndex: number
            results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>
          }) => void)
        | null
    }> = []
    class FakeSpeechRecognition {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend = null
      start() {
        instances.push(this)
      }
      stop() {}
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', FakeSpeechRecognition)

    const { user } = renderPicker()
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    await user.type(screen.getByLabelText('Name this voice'), 'PausedVoice')
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await screen.findByRole('timer')

    // Speak first half ("Welcome to").
    await act(async () => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Welcome to' } }],
      })
      await new Promise((r) => setTimeout(r, 1100))
    })
    expect(screen.getByText('Welcome').className).toMatch(/word/)
    expect(screen.getByText('Welcome').className).toMatch(/wordSpoken/)
    expect(screen.getByText('our').className).toMatch(/wordCurrent/)
    expect(screen.getByText('store.').className).toMatch(/word/)
    expect(screen.getByText('store.').className).not.toMatch(/wordCurrent/)

    // Pause recording: speech progress and confirmed word highlights stay visible; underline hides while paused.
    await user.click(screen.getByRole('button', { name: 'Pause recording' }))
    expect(screen.getByText(/Recording paused/)).not.toBeNull()
    expect(screen.getByText('Spoken: 2 of 4 words')).not.toBeNull()
    expect(screen.getByText('Welcome').className).toMatch(/wordSpoken/)
    expect(screen.getByText('to').className).toMatch(/wordSpoken/)
    expect(screen.getByText('our').className).not.toMatch(/wordSpoken/)
    expect(screen.getByText('our').className).not.toMatch(/wordCurrent/)
    expect(screen.getByText('store.').className).not.toMatch(/wordSpoken/)

    // Resume recording: previously confirmed words remain highlighted and underline returns to word 3.
    await user.click(screen.getByRole('button', { name: 'Resume recording' }))
    expect(screen.getByText('Welcome').className).toMatch(/wordSpoken/)
    expect(screen.getByText('to').className).toMatch(/wordSpoken/)
    expect(screen.getByText('our').className).toMatch(/wordCurrent/)
    await act(async () => {
      instances[1].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'our store' } }],
      })
      await new Promise((r) => setTimeout(r, 1100))
    })
    await user.click(screen.getByRole('button', { name: 'Stop recording' }))
    expect(screen.getByText('All script words spoken.')).not.toBeNull()
    expect(screen.getByText('our').className).toMatch(/wordSpoken/)
    expect(screen.getByText('store.').className).toMatch(/wordSpoken/)

    // Submit and verify combined blob contains both part1- and part2 chunks.
    await user.click(screen.getByRole('checkbox'))
    vi.mocked(createMyVoice).mockResolvedValueOnce(voice({ id: 'new', name: 'PausedVoice', status: 'ready' }))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))
    await waitFor(() => expect(createMyVoice).toHaveBeenCalledTimes(1))
    const uploadedBlob = vi.mocked(createMyVoice).mock.calls[0][1]
    expect(uploadedBlob.size).toBeGreaterThan('part1-'.length)
  }, 15000)

  it('R-93 discard & start over while paused resets recording and speech progress', async () => {
    vi.stubGlobal(
      'SpeechRecognition',
      class {
        continuous = false
        interimResults = false
        lang = ''
        onresult = null
        onerror = null
        onend = null
        start() {}
        stop() {}
        abort() {}
      },
    )
    const { user } = renderPicker()
    vi.mocked(listMyVoices).mockResolvedValue(list([]))
    await chooseMine(user)
    await user.click(await screen.findByRole('button', { name: 'Record a new voice' }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await screen.findByRole('timer')
    await user.click(screen.getByRole('button', { name: 'Pause recording' }))
    await user.click(screen.getByRole('button', { name: /Discard & start over/ }))
    expect(screen.getByRole('button', { name: 'Start recording' })).not.toBeNull()
    expect(screen.getByText('Spoken: 0 of 4 words')).not.toBeNull()
  })

  it('R-93 reuses the same Idempotency-Key on retry and rotates it for a new attempt', async () => {
    const { NetworkError } = await vi.importActual<typeof import('../../../api/client')>('../../../api/client')
    const { user } = renderPicker()
    vi.mocked(createMyVoice).mockRejectedValueOnce(new NetworkError())
    await submitClone(user)
    const firstKey = vi.mocked(createMyVoice).mock.calls[0][3]
    expect(typeof firstKey).toBe('string')
    expect(firstKey!.length).toBeGreaterThan(0)

    // Retry the same attempt after network error -> reuses the exact same key.
    vi.mocked(createMyVoice).mockResolvedValueOnce(voice({ id: 'new', name: 'Mine', status: 'cloning' }))
    vi.mocked(getMyVoice).mockResolvedValue(voice({ id: 'new', name: 'Mine', status: 'failed', failure_reason: 'Silent.' }))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))
    expect(vi.mocked(createMyVoice).mock.calls[1][3]).toBe(firstKey)

    // User clicks "Record again" for a new attempt -> generates a new key.
    await user.click(await screen.findByRole('button', { name: 'Record again' }))
    await record(user, 2)
    if (!(screen.getByRole('checkbox') as HTMLInputElement).checked) {
      await user.click(screen.getByRole('checkbox'))
    }
    vi.mocked(createMyVoice).mockResolvedValueOnce(voice({ id: 'new2', name: 'Mine', status: 'ready' }))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))
    await waitFor(() => expect(createMyVoice).toHaveBeenCalledTimes(3))
    const thirdKey = vi.mocked(createMyVoice).mock.calls[2][3]
    expect(thirdKey).not.toBe(firstKey)
  }, 15000)

  it('R-93 keeps newly cloned voice selected when another ready voice already exists before list refetches', async () => {
    const existing = voice({ id: 'v1', name: 'Existing voice', status: 'ready' })
    const created = voice({ id: 'v2', name: 'Second voice', status: 'cloning' })
    const readyNew = voice({ id: 'v2', name: 'Second voice', status: 'ready' })
    let releaseRefetch!: (v: MyVoices) => void
    const pendingRefetch = new Promise<MyVoices>((resolve) => {
      releaseRefetch = resolve
    })
    vi.mocked(listMyVoices)
      .mockResolvedValueOnce(list([existing]))
      .mockReturnValue(pendingRefetch)
    vi.mocked(createMyVoice).mockResolvedValue(created)
    vi.mocked(getMyVoice).mockResolvedValue(readyNew)

    const onChoice = vi.fn()
    const { user } = renderPicker(options, 'English', onChoice)
    await chooseMine(user)
    expect(await screen.findByRole('option', { name: 'Existing voice' })).not.toBeNull()
    await waitFor(() => expect(onChoice).toHaveBeenLastCalledWith({ kind: 'my_voice', myVoiceId: 'v1' }))

    await user.click(screen.getByRole('button', { name: 'Record a new voice' }))
    await user.type(screen.getByLabelText('Name this voice'), 'Second voice')
    await record(user, 2)
    await user.click(screen.getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: /Make this voice for 150 credits/ }))

    expect(await screen.findByText('Your voice is ready', {}, { timeout: 5000 })).not.toBeNull()
    // Even before the invalidated listMyVoices refetch finishes, selection stays on v2 and does not revert to v1.
    await waitFor(() => expect(onChoice).toHaveBeenLastCalledWith({ kind: 'my_voice', myVoiceId: 'v2' }))
    expect(onChoice.mock.calls.at(-1)?.[0]).toEqual({ kind: 'my_voice', myVoiceId: 'v2' })

    await act(async () => {
      releaseRefetch(list([readyNew, existing]))
      await Promise.resolve()
    })
    expect(onChoice.mock.calls.at(-1)?.[0]).toEqual({ kind: 'my_voice', myVoiceId: 'v2' })
  }, 15000)

  it('R-93 clears stale delete error across dialogs and stops playing preview on delete', async () => {
    const pauseSpy = vi.fn()
    vi.stubGlobal('Audio', class { play = play; pause = pauseSpy; onended = null })
    const v1 = voice({ id: 'v1', name: 'Voice A' })
    const v2 = voice({ id: 'v2', name: 'Voice B' })
    vi.mocked(listMyVoices).mockResolvedValue(list([v1, v2]))
    vi.mocked(deleteMyVoice)
      .mockRejectedValueOnce(new Error('Delete failed on A'))
      .mockResolvedValueOnce(undefined)

    const { user } = renderPicker()
    await chooseMine(user)
    await screen.findByRole('option', { name: 'Voice A' })

    // Trigger a failed delete on Voice A, then cancel.
    await user.click(screen.getByRole('button', { name: 'Delete Voice A' }))
    await user.click(screen.getByRole('button', { name: 'Delete voice' }))
    expect(await screen.findByText('Delete failed on A')).not.toBeNull()
    await user.click(screen.getByRole('button', { name: 'Keep voice' }))

    // Opening Delete for Voice B must not show Voice A's stale error.
    await user.click(screen.getByRole('button', { name: 'Delete Voice B' }))
    expect(screen.queryByText('Delete failed on A')).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Keep voice' }))

    // Start preview of Voice A, then delete Voice A -> playback stops.
    await user.click(screen.getAllByRole('button', { name: 'Play the Voice A preview' })[0])
    await waitFor(() => expect(play).toHaveBeenCalled())
    await user.click(screen.getByRole('button', { name: 'Delete Voice A' }))
    await user.click(screen.getByRole('button', { name: 'Delete voice' }))
    await waitFor(() => expect(pauseSpy).toHaveBeenCalled())
  })
})

describe('My voices requests (T-593)', () => {
  it('R-93 createMyVoice sends the right FormData', async () => {
    const real = await vi.importActual<typeof import('../../../api/client')>('../../../api/client')
    const f = vi.fn().mockResolvedValue(new Response(JSON.stringify({}), { status: 202 }))
    vi.stubGlobal('fetch', f)
    await real.createMyVoice('Mine', new Blob(['a'], { type: 'audio/webm' }), 'cv1', 'idem-123')
    const [url, init] = f.mock.calls[0]
    expect(url).toBe('/api/v1/my-voices')
    expect(init.method).toBe('POST')
    expect(init.headers).toEqual({ 'Idempotency-Key': 'idem-123' })
    const body = init.body as FormData
    expect(body.get('name')).toBe('Mine')
    expect(body.get('voice_consent')).toBe('true')
    expect(body.get('voice_consent_version')).toBe('cv1')
    expect((body.get('sample') as File).name).toBe('sample.webm')
  })

  it('R-93 createJob sends voice_kind=my_voice and my_voice_id for a chosen voice', async () => {
    const real = await vi.importActual<typeof import('../../../api/client')>('../../../api/client')
    const f = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}) })
    vi.stubGlobal('fetch', f)
    await real.createJob(new File(['x'], 'a.jpg'), 'Hello', 'English', undefined, { consent: true, version: 'c' }, { kind: 'my_voice', myVoiceId: 'v1' })
    const body = f.mock.calls[0][1].body as FormData
    expect(body.get('voice_kind')).toBe('my_voice')
    expect(body.get('my_voice_id')).toBe('v1')
    expect(body.get('voice_recording')).toBeNull()
  })
})

describe('myVoicesRefetchInterval', () => {
  it('R-93 refreshes every 2 s while a voice is being made', () => {
    expect(myVoicesRefetchInterval([voice({ status: 'ready' }), voice({ id: 'b', status: 'cloning' })])).toBe(2000)
  })

  it('R-93 keeps refreshing every 30 s while a voice is being checked, so a recovered voice shows Ready', () => {
    expect(myVoicesRefetchInterval([voice({ status: 'needs_review' })])).toBe(30000)
    expect(myVoicesRefetchInterval([voice({ status: 'cloning' }), voice({ id: 'b', status: 'needs_review' })])).toBe(2000)
  })

  it('R-93 stops refreshing when every voice is ready or failed', () => {
    expect(myVoicesRefetchInterval([voice({ status: 'ready' }), voice({ id: 'b', status: 'failed' })])).toBe(false)
    expect(myVoicesRefetchInterval(undefined)).toBe(false)
  })
})
