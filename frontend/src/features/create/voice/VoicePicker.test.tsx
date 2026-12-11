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
      gender: 'female', style: '',
      languages: ['English', 'Hindi'],
      sample_languages: ['English'],
      description: 'Warm, steady narration voice.',
      characteristics: ['crisp', 'warm'],
    },
    {
      id: 'zephyr',
      name: 'Zephyr',
      gender: 'female', style: '',
      languages: ['English'],
      sample_languages: ['English'],
      description: 'Light and energetic delivery.',
      characteristics: ['soft', 'fast'],
    },
    {
      id: 'puck',
      name: 'Puck',
      gender: 'male', style: '',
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
type FakeAudio = {
  play: typeof play
  pause: typeof pause
  currentTime: number
  onended: (() => void) | null
  onerror: (() => void) | null
}
let lastAudio: FakeAudio | null = null
beforeEach(() => {
  lastAudio = null
  vi.stubGlobal('MediaRecorder', FakeRecorder)
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia: vi.fn().mockResolvedValue({ getTracks: () => [{ stop: vi.fn() }] }) },
  })
  vi.stubGlobal(
    'Audio',
    class {
      constructor() {
        const instance: FakeAudio = {
          play,
          pause,
          currentTime: 0,
          onended: null,
          onerror: null,
        }
        lastAudio = instance
        return instance
      }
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

async function openGenderBox(user: ReturnType<typeof userEvent.setup>, label: 'Female' | 'Male') {
  const trigger = screen.getByRole('button', { name: /Ready-made voice/i })
  if (trigger.getAttribute('aria-expanded') !== 'true') {
    await user.click(trigger)
  }
  await user.click(
    within(screen.getByRole('tablist', { name: 'Voice gender' })).getByRole('tab', {
      name: new RegExp(`^${label}`),
    }),
  )
  return screen.getByRole('radiogroup', { name: `${label} voices` })
}

describe('VoicePicker (T-590)', () => {
  it('hides voice options until Female or Male is clicked, then shows only that gender with names, descriptions, and characteristics', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))

    // Voices must NOT be shown below before clicking Female or Male.
    expect(screen.queryByRole('radiogroup', { name: /voices$/i })).toBeNull()
    expect(screen.queryByText('Kore')).toBeNull()
    expect(screen.queryByText('Puck')).toBeNull()

    const femaleBox = await openGenderBox(user, 'Female')
    expect(within(femaleBox).getByText('Kore')).not.toBeNull()
    expect(within(femaleBox).getByText('Zephyr')).not.toBeNull()
    expect(within(femaleBox).getByText('Warm, steady narration voice.')).not.toBeNull()
    expect(within(femaleBox).getByText('crisp')).not.toBeNull()
    expect(within(femaleBox).getByText('soft')).not.toBeNull()
    expect(within(femaleBox).queryByText('Puck')).toBeNull()

    const maleBox = await openGenderBox(user, 'Male')
    expect(within(maleBox).getByText('Puck')).not.toBeNull()
    expect(within(maleBox).getByText('Deep, confident studio voice.')).not.toBeNull()
    expect(within(maleBox).getByText('deep')).not.toBeNull()
    expect(within(maleBox).queryByText('Kore')).toBeNull()
  })

  it('omits characteristics and descriptions when metadata does not provide them', async () => {
    const user = userEvent.setup()
    const minimal: RichVoiceOptions = {
      ...options,
      presets: [{ id: 'leda', name: 'Leda', gender: 'female', style: '', languages: ['English'], sample_languages: ['English'] }],
    }
    render(<Harness opts={minimal} onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')
    expect(within(femaleBox).getByText('Leda')).not.toBeNull()
    expect(within(femaleBox).queryByRole('list', { name: /characteristics/i })).toBeNull()
  })

  it("R-89 shows the backend's style word on the card when no other characteristics are given", async () => {
    const user = userEvent.setup()
    const styled: RichVoiceOptions = {
      ...options,
      presets: [
        { id: 'zubenelgenubi', name: 'Zubenelgenubi', gender: 'male', style: 'Casual', languages: ['English'], sample_languages: [] },
        { id: 'puck', name: 'Puck', gender: 'male', style: '  ', languages: ['English'], sample_languages: [] },
        // Richer metadata, when present, wins over the single style word.
        { id: 'orus', name: 'Orus', gender: 'male', style: 'Firm', languages: ['English'], sample_languages: [], characteristics: ['deep'] },
      ],
    }
    render(<Harness opts={styled} onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const maleBox = await openGenderBox(user, 'Male')
    expect(within(maleBox).getByText('Casual')).not.toBeNull()
    expect(within(maleBox).getByText('deep')).not.toBeNull()
    expect(within(maleBox).queryByText('Firm')).toBeNull()
    expect(within(maleBox).getAllByRole('list', { name: /characteristics/i })).toHaveLength(2)
  })

  it('requires selecting a voice before reporting a preset choice and clears on incompatible language change', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    const { rerender } = render(<Harness onChoice={onChoice} />)
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'default' })

    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect(onChoice).toHaveBeenLastCalledWith(null)
    expect(screen.getByText('3 voices in English')).not.toBeNull()
    expect(screen.getByRole('button', { name: /Ready-made voice Select a voice/i })).not.toBeNull()

    const femaleBox = await openGenderBox(user, 'Female')
    await user.click(within(femaleBox).getByRole('radio', { name: /Zephyr/ }))
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'zephyr' })

    // Switching to Hindi where Zephyr is unavailable invalidates the selection until another voice is picked.
    rerender(<Harness language="Hindi" onChoice={onChoice} />)
    await waitFor(() => expect(onChoice).toHaveBeenLastCalledWith(null))
  })

  it('Play fetches the sample with the language inside the gender box, plays it without closing, and switches cleanly between rows', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')
    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }))
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1))
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v1/voice-presets/kore/sample?language=English')
    expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({ credentials: 'same-origin' })
    expect(await within(femaleBox).findByRole('button', { name: 'Stop the Kore sample' })).not.toBeNull()

    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Zephyr sample' }))
    await waitFor(() => expect(pause).toHaveBeenCalled())
    expect(vi.mocked(fetch).mock.calls[1][0]).toBe('/api/v1/voice-presets/zephyr/sample?language=English')
    expect(await within(femaleBox).findByRole('button', { name: 'Stop the Zephyr sample' })).not.toBeNull()
  })

  it('R-90 supports play, pause, resume, replay, and stop controls inside the cascading box without re-fetching', async () => {
    const user = userEvent.setup()
    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')

    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }))
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1))
    expect(await within(femaleBox).findByRole('button', { name: 'Pause the Kore sample' })).not.toBeNull()
    expect(within(femaleBox).getByRole('button', { name: 'Replay the Kore sample' })).not.toBeNull()

    // Pause preserves audio position and reveals Resume / Replay / Stop.
    if (lastAudio) lastAudio.currentTime = 1.25
    await user.click(within(femaleBox).getByRole('button', { name: 'Pause the Kore sample' }))
    expect(pause).toHaveBeenCalledTimes(1)
    expect(await within(femaleBox).findByRole('button', { name: 'Resume the Kore sample' })).not.toBeNull()
    expect(lastAudio?.currentTime).toBe(1.25)

    // Resume continues without resetting time or re-fetching.
    await user.click(within(femaleBox).getByRole('button', { name: 'Resume the Kore sample' }))
    await waitFor(() => expect(play).toHaveBeenCalledTimes(2))
    expect(lastAudio?.currentTime).toBe(1.25)

    // Ended shows Replay and replays from 0 without fetching again.
    act(() => {
      lastAudio?.onended?.()
    })
    const replayBtn = await within(femaleBox).findByRole('button', { name: 'Replay the Kore sample' })
    await user.click(replayBtn)
    await waitFor(() => expect(play).toHaveBeenCalledTimes(3))
    expect(lastAudio?.currentTime).toBe(0)
    expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1)

    // Stop resets back to idle Play sample while keeping the box open.
    await user.click(await within(femaleBox).findByRole('button', { name: 'Stop the Kore sample' }))
    expect(await within(femaleBox).findByRole('button', { name: 'Play the Kore sample' })).not.toBeNull()
  })

  it('pausing while replay playback is still starting keeps paused state without showing an error', async () => {
    const user = userEvent.setup()
    let rejectPendingPlay!: (reason?: unknown) => void
    play
      .mockResolvedValueOnce(undefined)
      .mockImplementationOnce(
        () =>
          new Promise<void>((_resolve, reject) => {
            rejectPendingPlay = reject
          }),
      )

    render(<Harness onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')
    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }))
    const replayBtn = await within(femaleBox).findByRole('button', { name: 'Replay the Kore sample' })
    await user.click(replayBtn)
    await user.click(await within(femaleBox).findByRole('button', { name: 'Pause the Kore sample' }))
    rejectPendingPlay(new DOMException('interrupted', 'AbortError'))

    expect(await within(femaleBox).findByRole('button', { name: 'Resume the Kore sample' })).not.toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('Play uses catalog sample_url when provided and handles sample missing/error alerts per card', async () => {
    const user = userEvent.setup()
    const withUrl: RichVoiceOptions = {
      ...options,
      presets: [
        {
          id: 'kore',
          name: 'Kore',
          gender: 'female', style: '',
          languages: ['English'],
          sample_languages: [],
          sample_url: '/api/v1/voices/kore/preview',
        },
        {
          id: 'zephyr',
          name: 'Zephyr',
          gender: 'female', style: '',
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
    const femaleBox = await openGenderBox(user, 'Female')
    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }))
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('/api/v1/voices/kore/preview')
    expect((await within(femaleBox).findByRole('alert')).textContent).toContain('This sample is not ready yet.')

    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Zephyr sample' }))
    expect((await within(femaleBox).findByRole('alert')).textContent).toContain('We could not play the sample.')
  })

  it('Play is disabled when the sample is missing for the language', async () => {
    const user = userEvent.setup()
    render(<Harness language="Hindi" onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')
    expect((within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }) as HTMLButtonElement).disabled).toBe(true)
    expect(within(femaleBox).getByText(/No sample in Hindi yet/)).not.toBeNull()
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
    await user.click(screen.getByRole('button', { name: /Ready-made voice/i }))
    await user.click(within(screen.getByRole('tablist', { name: 'Voice gender' })).getByRole('tab', { name: /^Male/ }))
    expect(screen.getAllByText('No male voices in Hindi').length).toBeGreaterThan(0)
    await user.click(screen.getAllByRole('button', { name: 'Show female voices' })[0])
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
          gender: 'female', style: '',
          languages: ['English'],
          sample_languages: ['English'],
          sample_url: '//cdn.example.com/kore.wav',
        },
      ],
    }
    render(<Harness opts={external} onChoice={vi.fn()} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')
    await user.click(within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }))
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

  it('dropdown is collapsed by default, opens unified panel with Female/Male tabs, search, footer, and collapses on pick/Escape/outside click', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    render(<Harness opts={thirtyPresets} onChoice={onChoice} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))

    expect(screen.getByText('Ready-made voice')).not.toBeNull()
    expect(screen.getByText('30 voices in English')).not.toBeNull()

    const trigger = screen.getByRole('button', { name: /Ready-made voice/i })
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    expect(trigger.textContent).toContain('Select a voice')
    expect(screen.queryByRole('tablist', { name: 'Voice gender' })).toBeNull()
    expect(screen.queryByRole('radiogroup', { name: /voices$/i })).toBeNull()
    expect(screen.queryByRole('searchbox', { name: 'Search voices' })).toBeNull()

    // Clicking trigger opens unified dropdown with Female 14 active, search box, list, and footer.
    await user.click(trigger)
    expect(trigger.getAttribute('aria-expanded')).toBe('true')
    const tabs = screen.getByRole('tablist', { name: 'Voice gender' })
    expect(within(tabs).getByRole('tab', { name: /^Female/ }).textContent).toContain('14')
    expect(within(tabs).getByRole('tab', { name: /^Male/ }).textContent).toContain('16')
    const femaleBox = screen.getByRole('radiogroup', { name: 'Female voices' })
    expect(within(femaleBox).getAllByRole('radio')).toHaveLength(14)
    expect(within(femaleBox).getByText('Sulafat')).not.toBeNull()
    expect(within(femaleBox).queryByText('Zubenelgenubi')).toBeNull()
    expect(screen.getByPlaceholderText('Search female voices by name or style')).not.toBeNull()
    expect(screen.getByText('Showing 5 of 14 female voices · scroll for more')).not.toBeNull()
    expect(screen.getByText('to close')).not.toBeNull()

    // Switching to Male updates tab, search placeholder, voice list, and footer count.
    await user.click(within(tabs).getByRole('tab', { name: /^Male/ }))
    expect(trigger.getAttribute('aria-expanded')).toBe('true')
    const maleBox = screen.getByRole('radiogroup', { name: 'Male voices' })
    expect(within(maleBox).getAllByRole('radio')).toHaveLength(16)
    expect(within(maleBox).getByText('Zubenelgenubi')).not.toBeNull()
    expect(within(maleBox).queryByText('Kore')).toBeNull()
    expect(screen.getByPlaceholderText('Search male voices by name or style')).not.toBeNull()
    expect(screen.getByText('Showing 5 of 16 male voices · scroll for more')).not.toBeNull()

    // Switching back to Female shows Female voices again.
    await user.click(within(tabs).getByRole('tab', { name: /^Female/ }))
    const reopenedFemale = screen.getByRole('radiogroup', { name: 'Female voices' })

    // Playing and pausing a sample inside the box keeps the dropdown open.
    await user.click(within(reopenedFemale).getByRole('button', { name: 'Play the Sulafat sample' }))
    expect(await within(reopenedFemale).findByRole('button', { name: 'Pause the Sulafat sample' })).not.toBeNull()
    expect(trigger.getAttribute('aria-expanded')).toBe('true')

    // Picking a voice selects it, updates trigger & summary, and collapses the panel.
    await user.click(within(reopenedFemale).getByRole('radio', { name: /Sulafat/ }))
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    expect(trigger.textContent).toContain('Sulafat · Warm · Female')
    expect(screen.queryByRole('tablist', { name: 'Voice gender' })).toBeNull()
    expect(screen.queryByRole('radiogroup', { name: 'Female voices' })).toBeNull()
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'sulafat' })
    const summary = screen.getByTestId('selected-voice-summary')
    expect(summary.textContent).toContain('Sulafat')
    expect(within(summary).getByRole('button', { name: 'Pause the Sulafat sample' })).not.toBeNull()
    await user.click(within(summary).getByRole('button', { name: 'Stop the Sulafat sample' }))
    expect(within(summary).getByRole('button', { name: 'Play the Sulafat sample' })).not.toBeNull()

    // Closes dropdown on Escape and restores focus to trigger.
    await openGenderBox(user, 'Male')
    expect(screen.getByRole('radiogroup', { name: 'Male voices' })).not.toBeNull()
    await user.keyboard('{Escape}')
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('tablist', { name: 'Voice gender' })).toBeNull()
    expect(screen.queryByRole('radiogroup', { name: 'Male voices' })).toBeNull()
    expect(document.activeElement).toBe(trigger)

    // Closes dropdown on outside click.
    await openGenderBox(user, 'Female')
    expect(screen.getByRole('radiogroup', { name: 'Female voices' })).not.toBeNull()
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('tablist', { name: 'Voice gender' })).toBeNull()
    expect(screen.queryByRole('radiogroup', { name: 'Female voices' })).toBeNull()
  })

  it('displays 14 female and 16 male voices, preserves selection across filter switches, and updates on new choice', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    render(<Harness opts={thirtyPresets} onChoice={onChoice} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))

    const trigger = screen.getByRole('button', { name: /Ready-made voice/i })
    expect(trigger.textContent).toContain('Select a voice')
    const femaleBox = await openGenderBox(user, 'Female')
    expect(within(femaleBox).getAllByRole('radio')).toHaveLength(14)
    expect((within(femaleBox).getByRole('button', { name: 'Play the Aria 14 sample' }) as HTMLButtonElement).disabled).toBe(true)
    expect((within(femaleBox).getByRole('button', { name: 'Play the Kore sample' }) as HTMLButtonElement).disabled).toBe(false)

    // Pick Kore, verify summary + callback, then switch to Male: Kore stays selected and emitted.
    await user.click(within(femaleBox).getByRole('radio', { name: /Kore/ }))
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'kore' })
    expect(screen.getByTestId('selected-voice-summary').textContent).toContain('Kore')
    expect(screen.getByTestId('selected-voice-summary').textContent).toContain('Firm')

    const maleBox = await openGenderBox(user, 'Male')
    expect(within(maleBox).getAllByRole('radio')).toHaveLength(16)
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'kore' })
    expect(screen.getByTestId('selected-voice-summary').textContent).toContain('Kore')
    expect(screen.getByTestId('selected-voice-summary').textContent).toContain('Female')

    // Picking a Male voice updates the selected ID cleanly; returning to Female does not revert it.
    await user.click(within(maleBox).getByRole('radio', { name: /Zubenelgenubi/ }))
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'zubenelgenubi' })
    expect(screen.getByTestId('selected-voice-summary').textContent).toContain('Zubenelgenubi')
    expect(screen.getByTestId('selected-voice-summary').textContent).toContain('Casual')

    await openGenderBox(user, 'Female')
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'zubenelgenubi' })
  })

  it('filters voices by name and style inside the dropdown box and restores all voices on Clear search', async () => {
    const user = userEvent.setup()
    const onChoice = vi.fn()
    render(<Harness opts={thirtyPresets} onChoice={onChoice} />)
    await user.click(screen.getByRole('radio', { name: /Choose a ready-made voice/ }))
    const femaleBox = await openGenderBox(user, 'Female')
    await user.click(within(femaleBox).getByRole('radio', { name: /Kore/ }))

    // Reopen Female tab and filter by style ("warm").
    await openGenderBox(user, 'Female')
    const search = screen.getByRole('searchbox', { name: 'Search voices' })
    await user.type(search, 'warm')
    const filteredFemale = screen.getByRole('radiogroup', { name: 'Female voices' })
    expect(within(filteredFemale).getAllByRole('radio')).toHaveLength(1)
    expect(within(filteredFemale).getByText('Sulafat')).not.toBeNull()
    expect(screen.getByText('Showing 1 of 14 female voices')).not.toBeNull()
    expect(onChoice).toHaveBeenLastCalledWith({ kind: 'preset', presetId: 'kore' })

    // Switching gender clears previous search; filter by name ("zub") in Male tab.
    await openGenderBox(user, 'Male')
    const maleSearch = screen.getByRole('searchbox', { name: 'Search voices' })
    await user.type(maleSearch, 'zub')
    const filteredMale = screen.getByRole('radiogroup', { name: 'Male voices' })
    expect(within(filteredMale).getAllByRole('radio')).toHaveLength(1)
    expect(within(filteredMale).getByText('Zubenelgenubi')).not.toBeNull()
    expect(screen.getByText('Showing 1 of 16 male voices')).not.toBeNull()

    // Non-matching search shows empty state inside the box with working Clear search button.
    await user.clear(maleSearch)
    await user.type(maleSearch, 'no-such-voice')
    expect(screen.getByRole('heading', { name: 'No matching voices' })).not.toBeNull()
    expect(screen.getByText('0 of 16 male voices')).not.toBeNull()
    await user.click(screen.getByRole('button', { name: 'Clear search' }))
    expect(within(screen.getByRole('radiogroup', { name: 'Male voices' })).getAllByRole('radio')).toHaveLength(16)
  })
})

