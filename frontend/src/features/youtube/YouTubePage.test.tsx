import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../../api/client'
import YouTubePage from './YouTubePage'

const baseConfig: api.YouTubeConfig = {
  enabled: true,
  languages: ['English', 'Hindi', 'Punjabi'],
  modes: [
    { id: 'standard', label: 'Standard', description: 'A quick animated video.', available: true },
    { id: 'studio', label: 'Studio', description: 'Full creative process for richer animation.', available: true },
    { id: 'cinematic', label: 'Cinematic', description: 'Film-like 3D video. Coming soon.', available: false },
  ],
  tiers: [
    {
      id: 'standard',
      label: 'Standard (Templates & Free Stock)',
      description: 'Programmatic templates + free stock',
      credits_per_30s: 25,
    },
    {
      id: 'premium',
      label: 'Premium (AI Video Clips)',
      description: 'AI video clips for hero scenes',
      credits_per_30s: 150,
    },
  ],
  pipelines: [
    { id: 'animated-explainer', label: 'Explainer Video', description: 'Explainer' },
    { id: 'documentary-montage', label: 'Documentary Montage', description: 'Montage' },
    { id: 'cinematic', label: 'Cinematic Story', description: 'Cinematic' },
  ],
  min_duration_seconds: 15,
  max_duration_seconds: 180,
  render_runtime: 'hyperframes',
  min_workers: 1,
  max_workers: 3,
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <YouTubePage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('YouTubePage', () => {
  afterEach(() => vi.restoreAllMocks())

  it('queues a standard YouTube job, shows queue position, and switches credit cost with tier/duration', async () => {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 2,
      active: 3,
      desired_workers: 3,
      min_workers: 1,
      max_workers: 3,
    })
    const jobs: api.YouTubeJob[] = []
    vi.spyOn(api, 'listYouTubeJobs').mockImplementation(async () => ({ items: [...jobs] }))
    vi.spyOn(api, 'createYouTubeJob').mockImplementation(async (body) => {
      const created: api.YouTubeJob = {
        id: 'yt-1',
        editable: false,
        status: 'queued',
        tier: body.tier,
        pipeline: body.pipeline,
        mode: body.mode,
        language: body.language,
        prompt: body.prompt,
        target_duration_seconds: body.target_duration_seconds,
        credits_held: body.tier === 'premium' ? 300 : 50,
        credits_captured: false,
        queue_position: 3,
        video_url: null,
        error: null,
        needs_review: false,
        created_at: '2026-12-16T00:00:00Z',
        updated_at: '2026-12-16T00:00:00Z',
      }
      jobs.unshift(created)
      return created
    })

    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByText('YouTube Video Studio')).not.toBeNull()
    expect(await screen.findByText('Workers: 3/3')).not.toBeNull()
    expect(screen.getByRole('button', { name: /Generate YouTube video · 25 credits/ })).not.toBeNull()

    await user.selectOptions(screen.getByLabelText('Target length'), '60')
    expect(screen.getByRole('button', { name: /Generate YouTube video · 50 credits/ })).not.toBeNull()

    await user.type(screen.getByLabelText(/Video topic or prompt/), 'How solar panels work')
    await user.click(screen.getByRole('button', { name: /Generate YouTube video · 50 credits/ }))

    await waitFor(() =>
      expect(api.createYouTubeJob).toHaveBeenCalledWith(
        {
          prompt: 'How solar panels work',
          language: 'English',
          pipeline: 'animated-explainer',
          tier: 'standard',
          mode: 'standard',
          target_duration_seconds: 60,
        },
        expect.any(String),
      ),
    )
    expect(await screen.findByText('Queued (#3 in queue)')).not.toBeNull()
  })

  it('rejects short greetings like "Hi" and disables Generate button on first click while queueing', async () => {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
    vi.spyOn(api, 'listYouTubeJobs').mockResolvedValue({ items: [] })

    let resolveCreate!: (job: api.YouTubeJob) => void
    const createSpy = vi.spyOn(api, 'createYouTubeJob').mockImplementation(
      () =>
        new Promise<api.YouTubeJob>((resolve) => {
          resolveCreate = resolve
        }),
    )

    const user = userEvent.setup()
    renderPage()

    const promptInput = await screen.findByLabelText(/Video topic or prompt/)
    await user.type(promptInput, 'Hi')
    await user.click(screen.getByRole('button', { name: /Generate YouTube video/ }))

    expect(
      await screen.findByText('Describe your YouTube video idea in at least 10 characters and 2 words.'),
    ).not.toBeNull()
    expect(createSpy).not.toHaveBeenCalled()

    await user.clear(promptInput)
    await user.type(promptInput, 'How battery storage scales')
    const submitBtn = screen.getByRole('button', { name: /Generate YouTube video/ }) as HTMLButtonElement
    await user.click(submitBtn)

    await waitFor(() => expect(submitBtn.disabled).toBe(true))
    expect(createSpy).toHaveBeenCalledTimes(1)

    resolveCreate({
      id: 'yt-2',
      editable: false,
      status: 'queued',
      tier: 'standard',
      pipeline: 'animated-explainer',
      mode: 'standard',
      language: 'English',
      prompt: 'How battery storage scales',
      target_duration_seconds: 30,
      credits_held: 25,
      credits_captured: false,
      queue_position: 1,
      video_url: null,
      error: null,
      needs_review: false,
      created_at: '2026-12-16T00:00:00Z',
      updated_at: '2026-12-16T00:00:00Z',
    })
    await waitFor(() => expect((promptInput as HTMLTextAreaElement).value).toBe(''))
    // Stays disabled after submit clears the form until a new prompt is entered.
    expect(submitBtn.disabled).toBe(true)
    await user.type(promptInput, 'Another valid video topic')
    expect(submitBtn.disabled).toBe(false)
  })

  function ytJob(over: Partial<api.YouTubeJob>): api.YouTubeJob {
    return {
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
      editable: false,
      edited_from_id: null,
      created_at: '2026-12-16T00:00:00Z',
      updated_at: '2026-12-16T00:00:00Z',
      ...over,
    }
  }

  function mockStats() {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
  }

  it('archives a finished video instead of deleting it, and restores it (D-105)', async () => {
    mockStats()
    let jobs: api.YouTubeJob[] = [ytJob({})]
    // The server keeps two lists (D-105 review): the main one and the archived one.
    const listSpy = vi
      .spyOn(api, 'listYouTubeJobs')
      .mockImplementation(async (archived = false) => ({
        items: jobs.filter((j) => Boolean(j.archived_at) === archived),
      }))
    const archiveSpy = vi.spyOn(api, 'archiveYouTubeJob').mockImplementation(async (id) => {
      jobs = jobs.map((j) => (j.id === id ? { ...j, archived_at: '2026-12-23T10:00:00Z' } : j))
      return jobs[0]
    })
    const restoreSpy = vi.spyOn(api, 'restoreYouTubeJob').mockImplementation(async (id) => {
      jobs = jobs.map((j) => (j.id === id ? { ...j, archived_at: null } : j))
      return jobs[0]
    })

    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByText('How solar panels convert light')).not.toBeNull()
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
    // Two tabs above the list: the videos and the archived ones (owner, 2026-12-23).
    expect(screen.getByRole('tab', { name: 'Videos 1' }).getAttribute('aria-selected')).toBe('true')
    expect(await screen.findByRole('tab', { name: 'Archived 0' })).not.toBeNull()
    await user.click(screen.getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(archiveSpy).toHaveBeenCalledWith('yt-1'))

    const archivedTab = await screen.findByRole('tab', { name: 'Archived 1' })
    expect(await screen.findByRole('tab', { name: 'Videos 0' })).not.toBeNull()
    expect(screen.queryByText('How solar panels convert light')).toBeNull()
    expect(screen.getByText('No YouTube videos yet')).not.toBeNull()
    await user.click(archivedTab)
    expect(archivedTab.getAttribute('aria-selected')).toBe('true')
    expect(screen.getByText('How solar panels convert light')).not.toBeNull()

    await user.click(screen.getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(restoreSpy).toHaveBeenCalledWith('yt-1'))
    expect(await screen.findByText('No archived videos')).not.toBeNull()
    await user.click(await screen.findByRole('tab', { name: 'Videos 1' }))
    expect(await screen.findByRole('button', { name: 'Archive' })).not.toBeNull()
    expect(listSpy).toHaveBeenCalledWith(true)
  })

  it('offers Edit only on editable videos and marks an edited copy (D-106)', async () => {
    mockStats()
    vi.spyOn(api, 'listYouTubeJobs').mockImplementation(async (archived = false) => ({
      items: archived
        ? []
        : [
            ytJob({ id: 'yt-edit', prompt: 'Solar roofs, take two', edited_from_id: 'yt-1' }),
            ytJob({ id: 'yt-1', prompt: 'How solar panels convert light', editable: true }),
            ytJob({ id: 'yt-old', prompt: 'An old video', editable: false }),
          ],
    }))
    renderPage()

    expect(await screen.findByText('Edit of: How solar panels convert light')).not.toBeNull()
    expect(screen.getByText('Edited')).not.toBeNull()
    const editLinks = screen.getAllByRole('link', { name: 'Edit' })
    expect(editLinks.length).toBe(1)
    expect(editLinks[0].getAttribute('href')).toBe('/youtube/yt-1/edit')
  })

  it('cancels a queued video after a confirm and shows it as Cancelled (D-105)', async () => {
    mockStats()
    let jobs: api.YouTubeJob[] = [
      ytJob({ id: 'yt-q', status: 'queued', queue_position: 1, video_url: null, credits_captured: false }),
      ytJob({ id: 'yt-r', status: 'rendering', prompt: 'A video being rendered', video_url: null }),
    ]
    vi.spyOn(api, 'listYouTubeJobs').mockImplementation(async () => ({ items: [...jobs] }))
    const cancelSpy = vi.spyOn(api, 'cancelYouTubeJob').mockImplementation(async (id) => {
      jobs = jobs.map((j) => (j.id === id ? { ...j, status: 'cancelled', queue_position: null } : j))
      return jobs[0]
    })

    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByText('A video being rendered')).not.toBeNull()
    // One button: only the queued video can be cancelled; the rendering one has no action.
    expect(screen.getAllByRole('button', { name: 'Cancel video' })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()

    await user.click(screen.getByRole('button', { name: 'Cancel video' }))
    await user.click(screen.getByRole('button', { name: 'Keep it' }))
    expect(cancelSpy).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Cancel video' }))
    await user.click(screen.getByRole('button', { name: 'Confirm cancel' }))
    await waitFor(() => expect(cancelSpy).toHaveBeenCalledWith('yt-q'))
    expect(await screen.findByText('Cancelled')).not.toBeNull()
    expect(await screen.findByRole('button', { name: 'Archive' })).not.toBeNull()
  })

  it('says plainly when an archive or cancel fails (D-105)', async () => {
    mockStats()
    vi.spyOn(api, 'listYouTubeJobs').mockResolvedValue({ items: [ytJob({})] })
    vi.spyOn(api, 'archiveYouTubeJob').mockRejectedValue(
      new api.ApiError(409, 'Only a finished video can be archived.', 'job_not_finished'),
    )
    const user = userEvent.setup()
    renderPage()
    await user.click(await screen.findByRole('button', { name: 'Archive' }))
    expect(await screen.findByText('Could not update video')).not.toBeNull()
    expect(screen.getByText('Only a finished video can be archived.')).not.toBeNull()
  })

  it('shows a long prompt short with Read more and Show less', async () => {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
    const longPrompt = `${'A fox tries to catch a falling star. '.repeat(30)}The end.`
    vi.spyOn(api, 'listYouTubeJobs').mockResolvedValue({
      items: [
        {
          id: 'yt-long',
          editable: false,
          status: 'queued',
          tier: 'standard',
          pipeline: 'animated-explainer',
          mode: 'standard',
          language: 'English',
          prompt: longPrompt,
          target_duration_seconds: 30,
          credits_held: 25,
          credits_captured: false,
          queue_position: 1,
          video_url: null,
          error: null,
          needs_review: false,
          created_at: '2026-12-16T00:00:00Z',
          updated_at: '2026-12-16T00:00:00Z',
        },
      ],
    })

    const user = userEvent.setup()
    renderPage()

    const heading = await screen.findByRole('heading', { level: 3, name: /A fox tries/ })
    expect(heading.textContent).not.toContain('The end.')
    await user.click(screen.getByRole('button', { name: 'Read more' }))
    expect(heading.textContent).toContain('The end.')
    await user.click(screen.getByRole('button', { name: 'Show less' }))
    expect(heading.textContent).not.toContain('The end.')
  })

  it('stops a prompt over 4000 characters in the form, before any request', async () => {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
    vi.spyOn(api, 'listYouTubeJobs').mockResolvedValue({ items: [] })
    const createSpy = vi.spyOn(api, 'createYouTubeJob')

    const user = userEvent.setup()
    renderPage()

    const promptInput = await screen.findByLabelText(/Video topic or prompt/)
    expect(screen.getByText(/up to 4000 characters/)).not.toBeNull()
    await user.click(promptInput)
    await user.paste('story '.repeat(700))
    await user.click(screen.getByRole('button', { name: /Generate YouTube video/ }))
    expect(await screen.findByText('Keep your video idea to 4000 characters or fewer.')).not.toBeNull()
    expect(createSpy).not.toHaveBeenCalled()
  })

  it('offers Standard, Studio and a disabled Cinematic, and sends the chosen mode (D-098)', async () => {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
    const jobs: api.YouTubeJob[] = []
    vi.spyOn(api, 'listYouTubeJobs').mockImplementation(async () => ({ items: [...jobs] }))
    const createSpy = vi.spyOn(api, 'createYouTubeJob').mockImplementation(async (body) => {
      const created: api.YouTubeJob = {
        id: 'yt-studio',
        editable: false,
        status: 'queued',
        tier: body.tier ?? 'standard',
        pipeline: body.pipeline ?? 'animated-explainer',
        mode: body.mode ?? 'standard',
        language: body.language ?? 'English',
        prompt: body.prompt,
        target_duration_seconds: body.target_duration_seconds ?? 30,
        credits_held: 25,
        credits_captured: false,
        queue_position: 1,
        video_url: null,
        error: null,
        needs_review: false,
        created_at: '2026-12-22T00:00:00Z',
        updated_at: '2026-12-22T00:00:00Z',
      }
      jobs.unshift(created)
      return created
    })

    const user = userEvent.setup()
    renderPage()

    const standard = (await screen.findByRole('radio', { name: /Standard/ })) as HTMLInputElement
    const studio = screen.getByRole('radio', { name: /Studio/ }) as HTMLInputElement
    const cinematic = screen.getByRole('radio', { name: /Cinematic/ }) as HTMLInputElement
    expect(standard.checked).toBe(true)
    expect(cinematic.disabled).toBe(true)
    expect(screen.getByText('Film-like 3D video. Coming soon.')).not.toBeNull()

    await user.click(studio)
    expect(studio.checked).toBe(true)
    await user.type(screen.getByLabelText(/Video topic or prompt/), 'A fox tries to catch a falling star')
    await user.click(screen.getByRole('button', { name: /Generate YouTube video/ }))

    await waitFor(() => expect(createSpy).toHaveBeenCalled())
    expect(createSpy.mock.calls[0][0].mode).toBe('studio')
    expect(await screen.findByText(/Studio · English/)).not.toBeNull()
  })
})
