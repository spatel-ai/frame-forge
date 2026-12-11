import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  createScript,
  generateScriptFromIdea,
  getConfig,
  getMe,
  getScriptLanguages,
  getWallet,
  listScripts,
} from '../../api/client'
import type { Config, GeneratedScriptResult, SavedScript, ScriptsPage, User } from '../../api/client'
import { routes } from '../../routes'

vi.mock('../../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/client')>()),
  getConfig: vi.fn(),
  getMe: vi.fn(),
  getWallet: vi.fn(),
  listScripts: vi.fn(),
  createScript: vi.fn(),
  getScriptLanguages: vi.fn(),
  generateScriptFromIdea: vi.fn(),
}))

const config: Config = {
  provider: 'mock',
  max_audio_seconds: 60,
  max_script_chars: 800,
  max_image_mb: 1,
  languages: ['English', 'Hindi', 'Punjabi'],
  credits_per_second: 20,
  voice_price_credits: 10,
  payments: 'mock',
  razorpay_key_id: null,
  min_purchase_credits: 1000,
  max_purchase_credits: 10000,
  payment_fee_bps: 200,
  payment_fee_gst_bps: 0,
  support_email: null,
  consent_version: 'v',
  consent_text: 'ok',
  daily_video_limit: 50,
  banners_enabled: true,
}

const emptyPage: ScriptsPage = { items: [], total: 0, page: 1, page_size: 10 }

const sampleResult: GeneratedScriptResult = {
  prompt_version: '2026-12-11.v1',
  model: 'claude-opus-4-1',
  draft_model: 'claude-sonnet-4-5',
  repair_attempts: 0,
  word_count: 35,
  words_per_second: 2.5,
  supported_languages: ['English'],
  voice_verified_languages: ['English'],
  token_usage: {
    input_tokens: 840,
    output_tokens: 520,
    cache_creation_input_tokens: 0,
    cache_read_input_tokens: 620,
    calls_count: 2,
    per_call: [],
  },
  plan: {
    language: 'English',
    total_duration_seconds: 14,
    character_bible: {
      name: 'Aarav',
      personality: 'Sharp, practical mentor',
      visual_spec: '9:16 1080x1920 at 30 fps',
      voice_direction: 'Warm confident delivery at -14 LUFS',
    },
    beats: [
      { beat: 'hook', start_seconds: 0, end_seconds: 2, summary: 'Immediate opener' },
      { beat: 'setup', start_seconds: 2, end_seconds: 6, summary: 'Context framing' },
      { beat: 'turn', start_seconds: 6, end_seconds: 11, summary: 'Three-step shift' },
      { beat: 'payoff', start_seconds: 11, end_seconds: 14, summary: 'Direct CTA' },
    ],
    script_lines: [
      { speaker: 'Aarav', text: 'Stop wasting hours today.', beat: 'hook' },
      { speaker: 'Aarav', text: 'Try this three step checklist.', beat: 'payoff' },
    ],
    shot_list: [
      {
        scene_number: 1,
        beat: 'hook',
        duration_seconds: 2,
        shot_size: 'Close-up',
        camera_move: 'Slow push-in',
        on_screen_text: 'Save Hours',
        dialogue_line: 'Stop wasting hours today.',
        sfx: 'ducked beat (-20 dB)',
        transition: 'whip-cut',
        caption_safe_zone: 'Keep clear of top 12%, bottom 25%, right 10%',
      },
      {
        scene_number: 2,
        beat: 'payoff',
        duration_seconds: 12,
        shot_size: 'Medium',
        camera_move: 'Static',
        on_screen_text: 'Try Now',
        dialogue_line: 'Try this three step checklist.',
        sfx: 'resolve sting',
        transition: 'cut',
        caption_safe_zone: 'Keep clear of top 12%, bottom 25%, right 10%',
      },
    ],
    publishing_copy: {
      title: 'Faster Routine in 14 Seconds',
      description: 'Simplify your daily workflow.',
      hashtags: ['#Frameforge', '#Shorts'],
      cover_text: '3-Step Shift',
    },
  },
}

