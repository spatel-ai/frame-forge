import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api/client'
import { clock } from './clock'
import YouTubeMakingOfPage from './YouTubeMakingOfPage'

const pics = (n: number) => ({
  first: `/api/v1/youtube/jobs/yt-9/parts/${n}/pictures/first`,
  middle: `/api/v1/youtube/jobs/yt-9/parts/${n}/pictures/middle`,
  last: `/api/v1/youtube/jobs/yt-9/parts/${n}/pictures/last`,
})

const finished: api.YouTubeMakingOf = {
  id: 'yt-9',
  prompt: 'Bholu the station robot',
  status: 'completed',
  part_count: 2,
  video_url: '/api/v1/youtube/jobs/yt-9/video',
  parts: [
    { index: 1, status: 'done', start_seconds: 0, end_seconds: 41, narration: 'Bholu sweeps.', pictures: pics(1) },
    { index: 2, status: 'done', start_seconds: 41.4, end_seconds: 83, narration: 'Dada ji is lost.', pictures: pics(2) },
  ],
  joins: [{ after_part: 1, moment: 'Bholu on the left of the platform' }],
  drawings: [
    { id: 'kit-world-station-back', group: 'world', description: 'The station', picture_url: '/d/world' },
    { id: 'kit-bholu-waving', group: 'characters', description: 'Bholu waving', picture_url: '/d/bholu' },
    { id: 'kit-crowd-1', group: 'crowd', description: 'A man in teal', picture_url: '/d/crowd' },
  ],
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/youtube/yt-9/making-of']}>
        <Routes>
          <Route path="/youtube/:jobId/making-of" element={<YouTubeMakingOfPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('YouTubeMakingOfPage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows the parts, their pictures, the joins and the drawings of a long video (D-109)', async () => {
    vi.spyOn(api, 'getYouTubeMakingOf').mockResolvedValue(finished)
    renderPage()

    expect(await screen.findByText('Bholu the station robot')).not.toBeNull()
    expect(screen.getByRole('heading', { name: '2 parts · 1:23' })).not.toBeNull()
    expect(screen.getByText('0:41 – 1:23')).not.toBeNull()
    expect(screen.getByAltText('Part 2, middle').getAttribute('src')).toBe(pics(2).middle)
    expect(screen.getByRole('heading', { name: 'Join 1 → 2' })).not.toBeNull()
    expect(screen.getByAltText('End of part 1').getAttribute('src')).toBe(pics(1).last)
    expect(screen.getByAltText('Start of part 2').getAttribute('src')).toBe(pics(2).first)
    expect(screen.getByText(/Bholu on the left of the platform/)).not.toBeNull()
    expect(screen.getByRole('heading', { name: 'World' })).not.toBeNull()
    expect(screen.getByAltText('Bholu waving').getAttribute('src')).toBe('/d/bholu')
    expect(screen.queryByRole('heading', { name: 'Vehicles' })).toBeNull()
  })

  it('plays only the chosen part of the finished video (D-109)', async () => {
    vi.spyOn(api, 'getYouTubeMakingOf').mockResolvedValue(finished)
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderPage()

    const buttons = await screen.findAllByRole('button', { name: 'Play this part' })
    await user.click(buttons[1])
    const player = screen.getByLabelText('The finished video') as HTMLVideoElement
    expect(player.currentTime).toBe(41.4)
    expect(play).toHaveBeenCalled()
  })

  it('shows each part waiting or being made while the video is still made (D-109)', async () => {
    vi.spyOn(api, 'getYouTubeMakingOf').mockResolvedValue({
      ...finished,
      status: 'rendering',
      video_url: null,
      parts: [
        { ...finished.parts[0], start_seconds: null, end_seconds: null },
        { ...finished.parts[1], status: 'making', start_seconds: null, end_seconds: null, pictures: null },
      ],
    })
    renderPage()

    expect(await screen.findByText('Being made')).not.toBeNull()
    expect(screen.getByText('Done')).not.toBeNull()
    expect(screen.getByText('Pictures appear when this part is done.')).not.toBeNull()
    expect(screen.queryByRole('button', { name: 'Play this part' })).toBeNull()
    expect(screen.getByText(/still being made/)).not.toBeNull()
  })

  it('shows the planning step before the video has parts, and no parts or drawings yet (D-109)', async () => {
    vi.spyOn(api, 'getYouTubeMakingOf').mockResolvedValue({
      ...finished,
      status: 'rendering',
      part_count: null,
      planning_step: 'Drawing the characters and places',
      video_url: null,
      parts: [],
      joins: [],
      drawings: [],
    })
    renderPage()

    expect(await screen.findByRole('heading', { name: 'Planning the video' })).not.toBeNull()
    expect(screen.getByText('Drawing the characters and places')).not.toBeNull()
    expect(screen.queryByRole('heading', { name: 'Drawings' })).toBeNull()
    expect(screen.queryByRole('heading', { name: /\d+ parts/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Play this part' })).toBeNull()
  })

  it('says when a video has no drawings to show (D-109)', async () => {
    vi.spyOn(api, 'getYouTubeMakingOf').mockResolvedValue({ ...finished, drawings: [] })
    renderPage()
    expect(await screen.findByText(/no separate drawings/)).not.toBeNull()
  })

  it('shows an error with a retry when the page cannot load (D-109)', async () => {
    vi.spyOn(api, 'getYouTubeMakingOf').mockRejectedValue(new Error('This video was made in one piece.'))
    renderPage()
    expect(await screen.findByText('We could not load how this video was made')).not.toBeNull()
  })

  it('writes times as minutes and seconds', () => {
    expect(clock(0)).toBe('0:00')
    expect(clock(83.4)).toBe('1:23')
    expect(clock(600)).toBe('10:00')
  })
})
