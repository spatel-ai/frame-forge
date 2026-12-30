import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api/client'
import { cleanScript, scriptSeconds } from './LongVideoForm'
import YouTubePage from './YouTubePage'

const config: api.YouTubeConfig = {
  enabled: true,
  languages: ['English', 'Hindi'],
  modes: [{ id: 'standard', label: 'Standard', description: 'Quick.', available: true }],
  tiers: [{ id: 'standard', label: 'Standard', description: '', credits_per_30s: 25 }],
  pipelines: [],
  min_duration_seconds: 15,
  max_duration_seconds: 180,
  render_runtime: 'hyperframes',
  min_workers: 1,
  max_workers: 3,
  long_video: { min_script_chars: 40, max_script_chars: 8400, chars_per_second: 14 },
}

function group(summary: Partial<api.LongVideoSummary>, status: api.YouTubeJob['status'] = 'rendering'): api.YouTubeJob {
  return {
    id: 'long-1',
    status,
    tier: 'standard',
    pipeline: 'animated-explainer',
    mode: 'standard',
    language: 'English',
    prompt: 'The fox and the river',
    target_duration_seconds: 90,
    credits_held: 75,
    credits_captured: false,
    needs_review: false,
    editable: false,
    long_video: {
      stage: 'rendering',
      segments_total: 4,
      segments_completed: 1,
      segments_failed: 0,
      progress_percent: 26,
      can_cancel: false,
      ...summary,
    },
    created_at: '2026-12-29T00:00:00Z',
    updated_at: '2026-12-29T00:00:00Z',
  }
}

const segment = (index: number, status: api.LongSegment['status']): api.LongSegment => ({
  index,
  title: `Chapter ${index}`,
  status,
  attempts: status === 'failed' ? 2 : 1,
  start_seconds: (index - 1) * 30,
  duration_seconds: 30,
  error: status === 'failed' ? 'We could not make this part of the video.' : null,
  can_regenerate: status === 'failed',
})

