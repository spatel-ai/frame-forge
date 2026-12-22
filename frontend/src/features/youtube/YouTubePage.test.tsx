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

  it('confirms and deletes a finished YouTube job', async () => {
    vi.spyOn(api, 'getYouTubeConfig').mockResolvedValue(baseConfig)
    vi.spyOn(api, 'getYouTubeQueueStats').mockResolvedValue({
      queued: 0,
      active: 0,
      desired_workers: 1,
      min_workers: 1,
      max_workers: 3,
    })
    let jobs: api.YouTubeJob[] = [
      {
        id: 'yt-del-1',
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
        video_url: '/api/v1/youtube/jobs/yt-del-1/video',
        error: null,
        needs_review: false,
        created_at: '2026-12-16T00:00:00Z',
        updated_at: '2026-12-16T00:00:00Z',
      },
    ]
    vi.spyOn(api, 'listYouTubeJobs').mockImplementation(async () => ({ items: [...jobs] }))
    const deleteSpy = vi.spyOn(api, 'deleteYouTubeJob').mockImplementation(async (id) => {
      jobs = jobs.filter((j) => j.id !== id)
    })

    const user = userEvent.setup()
    renderPage()

    expect(await screen.findByText('How solar panels convert light')).not.toBeNull()
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    expect(screen.getByRole('button', { name: 'Confirm delete' })).not.toBeNull()

    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(deleteSpy).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'Delete' }))
    await user.click(screen.getByRole('button', { name: 'Confirm delete' }))

    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('yt-del-1'))
    expect(await screen.findByText('No YouTube videos yet')).not.toBeNull()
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