function renderScripts() {
  const router = createMemoryRouter(routes, { initialEntries: ['/scripts'] })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  )
  return userEvent.setup()
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(getConfig).mockResolvedValue(config)
  vi.mocked(getWallet).mockResolvedValue({ available_credits: 500, reserved_credits: 0, balance_credits: 500 })
  vi.mocked(getMe).mockResolvedValue({
    id: 'u1',
    name: 'Asha',
    email: 'a@example.com',
    email_verified: true,
    role: 'user',
    active_sessions: 1,
  } as User)
  vi.mocked(listScripts).mockResolvedValue(emptyPage)
  vi.mocked(getScriptLanguages).mockResolvedValue({
    required_language: 'English',
    supported_languages: ['English'],
    voice_verified_languages: ['English'],
    all_configured_languages: ['English', 'Hindi', 'Punjabi'],
    prompt_version: '2026-12-11.v1',
  })
})

describe('US-049 IdeaGeneratorPanel on My scripts', () => {
  it('validates short ideas, generates full script + shot list, and saves to My scripts', async () => {
    vi.mocked(generateScriptFromIdea).mockResolvedValue(sampleResult)
    vi.mocked(createScript).mockResolvedValue({
      id: 'saved-99',
      language: 'English',
      text: 'Stop wasting hours today. Try this three step checklist.',
      created_at: '2026-12-11T10:00:00Z',
      last_used_at: '2026-12-11T10:00:00Z',
    } as SavedScript)

    const user = renderScripts()
    await user.click(await screen.findByRole('button', { name: 'Generate from idea' }))

    expect(await screen.findByText(/Hindi, Punjabi unlock after voice verification passes/)).toBeTruthy()

    await user.click(screen.getByRole('button', { name: /Generate script/ }))
    expect(screen.getByText('Enter at least 3 characters describing your idea.')).toBeTruthy()
    expect(generateScriptFromIdea).not.toHaveBeenCalled()

    await user.type(screen.getByLabelText('What is your video idea?'), '3 morning habits for founders')
    await user.click(screen.getByLabelText('Draft with Sonnet before Opus final pass'))
    await user.click(screen.getByRole('button', { name: /Generate script/ }))

    expect(generateScriptFromIdea).toHaveBeenCalledWith({
      idea: '3 morning habits for founders',
      language: 'English',
      use_sonnet_draft: true,
    })

    const output = await screen.findByRole('region', { name: 'Generated script and shot list' }).catch(() =>
      screen.getByLabelText('Generated script and shot list'),
    )
    expect(within(output).getByText('Aarav')).toBeTruthy()
    expect(within(output).getByText('Hook (0–2 s)')).toBeTruthy()
    expect(within(output).getByText('Faster Routine in 14 Seconds')).toBeTruthy()
    expect(within(output).getByText('Tokens: 840 in / 520 out')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Save spoken script to My scripts' }))
    expect(createScript).toHaveBeenCalledWith(
      'English',
      'Stop wasting hours today. Try this three step checklist.',
    )
    expect((await screen.findByRole('link', { name: 'Use this script in Create' })).getAttribute('href')).toBe(
      '/create?script=saved-99',
    )
  })

  it('shows server policy/validation errors cleanly', async () => {
    vi.mocked(generateScriptFromIdea).mockRejectedValue(
      new ApiError(422, 'Fraud scripts cannot be created.', 'content_policy_violation'),
    )

    const user = renderScripts()
    await user.click(await screen.findByRole('button', { name: 'Generate from idea' }))
    await user.type(screen.getByLabelText('What is your video idea?'), 'Phishing scam script')
    await user.click(screen.getByRole('button', { name: /Generate script/ }))

    expect(await screen.findByText('Fraud scripts cannot be created.')).toBeTruthy()
  })
})