function open(jobs: api.YouTubeJob[], cfg = config) {
  vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(cfg)
  vi.spyOn(api, 'listYouTubeJobs').mockImplementation(async (archived) => ({ items: archived ? [] : jobs }))
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <YouTubePage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('long videos', () => {
  beforeEach(() => {
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
  })
  afterEach(() => vi.restoreAllMocks())

  it('shows nothing of it while the feature is off', async () => {
    open([], { ...config, long_video: null })
    expect(await screen.findByRole('button', { name: /Generate YouTube video/ })).not.toBeNull()
    expect(screen.queryByRole('tab', { name: 'Long video' })).toBeNull()
  })

  it('cleans and prices a script like the server', () => {
    expect(cleanScript('  One   two. \r\n\r\n Three.\n')).toBe('One two.\nThree.')
    expect([1, 420, 421, 8400].map((n) => scriptSeconds(n, 14))).toEqual([30, 30, 60, 600])
  })

  it('sends a script once with one key, and refuses a short one', async () => {
    const send = vi.spyOn(api, 'createLongVideo').mockResolvedValue({ job: group({}), segments: [] })
    open([])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: 'Long video' }))
    const script = screen.getByLabelText(/^Script/)
    await user.type(script, 'Too short.')
    await user.click(screen.getByRole('button', { name: 'Generate long video' }))
    expect(screen.getByText(/A long video needs at least 40/)).not.toBeNull()
    expect(send).not.toHaveBeenCalled()

    await user.clear(script)
    await user.click(script)
    await user.paste(`${'The fox walks. '.repeat(29)}\n\nThe end.`)
    await user.dblClick(screen.getByRole('button', { name: 'Generate long video · about 1 min · 50 credits' }))
    await waitFor(() => expect(send).toHaveBeenCalledTimes(1))
    expect(send.mock.calls[0][0]).toEqual({
      script: `${'The fox walks. '.repeat(29).trim()}\nThe end.`,
      language: 'English',
    })
    expect(send.mock.calls[0][1]).toBeTruthy()
    await waitFor(() => expect((script as HTMLTextAreaElement).value).toBe(''))
  })

  it('keeps the script when the tab changes', async () => {
    open([])
    const user = userEvent.setup()
    await user.click(await screen.findByRole('tab', { name: 'Long video' }))
    await user.type(screen.getByLabelText(/^Script/), 'My story')
    await user.click(screen.getByRole('tab', { name: 'Short video' }))
    await user.click(screen.getByRole('tab', { name: 'Long video' }))
    expect((screen.getByLabelText(/^Script/) as HTMLTextAreaElement).value).toBe('My story')
  })

  it('shows one group with its progress, and its segments on click', async () => {
    const load = vi.spyOn(api, 'getLongVideo').mockResolvedValue({
      job: group({}),
      segments: [segment(1, 'completed'), segment(2, 'rendering'), segment(3, 'waiting'), segment(4, 'waiting')],
    })
    open([group({})])
    const bar = await screen.findByRole('progressbar', { name: 'Long video progress' })
    expect(bar.getAttribute('aria-valuenow')).toBe('26')
    expect(screen.getByText('1 of 4 segments completed · 26%')).not.toBeNull()
    expect(screen.getByText('Rendering segments')).not.toBeNull()
    expect(screen.queryByRole('button', { name: 'Cancel video' })).toBeNull()
    expect(load).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Show segments' }))
    const rows = await screen.findAllByRole('listitem')
    expect(rows.map((r) => r.textContent)).toEqual([
      '1. Chapter 10:00 to 0:30Completed',
      '2. Chapter 20:30 to 1:00Rendering',
      '3. Chapter 31:00 to 1:30Waiting',
      '4. Chapter 41:30 to 2:00Waiting',
    ])
    expect(screen.queryByRole('button', { name: /Regenerate/ })).toBeNull()
  })

  it('loads the segments once more when the list hears of the end first', async () => {
    const done = group({ stage: 'completed', segments_completed: 1, segments_total: 1 }, 'completed')
    const load = vi
      .spyOn(api, 'getLongVideo')
      .mockResolvedValueOnce({ job: group({ stage: 'merging' }), segments: [segment(1, 'rendering')] })
      .mockResolvedValue({ job: done, segments: [segment(1, 'completed')] })
    open([done])
    await userEvent.click(await screen.findByRole('button', { name: 'Show segments' }))
    expect(await screen.findByText('Rendering')).not.toBeNull()
    expect(await screen.findByText('Completed', {}, { timeout: 4500 })).not.toBeNull()
    expect(load).toHaveBeenCalledTimes(2)
  }, 10_000)

  it('regenerates only the failed segment, or gives the video up', async () => {
    const failed = group({
      stage: 'needs_attention',
      segments_completed: 3,
      segments_failed: 1,
      progress_percent: 69,
      can_cancel: true,
    })
    const others = [segment(1, 'completed'), segment(3, 'completed'), segment(4, 'completed')]
    const video = (status: api.LongSegment['status']) => ({
      job: failed,
      segments: [others[0], segment(2, status), others[1], others[2]],
    })
    vi.spyOn(api, 'getLongVideo').mockResolvedValue(video('failed'))
    const redo = vi.spyOn(api, 'regenerateLongVideoSegment').mockResolvedValue(video('waiting'))
    const cancel = vi.spyOn(api, 'cancelYouTubeJob').mockResolvedValue(failed)
    open([failed])
    expect(await screen.findByText('One segment failed')).not.toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Show segments' }))
    const row = (await screen.findAllByRole('listitem'))[1]
    expect(within(row).getByText('We could not make this part of the video.')).not.toBeNull()
    expect(screen.getAllByRole('button', { name: /Regenerate/ })).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: 'Regenerate segment 2' }))
    expect(redo).toHaveBeenCalledExactlyOnceWith('long-1', 2)
    await waitFor(() => expect(screen.queryByRole('button', { name: /Regenerate/ })).toBeNull())

    await userEvent.click(screen.getByRole('button', { name: 'Cancel video' }))
    await userEvent.click(screen.getByRole('button', { name: 'Confirm cancel' }))
    expect(cancel).toHaveBeenCalledWith('long-1')
  })

  it('can be cancelled while its segments are being made (D-116)', async () => {
    const cancel = vi.spyOn(api, 'cancelYouTubeJob').mockResolvedValue(group({ stage: 'cancelled' }, 'cancelled'))
    open([group({ can_cancel: true })])
    await userEvent.click(await screen.findByRole('button', { name: 'Cancel video' }))
    expect(cancel).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Confirm cancel' }))
    expect(cancel).toHaveBeenCalledWith('long-1')
  })

  it('says why a regeneration was refused', async () => {
    const failed = group({ stage: 'needs_attention', segments_failed: 1, can_cancel: true })
    vi.spyOn(api, 'getLongVideo').mockResolvedValue({ job: failed, segments: [segment(1, 'failed')] })
    vi.spyOn(api, 'regenerateLongVideoSegment').mockRejectedValue(new Error('This part has failed too many times.'))
    open([failed])
    await userEvent.click(await screen.findByRole('button', { name: 'Show segments' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Regenerate segment 1' }))
    expect(await screen.findByText('This part has failed too many times.')).not.toBeNull()
  })

  it('plays the one finished video of the group', async () => {
    open([
      {
        ...group({ stage: 'completed', segments_completed: 4, progress_percent: 100 }, 'completed'),
        video_url: '/api/v1/youtube/jobs/long-1/video',
      },
    ])
    expect((await screen.findByLabelText('YouTube video long-1')).getAttribute('src')).toBe(
      '/api/v1/youtube/jobs/long-1/video',
    )
    expect(screen.getByText('Ready')).not.toBeNull()
    expect(screen.queryByRole('progressbar')).toBeNull()
  })
})
