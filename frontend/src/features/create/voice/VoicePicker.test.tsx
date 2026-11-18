import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createJob } from '../../../api/client'
import type { VoiceChoice, VoiceOptions } from './types'
import { VoicePicker } from './VoicePicker'

const options: VoiceOptions = {
  presets: [
    { id: 'kore', name: 'Kore', gender: 'female', languages: ['English', 'Hindi'], sample_languages: ['English'] },
    { id: 'zephyr', name: 'Zephyr', gender: 'female', languages: ['English'], sample_languages: ['English'] },
    { id: 'puck', name: 'Puck', gender: 'male', languages: ['English'], sample_languages: ['English'] },
  ],
  sample_texts: { English: 'Hello' },
  spoken: { languages: ['Punjabi'], consent_text: 'This is my own voice.', consent_version: 'v1', max_seconds: 3 },
}

let lastRecorder: FakeRecorder | null
class FakeRecorder {
  static isTypeSupported = (m: string) => m === 'audio/webm'
  state = 'inactive'
  mimeType = 'audio/webm'
  ondataavailable: ((e: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  constructor() {
    lastRecorder = this
  }
  start() {
    this.state = 'recording'
  }
  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['abc'], { type: 'audio/webm' }) })
    this.onstop?.()
  }
}

function Harness({ language = 'English', onChoice, opts = options }: { language?: string; onChoice: (c: VoiceChoice | null) => void; opts?: VoiceOptions }) {
  return <VoicePicker options={opts} language={language} script="My script" onChange={onChoice} />
}

const play = vi.fn().mockResolvedValue(undefined)
beforeEach(() => {
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
  })
  vi.stubGlobal(
    'Audio',
    class {
      play = play
      pause = vi.fn()
      onended = null
    },
  )
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, blob: async () => new Blob(['wav']) }))
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  play.mockClear()
})

