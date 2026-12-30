import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as client from '../../api/client'
import type { YouTubeJob } from '../../api/client'
import { JobProgress, formatElapsed } from './JobProgress'

const base: YouTubeJob = {
  id: 'j1',
  editable: false,
  has_making_of: false,
  status: 'rendering',
  tier: 'standard',
  pipeline: 'animated-explainer',
  mode: 'studio',
  language: 'English',
  prompt: 'Explain how bees make honey',
  target_duration_seconds: 30,
  credits_held: 25,
  credits_captured: false,
  needs_review: false,
  progress_started_at: '2026-12-22T10:00:00+00:00',
  progress_latest: { at: '2026-12-22T10:03:00+00:00', text: 'Rendering the video' },
  created_at: '2026-12-22T09:59:00+00:00',
  updated_at: '2026-12-22T10:03:00+00:00',
}

function renderWith(job: YouTubeJob) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <JobProgress job={job} />
    </QueryClientProvider>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('JobProgress (D-101)', () => {
  it('shows the newest step while the video is being made, and every step on Details', async () => {
    const getJob = vi.spyOn(client, 'getYouTubeJob').mockResolvedValue({
      ...base,
      progress: [
        { at: '2026-12-22T10:00:00+00:00', text: 'Getting started' },
        { at: '2026-12-22T10:02:05+00:00', text: 'Recording the voice' },
        { at: '2026-12-22T10:03:00+00:00', text: 'Rendering the video' },
      ],
    })
    renderWith(base)
    expect(screen.getByText('Rendering the video')).not.toBeNull()
    expect(getJob).not.toHaveBeenCalled()

    await userEvent.click(screen.getByRole('button', { name: 'Details' }))
    expect(await screen.findByText('Recording the voice')).not.toBeNull()
    expect(screen.getByText('+2:05')).not.toBeNull()
    expect(getJob).toHaveBeenCalledWith('j1')
    expect(screen.getByRole('button', { name: 'Hide details' }).getAttribute('aria-expanded')).toBe('true')
  })

  it('offers only Details for a finished video and nothing when there is no progress', () => {
    const { unmount } = renderWith({ ...base, status: 'completed' })
    expect(screen.queryByText('Rendering the video')).toBeNull()
    expect(screen.getByRole('button', { name: 'Details' })).not.toBeNull()
    unmount()
    renderWith({ ...base, progress_latest: null, progress_started_at: null })
    expect(screen.queryByRole('button', { name: 'Details' })).toBeNull()
  })

  it('says plainly when the steps cannot be loaded', async () => {
    vi.spyOn(client, 'getYouTubeJob').mockRejectedValue(new Error('network'))
    renderWith(base)
    await userEvent.click(screen.getByRole('button', { name: 'Details' }))
    expect(await screen.findByText(/could not load the steps/)).not.toBeNull()
  })

  it('formats how long the work has taken', () => {
    const from = '2026-12-22T10:00:00+00:00'
    const t = Date.parse(from)
    expect(formatElapsed(from, t + 45_000)).toBe('45 s')
    expect(formatElapsed(from, t + 12 * 60_000)).toBe('12 min')
    expect(formatElapsed(from, t + 65 * 60_000)).toBe('1 h 5 min')
  })
})