const thirtyPresets: RichVoiceOptions = {
  presets: [
    ...Array.from({ length: 14 }, (_, i) => ({
      id: i === 0 ? 'kore' : i === 1 ? 'sulafat' : `female-${i + 1}`,
      name: i === 0 ? 'Kore' : i === 1 ? 'Sulafat' : `Aria ${i + 1}`,
      gender: 'female' as const,
      style: i === 0 ? 'Firm' : i === 1 ? 'Warm' : 'Clear',
      languages: ['English', 'Hindi'],
      sample_languages: i === 13 ? [] : ['English'],
    })),
    ...Array.from({ length: 16 }, (_, i) => ({
      id: i === 0 ? 'puck' : i === 1 ? 'zubenelgenubi' : `male-${i + 1}`,
      name: i === 0 ? 'Puck' : i === 1 ? 'Zubenelgenubi' : `Orion ${i + 1}`,
      gender: 'male' as const,
      style: i === 0 ? 'Upbeat' : i === 1 ? 'Casual' : 'Firm',
      languages: ['English', 'Hindi'],
      sample_languages: ['English'],
    })),
  ],
  sample_texts: { English: 'Hello', Hindi: 'नमस्ते' },
  spoken: { languages: ['Punjabi'], consent_text: 'This is my own voice.', consent_version: 'v1', max_seconds: 3 },
}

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
