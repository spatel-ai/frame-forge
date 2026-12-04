import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createJob } from '../../../api/client'
import type { CatalogStatus } from './PresetCatalog'
import type { VoiceChoice, VoiceOptions } from './types'
import { VoicePicker } from './VoicePicker'

type RichVoiceOptions = VoiceOptions & {
  presets: Array<
    VoiceOptions['presets'][number] & {
      description?: string
      characteristics?: string[]
      tags?: string[]
      sample_url?: string
    }
  >
}

const options: RichVoiceOptions = {
  presets: [
    {
      id: 'kore',
      name: 'Kore',
      gender: 'female',
      languages: ['English', 'Hindi'],
      sample_languages: ['English'],
      description: 'Warm, steady narration voice.',
      characteristics: ['crisp', 'warm'],
    },
    {
      id: 'zephyr',
      name: 'Zephyr',
      gender: 'female',
      languages: ['English'],
      sample_languages: ['English'],
      description: 'Light and energetic delivery.',
      characteristics: ['soft', 'fast'],
    },
    {
      id: 'puck',
      name: 'Puck',
      gender: 'male',
      languages: ['English'],
      sample_languages: ['English'],
      description: 'Deep, confident studio voice.',
      characteristics: ['deep'],
    },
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

function Harness({
  language = 'English',
  onChoice,
  opts = options,
  catalogStatus = 'ready',
  onRetryCatalog,
}: {
  language?: string
  onChoice: (c: VoiceChoice | null) => void
  opts?: RichVoiceOptions
  catalogStatus?: CatalogStatus
  onRetryCatalog?: () => void
}) {
  return (
    <VoicePicker
      options={opts}
      language={language}
      script="My script"
      onChange={onChoice}
      catalogStatus={catalogStatus}
      onRetryCatalog={onRetryCatalog}
    />
  )
}

const play = vi.fn().mockResolvedValue(undefined)
const pause = vi.fn()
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
      pause = pause
      onended = null
      onerror = null
    },
  )
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, blob: async () => new Blob(['wav']) }))
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  play.mockClear()
  pause.mockClear()
})

