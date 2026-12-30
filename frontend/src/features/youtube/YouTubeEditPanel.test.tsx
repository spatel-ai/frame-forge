import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api/client'
import { YouTubeEditPanel } from './YouTubeEditPanel'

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
  scenes: [
    { index: 1, start_seconds: 0, end_seconds: 10, description: 'The sun rises', narration: 'Morning comes.',
      picture_url: '/api/v1/youtube/jobs/yt-1/scenes/1/picture' },
    { index: 2, start_seconds: 10, end_seconds: 20, description: 'Light hits the panel', narration: 'Light lands.',
      picture_url: '/api/v1/youtube/jobs/yt-1/scenes/2/picture' },
    { index: 3, start_seconds: 20, end_seconds: 30, description: 'The house lights up', narration: 'Power flows.',
      picture_url: '/api/v1/youtube/jobs/yt-1/scenes/3/picture' },
  ],
}

function renderPanel(onQueued = vi.fn(), onClose = vi.fn()) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={qc}>
      <YouTubeEditPanel job={job} onClose={onClose} onQueued={onQueued} />
    </QueryClientProvider>,
  )
  return { onQueued, onClose }
}

describe('YouTubeEditPanel', () => {
  afterEach(() => vi.restoreAllMocks())

  it('lists the scenes in their order and sends only what changed (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    const editSpy = vi.spyOn(api, 'editYouTubeJob').mockResolvedValue({ ...job, id: 'yt-2', status: 'queued' })
    const user = userEvent.setup()
    const { onQueued } = renderPanel()

    expect(await screen.findByText('The sun rises')).not.toBeNull()
    expect(screen.getByText('0:10–0:20')).not.toBeNull()
    const save = screen.getByRole('button', { name: 'Save and make the edited video' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    expect(screen.getByText('Free · the original video stays')).not.toBeNull()

    const narration = screen.getByLabelText('Scene 2 narration')
    await user.clear(narration)
    await user.type(narration, 'new words')
    // Scenes cannot be moved: the story's words follow each other (D-106).
    expect(screen.queryByRole('button', { name: /Move scene/ })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Remove scene 1' }))
    expect(screen.getByRole('button', { name: 'Undo remove scene 1' })).not.toBeNull()
    expect(screen.getByText('Check that the next scene’s words still make sense.')).not.toBeNull()
    expect(save.disabled).toBe(false)
    await user.click(save)

    await waitFor(() =>
      expect(editSpy).toHaveBeenCalledWith('yt-1', {
        scenes: [{ source_index: 2, narration: 'new words' }, { source_index: 3 }],
      }),
    )
    await waitFor(() => expect(onQueued).toHaveBeenCalled())
  })

  it('sends an animation change on its own', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    const editSpy = vi.spyOn(api, 'editYouTubeJob').mockResolvedValue({ ...job, id: 'yt-2', status: 'queued' })
    const user = userEvent.setup()
    renderPanel()

    await user.type(await screen.findByLabelText('Scene 1 animation or camera change'), 'make the sun spin')
    await user.click(screen.getByRole('button', { name: 'Save and make the edited video' }))
    await waitFor(() =>
      expect(editSpy).toHaveBeenCalledWith('yt-1', {
        scenes: [{ source_index: 1, instruction: 'make the sun spin' }, { source_index: 2 }, { source_index: 3 }],
      }),
    )
  })

  it('shows the server message when the edit is refused', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    vi.spyOn(api, 'editYouTubeJob').mockRejectedValue(
      new api.ApiError(409, 'This video already has an edit in progress. Please wait until it is ready.', 'edit_in_progress'),
    )
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Remove scene 2' }))
    await user.click(screen.getByRole('button', { name: 'Save and make the edited video' }))
    expect(
      await screen.findByText('This video already has an edit in progress. Please wait until it is ready.'),
    ).not.toBeNull()
  })

  it('stops narration longer than the voice can speak, before any request (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    const editSpy = vi.spyOn(api, 'editYouTubeJob')
    const user = userEvent.setup()
    renderPanel()

    const narration = await screen.findByLabelText('Scene 1 narration')
    await user.clear(narration)
    await user.click(narration)
    await user.paste('a'.repeat(790))
    const save = screen.getByRole('button', { name: 'Save and make the edited video' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    expect(
      screen.getByText('The narration is too long for the voice: at most 800 characters in all. Shorten some scenes’ words.'),
    ).not.toBeNull()
    expect(editSpy).not.toHaveBeenCalled()
  })

  it('has no narration fields for a video without a voice', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue({ ...scenes, has_narration: false })
    renderPanel()

    expect(await screen.findByText('The sun rises')).not.toBeNull()
    expect(screen.queryByLabelText('Scene 1 narration')).toBeNull()
    expect(screen.getByLabelText('Scene 1 animation or camera change')).not.toBeNull()
  })

  it('shows a picture of every scene, and "No preview" when one cannot load (D-106 edit page)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    renderPanel()

    const first = (await screen.findByAltText('Scene 1: The sun rises')) as HTMLImageElement
    expect(first.getAttribute('src')).toBe('/api/v1/youtube/jobs/yt-1/scenes/1/picture')
    fireEvent.error(screen.getByAltText('Scene 2: Light hits the panel'))
    expect(screen.getByRole('img', { name: 'Scene 2: no preview' })).not.toBeNull()
    expect(screen.getByAltText('Scene 3: The house lights up')).not.toBeNull()
  })

  it('plays a scene inside its own card, from its start, and shows the picture again at its end (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Play scene 2' }))
    const player = screen.getByLabelText('Scene 2 playing') as HTMLVideoElement
    expect(player.getAttribute('src')).toBe('/api/v1/youtube/jobs/yt-1/video#t=10,20')
    expect(screen.queryByAltText('Scene 2: Light hits the panel')).toBeNull()
    fireEvent.loadedMetadata(player)
    expect(player.currentTime).toBe(10)
    expect(play).toHaveBeenCalled()

    player.currentTime = 15
    fireEvent.timeUpdate(player)
    expect(screen.queryByLabelText('Scene 2 playing')).not.toBeNull()
    player.currentTime = 20
    fireEvent.timeUpdate(player)
    expect(screen.queryByLabelText('Scene 2 playing')).toBeNull()
    expect(screen.getByAltText('Scene 2: Light hits the panel')).not.toBeNull()
  })

  it('plays one scene at a time (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Play scene 1' }))
    await user.click(screen.getByRole('button', { name: 'Play scene 3' }))
    expect(screen.queryByLabelText('Scene 1 playing')).toBeNull()
    expect(screen.getByLabelText('Scene 3 playing')).not.toBeNull()
    expect(screen.getByAltText('Scene 1: The sun rises')).not.toBeNull()
  })

  it('sends one change for the whole video, even when no scene changed (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    const editSpy = vi.spyOn(api, 'editYouTubeJob').mockResolvedValue({ ...job, id: 'yt-2', status: 'queued' })
    const user = userEvent.setup()
    renderPanel()

    const whole = await screen.findByLabelText('Change for the whole video (optional)')
    expect(screen.getByText(/takes about as long as a new video/)).not.toBeNull()
    await user.type(whole, '  Make   every panel blue  ')
    await user.click(screen.getByRole('button', { name: 'Save and make the edited video' }))
    await waitFor(() =>
      expect(editSpy).toHaveBeenCalledWith('yt-1', {
        scenes: [{ source_index: 1 }, { source_index: 2 }, { source_index: 3 }],
        video_instruction: 'Make every panel blue',
      }),
    )
  })

  it('keeps Save off when the whole-video change is too long (D-106)', async () => {
    vi.spyOn(api, 'getYouTubeScenes').mockResolvedValue(scenes)
    renderPanel()

    const whole = await screen.findByLabelText('Change for the whole video (optional)')
    fireEvent.change(whole, { target: { value: 'x'.repeat(501) } })
    const save = screen.getByRole('button', { name: 'Save and make the edited video' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
  })
})
