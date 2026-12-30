import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api/client'
import YouTubeEditPage from './YouTubeEditPage'

const job: api.YouTubeJob = {
  id: 'yt-1',
  status: 'completed',
  tier: 'standard',
  pipeline: 'animated-explainer',
  mode: 'standard',
  language: 'English',
  prompt: 'How solar panels convert light',
  target_duration_seconds: 30,
  credits_held: 25,
  credits_captured: true,
  queue_position: null,
  video_url: '/api/v1/youtube/jobs/yt-1/video',
  error: null,
  needs_review: false,
  archived_at: null,
  editable: true,
  edited_from_id: null,
  has_making_of: false,
  created_at: '2026-12-16T00:00:00Z',
  updated_at: '2026-12-16T00:00:00Z',
}

const scenes: api.YouTubeScenes = {
  has_narration: true,
  scenes: [1, 2, 3].map((n) => ({
    index: n,
    start_seconds: (n - 1) * 10,
    end_seconds: n * 10,
    description: `Scene ${n} picture`,
    narration: `Words ${n}.`,
    picture_url: `/api/v1/youtube/jobs/yt-1/scenes/${n}/picture`,
  })),
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/youtube/yt-1/edit']}>
        <Routes>
          <Route path="/youtube/:jobId/edit" element={<YouTubeEditPage />} />
          <Route path="/youtube" element={<p>The YouTube page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('YouTubeEditPage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows only this video, its player and its scenes, on its own page (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeJob').mockResolvedValue(job)
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    renderPage()

    expect(await screen.findByText('How solar panels convert light')).not.toBeNull()
    expect(screen.getByRole('heading', { name: 'Edit video' })).not.toBeNull()
    const player = screen.getByLabelText('The video you are editing') as HTMLVideoElement
    expect(player.getAttribute('src')).toBe('/api/v1/youtube/jobs/yt-1/video')
    expect(player.getAttribute('preload')).toBe('metadata')
    expect(await screen.findByAltText('Scene 2: Scene 2 picture')).not.toBeNull()
    expect(screen.getByRole('link', { name: '← Back to videos' }).getAttribute('href')).toBe('/youtube')
  })


  it('goes back to the YouTube page after the edit is saved (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeJob').mockResolvedValue(job)
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    vi.spyOn(api, 'editYouTubeJob').mockResolvedValue({ ...job, id: 'yt-2', status: 'queued' })
    const user = userEvent.setup()
    renderPage()

    await user.type(await screen.findByLabelText('Scene 1 animation or camera change'), 'Make the sun spin')
    await user.click(screen.getByRole('button', { name: 'Save and make the edited video' }))
    expect(await screen.findByText('The YouTube page')).not.toBeNull()
  })

  it('says plainly when the video cannot be edited', async () => {
    vi.spyOn(api, 'getYouTubeJob').mockResolvedValue({ ...job, editable: false })
    const scenesSpy = vi.spyOn(api, 'getYouTubeScenes')
    renderPage()

    expect(await screen.findByText("This video can't be edited")).not.toBeNull()
    expect(scenesSpy).not.toHaveBeenCalled()
  })

  it('offers a retry when the video cannot be loaded', async () => {
    vi.spyOn(api, 'getYouTubeJob').mockRejectedValue(new Error('We could not find that YouTube video job.'))
    renderPage()

    expect(await screen.findByText('We could not load this video')).not.toBeNull()
  })
})