describe('VoicePicker (T-590)', () => {
  it('gender filters the voices and displays names, descriptions, and supported characteristics', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))

    const voiceGroup = screen.getByRole('radiogroup', { name: 'Ready-made voices' })
    expect(within(voiceGroup).getByText('Kore')).not.toBeNull()
    expect(within(voiceGroup).getByText('Zephyr')).not.toBeNull()
    expect(within(voiceGroup).getByText('Warm, steady narration voice.')).not.toBeNull()
    expect(within(voiceGroup).getByText('crisp')).not.toBeNull()
    expect(within(voiceGroup).getByText('soft')).not.toBeNull()
    expect(within(voiceGroup).queryByText('Puck')).toBeNull()

    await user.click(screen.getByRole('radio', { name: /^Male/ }))
    expect(within(voiceGroup).getByText('Puck')).not.toBeNull()
    expect(within(voiceGroup).getByText('Deep, confident studio voice.')).not.toBeNull()
    expect(within(voiceGroup).getByText('deep')).not.toBeNull()
    expect(within(voiceGroup).queryByText('Kore')).toBeNull()
  })

  it('omits characteristics and descriptions when metadata does not provide them', async () => {
    const user = userEvent.setup()
    const minimal: RichVoiceOptions = {
      ...options,
      presets: [{ id: 'leda', name: 'Leda', gender: 'female', languages: ['English'], sample_languages: ['English'] }],
    }
    render(<Harness opts={minimal} onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect(screen.getByText('Leda')).not.toBeNull()
    expect(screen.queryByRole('list', { name: /characteristics/i })).toBeNull()
  })

  it('requires selecting a voice before reporting a preset choice and clears on incompatible language change', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    const { rerender } = render(<Harness onChoice={onChoice} />)
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'default' })

    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect(onChoice).toHaveBeenLastCalledWith(null)
    expect(screen.getByText('Choose one of the voices above to continue.')).not.toBeNull()

    await user.click(screen.getByRole('radio', { name: /Zephyr/ }))
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'zephyr' })

    // Switching to Hindi where Zephyr is unavailable invalidates the selection until another voice is picked.
    rerender(<Harness language="Hindi" onChoice={onChoice} />)
    await waitFor(() => expect(onChoice).toHaveBeenLastCalledWith(null))
  })

  it('Play fetches the sample with the language, plays it, and switches cleanly between cards', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    await user.click(screen.getByRole('button', { name: 'Play the Kore sample' }))
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1))
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v1/voice-presets/kore/sample?language=English')
    expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({ credentials: 'same-origin' })
    expect(await screen.findByRole('button', { name: 'Stop the Kore sample' })).not.toBeNull()

    await user.click(screen.getByRole('button', { name: 'Play the Zephyr sample' }))
    await waitFor(() => expect(pause).toHaveBeenCalled())
    expect(vi.mocked(fetch).mock.calls[1][0]).toBe('/api/v1/voice-presets/zephyr/sample?language=English')
    expect(await screen.findByRole('button', { name: 'Stop the Zephyr sample' })).not.toBeNull()
  })

  it('Play uses catalog sample_url when provided and handles sample missing/error alerts per card', async () => {
    const user = userEvent.setup()
    const withUrl: RichVoiceOptions = {
      ...options,
      presets: [
        {
          id: 'kore',
          name: 'Kore',
          gender: 'female',
          languages: ['English'],
          sample_languages: [],
          sample_url: '/api/v1/voices/kore/preview',
        },
        {
          id: 'zephyr',
          name: 'Zephyr',
          gender: 'female',
          languages: ['English'],
          sample_languages: ['English'],
        },
      ],
    }
    vi.mocked(fetch)
      .mockResolvedValueOnce({ ok: false, status: 404 } as Response)
      .mockRejectedValueOnce(new Error('network'))

    render(<Harness opts={withUrl} onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    await user.click(screen.getByRole('button', { name: 'Play the Kore sample' }))
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v1/voices/kore/preview')
    expect((await screen.findByRole('alert')).textContent).toContain('This sample is not ready yet.')

    await user.click(screen.getByRole('button', { name: 'Play the Zephyr sample' }))
    expect((await screen.findByRole('alert')).textContent).toContain('We could not play the sample.')
  })

  it('Play is disabled when the sample is missing for the language', async () => {
    const user = userEvent.setup()
    render(<Harness language="Hindi" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect((screen.getByRole('button', { name: 'Play the Kore sample' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText(/No sample in Hindi yet/)).not.toBeNull()
  })

  it('handles catalog loading, error retry, and empty-gender states', async () => {
    const user = userEvent.setup()
    const onRetry = vi.fn()
    const { rerender } = render(<Harness catalogStatus="loading" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect(screen.getByRole('status').textContent).toContain('Loading ready-made voices')

    rerender(<Harness catalogStatus="error" onRetryCatalog={onRetry} onChoice={vi.fn()} />)
    expect(screen.getByRole('alert').textContent).toContain('We could not load ready-made voices')
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(onRetry).toHaveBeenCalledTimes(1)

    // Hindi only has female Kore in fixture; switching to Male shows empty state with quick switch button.
    rerender(<Harness language="Hindi" catalogStatus="ready" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /^Male/ }))
    expect(screen.getByText('No male voices in Hindi')).not.toBeNull()
    await user.click(screen.getByRole('button', { name: 'Show female voices' }))
    expect(screen.getByText('Kore')).not.toBeNull()
  })

  it('stops sample playback when switching back to Default voice and omits credentials for non-relative sample_url', async () => {
    const user = userEvent.setup()
    const external: RichVoiceOptions = {
      ...options,
      presets: [
        {
          id: 'kore',
          name: 'Kore',
          gender: 'female',
          languages: ['English'],
          sample_languages: ['English'],
          sample_url: '//cdn.example.com/kore.wav',
        },
      ],
    }
    render(<Harness opts={external} onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    await user.click(screen.getByRole('button', { name: 'Play the Kore sample' }))
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1))
    expect(vi.mocked(fetch).mock.calls[0][1]).toBeUndefined()

    await user.click(screen.getByRole('radio', { name: /Default voice/ }))
    await waitFor(() => expect(pause).toHaveBeenCalled())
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