describe('VoicePicker (T-590)', () => {
  it('gender filters the voices', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect(screen.getByRole('option', { name: 'Zephyr' })).not.toBeNull()
    expect(screen.queryByRole('option', { name: 'Puck' })).toBeNull()
    await user.selectOptions(screen.getByLabelText('Voice gender'), 'male')
    expect(screen.getByRole('option', { name: 'Puck' })).not.toBeNull()
    expect(screen.queryByRole('option', { name: 'Kore' })).toBeNull()
  })

  it('reports default, then the chosen preset', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    render(<Harness onChoice={onChoice} />)
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'default' })
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    await user.selectOptions(screen.getByLabelText('Voice'), 'zephyr')
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'zephyr' })
  })

  it('Play fetches the sample with the language and plays it', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    await user.click(screen.getByRole('button', { name: 'Play the Kore sample' }))
    await waitFor(() => expect(play).toHaveBeenCalled())
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v1/voice-presets/kore/sample?language=English')
    expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({ credentials: 'same-origin' })
    expect(await screen.findByRole('button', { name: 'Stop the Kore sample' })).not.toBeNull()
  })

  it('Play is disabled when the sample is missing for the language', async () => {
    const user = userEvent.setup()
    render(<Harness language="Hindi" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect((screen.getByRole('button', { name: 'Play the Kore sample' }) as HTMLInputElement).disabled).toBe(true)
    expect(screen.getByText(/No sample in Hindi yet/)).not.toBeNull()
  })

  it('Read it myself is disabled for a language not listed', () => {
    render(<Harness onChoice={vi.fn()} />)
    expect((screen.getByRole('radio', { name: /Read it myself/ }) as HTMLInputElement).disabled).toBe(true)
  })

  it('spoken needs a recording plus consent', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    render(<Harness language="Punjabi" onChoice={onChoice} />)
    await user.click(screen.getByRole('radio', { name: /Read it myself/ }))
    expect(onChoice).toHaveBeenLastCalledWith(null)
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await user.click(await screen.findByRole('button', { name: 'Stop recording' }))
    expect(await screen.findByRole('button', { name: 'Record again' })).not.toBeNull()
    expect(onChoice).toHaveBeenLastCalledWith(null)
    await user.click(screen.getByLabelText('This is my own voice.'))
    expect(onChoice.mock.calls.at(-1)?.[0]).toMatchObject({ kind: 'spoken', consent: true, consentVersion: 'v1' })
    await user.click(screen.getByLabelText('This is my own voice.'))
    expect(onChoice).toHaveBeenLastCalledWith(null)
  })

  it('the timer stops at max_seconds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    render(<Harness language="Punjabi" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Read it myself/ }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByRole('timer')).not.toBeNull()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100)
    })
    expect(lastRecorder?.state).toBe('inactive')
    expect(await screen.findByRole('button', { name: 'Record again' })).not.toBeNull()
  })

  it('a microphone permission error is shown', async () => {
    const user = userEvent.setup()
    vi.mocked(navigator.mediaDevices.getUserMedia).mockRejectedValue(new DOMException('no', 'NotAllowedError'))
    render(<Harness language="Punjabi" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Read it myself/ }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    expect(await screen.findByText(/Allow microphone access/)).not.toBeNull()
  })

  it('R-93 a new consent version is reported to the form without any other change', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    const { rerender } = render(<Harness language="Punjabi" onChoice={onChoice} />)
    await user.click(screen.getByRole('radio', { name: /Read it myself/ }))
    await user.click(screen.getByRole('button', { name: 'Start recording' }))
    await user.click(await screen.findByRole('button', { name: 'Stop recording' }))
    await user.click(await screen.findByLabelText('This is my own voice.'))
    expect(onChoice.mock.calls.at(-1)?.[0]).toMatchObject({ consentVersion: 'v1' })
    const next = { ...options, spoken: { ...options.spoken, consent_version: 'v2' } }
    rerender(<Harness language="Punjabi" onChoice={onChoice} opts={next} />)
    await waitFor(() => expect(onChoice.mock.calls.at(-1)?.[0]).toMatchObject({ kind: 'spoken', consentVersion: 'v2' }))
  })

  it('spoken is disabled with a reason when MediaRecorder is missing', () => {
    vi.stubGlobal('MediaRecorder', undefined)
    render(<Harness language="Punjabi" onChoice={vi.fn()} />)
    expect((screen.getByRole('radio', { name: /Read it myself/ }) as HTMLInputElement).disabled).toBe(true)
    expect(screen.getByText('This browser cannot record audio.')).not.toBeNull()
  })
})

describe('createJob voice fields (T-590)', () => {
  const image = new File(['x'], 'a.jpg', { type: 'image/jpeg' })
  const sent = async (voice?: VoiceChoice) => {
    const f = vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => ({}) })
    vi.stubGlobal('fetch', f)
    await createJob(image, 'hi', 'English', undefined, { consent: true, version: 'c1' }, voice)
    return f.mock.calls[0][1].body as FormData
  }
  it('default sends no voice field', async () => {
    const body = await sent({ kind: 'default' })
    expect([...body.keys()].filter((k) => k.startsWith('voice'))).toEqual([])
  })
  it('preset sends kind and id', async () => {
    const body = await sent({ kind: 'preset', presetId: 'kore' })
    expect(body.get('voice_kind')).toBe('preset')
    expect(body.get('voice_preset_id')).toBe('kore')
  })
  it('spoken sends the recording, consent and version', async () => {
    const body = await sent({ kind: 'spoken', recording: new Blob(['a'], { type: 'audio/mp4' }), consent: true, consentVersion: 'v1' })
    expect(body.get('voice_kind')).toBe('spoken')
    expect((body.get('voice_recording') as File).name).toBe('recording.m4a')
    expect(body.get('voice_consent')).toBe('true')
    expect(body.get('voice_consent_version')).toBe('v1')
  })
})
