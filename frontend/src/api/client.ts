import type { components } from './schema'
import type { VoiceChoice } from '../features/create/voice/types'

export type Config = components['schemas']['ConfigOut']
export type Job = components['schemas']['JobOut']

export class ApiError extends Error {
  status: number
  code: string
  /** Per-field messages from the server ({field: message}); empty when the error is not about one field. */
  fields: Record<string, string>
  constructor(status: number, message: string, code = 'unknown', fields: Record<string, string> = {}) {
    super(message)
    this.status = status
    this.code = code
    this.fields = fields
  }
}

function toFields(value: unknown): Record<string, string> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const out: Record<string, string> = {}
  for (const [key, msg] of Object.entries(value)) if (typeof msg === 'string') out[key] = msg
  return out
}

/** Network-level failure (no HTTP response). */
export class NetworkError extends Error {}

function detailToMessage(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((d) => (d && typeof d === 'object' && 'msg' in d ? String((d as { msg: unknown }).msg) : ''))
      .filter(Boolean)
    if (msgs.length) return msgs.join('; ')
  }
  return fallback
}

export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, { credentials: 'same-origin', ...init })
  } catch {
    throw new NetworkError('Network error')
  }
  if (!res.ok) {
    let detail: unknown
    let code = 'unknown'
    let fields: Record<string, string> = {}
    try {
      const body = await res.json()
      detail = body.detail
      if (typeof body.code === 'string') code = body.code
      fields = toFields(body.fields)
    } catch {
      /* non-JSON body */
    }
    throw new ApiError(res.status, detailToMessage(detail, `Request failed (${res.status})`), code, fields)
  }
  // 204 has no body. A 202 may carry one (POST /my-voices answers the new voice) or not (forgot password).
  if (res.status === 204) return undefined as T
  if (res.status === 202) {
    const text = await res.text()
    return (text ? JSON.parse(text) : undefined) as T
  }
  return (await res.json()) as T
}

export const getConfig = () => request<Config>('/api/v1/config')

export const getJob = (id: string) => request<Job>(`/api/v1/jobs/${encodeURIComponent(id)}`)

/** Approve a job. `bannerId` is the customer's chosen banner (D-067); `speakerName` is the name on the closing card. Each is sent only when given. */
export function approveJob(id: string, bannerId?: string, speakerName?: string): Promise<Job> {
  const url = `/api/v1/jobs/${encodeURIComponent(id)}/approve`
  const payload: { banner_id?: string; speaker_name?: string } = {}
  if (bannerId !== undefined) payload.banner_id = bannerId
  if (speakerName !== undefined) payload.speaker_name = speakerName
  if (Object.keys(payload).length === 0) return request<Job>(url, { method: 'POST' })
  return request<Job>(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
}

/**
 * Start a job. `scriptId` is sent instead of the text, only for a saved script the customer did not
 * change (the server fills in the text); otherwise the text is sent. The language always goes.
 */
export function createJob(
  image: File,
  script: string,
  language: string,
  scriptId?: string,
  consent?: { consent: boolean; version: string },
  voice?: VoiceChoice,
): Promise<Job> {
  const body = new FormData()
  body.append('image', image)
  if (scriptId) body.append('script_id', scriptId)
  else body.append('script', script)
  body.append('language', language)
  if (consent?.consent) {
    body.append('consent', 'true')
    body.append('consent_version', consent.version)
  }
  // The default voice sends no voice field at all, so the request is the same as before voices existed.
  if (voice?.kind === 'preset') {
    body.append('voice_kind', 'preset')
    body.append('voice_preset_id', voice.presetId)
  } else if (voice?.kind === 'spoken') {
    body.append('voice_kind', 'spoken')
    body.append('voice_recording', voice.recording, voice.recording.type.includes('mp4') ? 'recording.m4a' : 'recording.webm')
    body.append('voice_consent', 'true')
    body.append('voice_consent_version', voice.consentVersion)
  } else if (voice?.kind === 'my_voice') {
    body.append('voice_kind', 'my_voice')
    body.append('my_voice_id', voice.myVoiceId)
  }
  return request<Job>('/api/v1/jobs', { method: 'POST', body })
}

/** A preset voice's stored sample clip (audio/wav). Needs the login cookie when served from our API. */
export async function fetchSample(presetId: string, language: string, sampleUrl?: string | null): Promise<Blob> {
  const url =
    sampleUrl?.trim() ||
    `/api/v1/voice-presets/${encodeURIComponent(presetId)}/sample?language=${encodeURIComponent(language)}`
  const isSameOrigin = url.startsWith('/') && !url.startsWith('//')
  let res: Response
  try {
    res = await fetch(url, isSameOrigin ? { credentials: 'same-origin' } : undefined)
  } catch {
    throw new NetworkError('Network error')
  }
  if (!res.ok) throw new ApiError(res.status, 'Sample not available', 'sample_not_found')
  return res.blob()
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})
const post: RequestInit = { method: 'POST' }

export type User = components['schemas']['UserOut']

/** TanStack Query key for the logged-in user. One key for the whole app (screens, guard, account). */
export const meKey = ['me'] as const

// Auth (M2 contract, T-200). The session is an HttpOnly cookie the page cannot read.
export const signup = (name: string, email: string, password: string) =>
  request<User>('/api/v1/auth/signup', json({ name, email, password }))
export const login = (email: string, password: string) =>
  request<User>('/api/v1/auth/login', json({ email, password }))
export const logout = () => request<void>('/api/v1/auth/logout', post)
export const logoutAll = () => request<void>('/api/v1/auth/logout-all', post)
export const getMe = () => request<User>('/api/v1/auth/me')
export const verifyEmail = (token: string) => request<void>('/api/v1/auth/verify-email', json({ token }))
export const resendVerification = () => request<void>('/api/v1/auth/verify-email/resend', post)
export const forgotPassword = (email: string) => request<void>('/api/v1/auth/password/forgot', json({ email }))
export const checkResetToken = (token: string) =>
  request<components['schemas']['ResetCheckOut']>('/api/v1/auth/password/reset/check', json({ token }))
export const resetPassword = (token: string, password: string) =>
  request<void>('/api/v1/auth/password/reset', json({ token, password }))
export const changePassword = (currentPassword: string, newPassword: string) =>
  request<void>('/api/v1/auth/password/change', json({ current_password: currentPassword, new_password: newPassword }))

// Wallet (M3 contract, T-300). Amounts are whole credits decided by the server; never compute them here.
export type Wallet = components['schemas']['WalletOut']
export type Transactions = components['schemas']['TransactionsOut']
export type LedgerEntry = components['schemas']['LedgerEntryOut']

/** TanStack Query keys for the wallet. Invalidate `walletKey` after anything that can charge. */
export const walletKey = ['wallet'] as const
export const transactionsKey = (page: number, pageSize: number) => ['wallet', 'transactions', page, pageSize] as const

export const getWallet = () => request<Wallet>('/api/v1/wallet')
export const getTransactions = (page = 1, pageSize = 20) =>
  request<Transactions>(`/api/v1/wallet/transactions?page=${page}&page_size=${pageSize}`)

// Payments (M4 contract, T-410). The server decides every amount; the browser sends only the credits wanted.
export type PaymentOrder = components['schemas']['OrderOut']
export type PaymentOrderStatus = components['schemas']['OrderStatusOut']
export type PaymentVerified = components['schemas']['VerifyOut']
export type PaymentProof = components['schemas']['MockCompleteOut']

// Price, payment fee and total for an amount of credits (D-060). Shown as returned; never computed in the browser.
export type PaymentQuote = components['schemas']['QuoteOut']
export const quoteKey = (credits: number) => ['payment-quote', credits] as const
export const getQuote = (credits: number) => request<PaymentQuote>(`/api/v1/payments/quote?credits=${credits}`)

export const createOrder = (credits: number) => request<PaymentOrder>('/api/v1/payments/orders', json({ credits }))
export const getOrder = (orderId: string) =>
  request<PaymentOrderStatus>(`/api/v1/payments/orders/${encodeURIComponent(orderId)}`)
export const verifyPayment = (orderId: string, razorpayPaymentId: string, razorpaySignature: string) =>
  request<PaymentVerified>(
    '/api/v1/payments/verify',
    json({ order_id: orderId, razorpay_payment_id: razorpayPaymentId, razorpay_signature: razorpaySignature }),
  )
/** Mock mode only: what Checkout's handler would give the browser. 404 in any other mode. */
export const mockCompletePayment = (orderId: string, outcome: 'captured' | 'failed') =>
  request<PaymentProof>('/api/v1/payments/mock/complete', json({ order_id: orderId, outcome }))

// Job list (M5 contract, T-501). Home and Videos read it; the server filters and pages.
export type JobSummary = components['schemas']['JobSummaryOut']
export type JobsPage = components['schemas']['JobsOut']
export type JobListParams = { status?: string; q?: string; page?: number; page_size?: number }

export const jobListKey = (params: JobListParams = {}) => ['jobs', params] as const

export function listJobs(params: JobListParams = {}) {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') qs.set(k, String(v))
  const query = qs.toString()
  return request<JobsPage>(`/api/v1/jobs${query ? `?${query}` : ''}`)
}

// Saved scripts (M5 contract, T-504). Script text is plain text; the server decides what counts as a duplicate.
export type SavedScript = components['schemas']['ScriptOut']
export type ScriptsPage = components['schemas']['ScriptsOut']
export type ScriptLanguagesInfo = components['schemas']['SupportedLanguagesOut']
export type GenerateScriptRequest = components['schemas']['GenerateScriptIn']
export type GeneratedScriptResult = components['schemas']['GenerateScriptOut']
export type ScriptListParams = { q?: string; language?: string; page?: number; page_size?: number }

/** Prefix of every saved-script query: invalidate it after a delete or a job that saves or touches a script. */
export const scriptsKey = ['scripts'] as const
export const scriptLanguagesKey = ['scripts', 'languages'] as const
export const scriptListKey = (params: ScriptListParams = {}) => ['scripts', 'list', params] as const
export const scriptKey = (id: string) => ['scripts', 'one', id] as const

export function listScripts(params: ScriptListParams = {}) {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') qs.set(k, String(v))
  const query = qs.toString()
  return request<ScriptsPage>(`/api/v1/scripts${query ? `?${query}` : ''}`)
}
export const getScript = (id: string) => request<SavedScript>(`/api/v1/scripts/${encodeURIComponent(id)}`)
export const getScriptLanguages = () => request<ScriptLanguagesInfo>('/api/v1/scripts/languages')
export const generateScriptFromIdea = (body: GenerateScriptRequest) =>
  request<GeneratedScriptResult>('/api/v1/scripts/generate', json(body))
/** My scripts → New script: saved without making a voice; the server applies the Create checks. */
export const createScript = (language: string, text: string) =>
  request<SavedScript>('/api/v1/scripts', json({ language, text }))
export const deleteScript = (id: string) =>
  request<void>(`/api/v1/scripts/${encodeURIComponent(id)}`, { method: 'DELETE' })

/** A job's video as a file, for "Download video" on the same page. Our route checks the owner and
 * redirects to the provider's file (D-065), which allows cross-origin reads, so the browser can
 * save it without opening a new tab. */
export async function fetchVideoFile(videoPath: string): Promise<Blob> {
  const res = await fetch(videoPath, { credentials: 'same-origin' })
  if (res.status === 410) throw new ApiError(410, 'This video has expired. Videos are kept for 30 days.', 'video_expired')
  if (!res.ok) throw new ApiError(res.status, 'We could not download the video. Please try again.', 'download_failed')
  return res.blob()
}

// Banners (D-067): the customer's own logo or banner images; one is chosen for each video.
export type Banner = components['schemas']['BannerOut']
export const bannersKey = ['banners'] as const
export const listBanners = () => request<components['schemas']['BannersOut']>('/api/v1/banners')
export function createBanner(name: string, file: File): Promise<Banner> {
  const body = new FormData()
  body.append('name', name)
  body.append('image', file)
  return request<Banner>('/api/v1/banners', { method: 'POST', body })
}
export const deleteBanner = (id: string) =>
  request<void>(`/api/v1/banners/${encodeURIComponent(id)}`, { method: 'DELETE' })

// Credit line (brand cards): the agency's "Created by" line on the closing card of every video.
export type Credit = components['schemas']['CreditOut']
export type CreditBody = components['schemas']['CreditIn']
export const creditKey = ['account', 'credit'] as const
export const getCredit = () => request<Credit>('/api/v1/account/credit')
export const saveCredit = (body: CreditBody) =>
  request<Credit>('/api/v1/account/credit', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

// My voices (T-593, D-079): the customer's own cloned voices. The server decides the price, the cap and every status.
export type MyVoice = components['schemas']['MyVoiceOut']
export type MyVoices = components['schemas']['MyVoicesOut']
export type MyVoiceStatus = MyVoice['status']

/** Prefix of every My voices query: invalidate it after a clone, a delete or a status change. */
export const myVoicesKey = ['my-voices'] as const
export const myVoiceKey = (id: string) => ['my-voices', 'one', id] as const

export const listMyVoices = () => request<MyVoices>('/api/v1/my-voices')
export const getMyVoice = (id: string) => request<MyVoice>(`/api/v1/my-voices/${encodeURIComponent(id)}`)
/** Starts the copy (202, status `cloning`; poll `getMyVoice`). `consentVersion` is the wording the customer saw. */
export function createMyVoice(
  name: string,
  sample: Blob,
  consentVersion: string,
  idempotencyKey?: string,
): Promise<MyVoice> {
  const body = new FormData()
  body.append('name', name)
  body.append('sample', sample, sample.type.includes('mp4') ? 'sample.m4a' : 'sample.webm')
  body.append('voice_consent', 'true')
  body.append('voice_consent_version', consentVersion)
  return request<MyVoice>('/api/v1/my-voices', {
    method: 'POST',
    body,
    headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined,
  })
}
export const deleteMyVoice = (id: string) =>
  request<void>(`/api/v1/my-voices/${encodeURIComponent(id)}`, { method: 'DELETE' })

/** A ready voice's preview clip. Needs the login cookie, so it is fetched, not linked. */
export async function fetchMyVoicePreview(id: string): Promise<Blob> {
  let res: Response
  try {
    res = await fetch(`/api/v1/my-voices/${encodeURIComponent(id)}/preview`, { credentials: 'same-origin' })
  } catch {
    throw new NetworkError('Network error')
  }
  if (!res.ok) throw new ApiError(res.status, 'Preview not available', 'preview_not_found')
  return res.blob()
}

// OpenMontage YouTube Video pipeline (separate from Talking Heads; shares auth, credits, and storage).
// Generated from the backend contract (src/api/openapi.json), like every other API type.
export type YouTubeConfig = components['schemas']['YouTubeConfigOut']
export type YouTubeMode = components['schemas']['YouTubeModeOut']
export type YouTubeModeId = YouTubeMode['id']
export type CreateYouTubeJobBody = components['schemas']['CreateYouTubeJobIn']
export type YouTubeJob = components['schemas']['YouTubeJobOut']
export type YouTubeJobStatus = YouTubeJob['status']

export interface YouTubeQueueStats {
  queued: number
  active: number
  desired_workers: number
  min_workers: number
  max_workers: number
}

export const youtubeConfigKey = ['youtube', 'config'] as const
export const youtubeJobsKey = ['youtube', 'jobs'] as const
export const youtubeQueueStatsKey = ['youtube', 'queue-stats'] as const

export const getYouTubeConfig = () => request<YouTubeConfig>('/api/v1/youtube/config')
/** The newest 50 videos; `archived` gives the archived ones instead (D-105). */
export const listYouTubeJobs = (archived = false) =>
  request<{ items: YouTubeJob[] }>(`/api/v1/youtube/jobs${archived ? '?archived=true' : ''}`)
export const youtubeArchivedJobsKey = ['youtube', 'jobs', 'archived'] as const
export const getYouTubeJob = (id: string) =>
  request<YouTubeJob>(`/api/v1/youtube/jobs/${encodeURIComponent(id)}`)
export const getYouTubeQueueStats = () => request<YouTubeQueueStats>('/api/v1/youtube/queue-stats')
export const createYouTubeJob = (body: CreateYouTubeJobBody, idempotencyKey?: string) =>
  request<YouTubeJob>('/api/v1/youtube/jobs', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
    },
    body: JSON.stringify(body),
  })
// D-105: a video is never deleted. A finished one is archived or restored; a queued one is
// cancelled, which returns its credits.
const youtubeJobAction = (id: string, action: 'archive' | 'restore' | 'cancel') =>
  request<YouTubeJob>(`/api/v1/youtube/jobs/${encodeURIComponent(id)}/${action}`, { method: 'POST' })
export const archiveYouTubeJob = (id: string) => youtubeJobAction(id, 'archive')
export const restoreYouTubeJob = (id: string) => youtubeJobAction(id, 'restore')
export const cancelYouTubeJob = (id: string) => youtubeJobAction(id, 'cancel')
// D-106: a finished video is edited scene by scene; the edit is a new, free video.
export type YouTubeScenes = components['schemas']['YouTubeScenesOut']
export type YouTubeScene = components['schemas']['YouTubeSceneOut']
export type SceneEdit = components['schemas']['SceneEditIn']
export const getYouTubeScenes = (id: string) =>
  request<YouTubeScenes>(`/api/v1/youtube/jobs/${encodeURIComponent(id)}/scenes`)
export type EditYouTubeJobBody = components['schemas']['EditYouTubeJobIn']
export const editYouTubeJob = (id: string, body: EditYouTubeJobBody) =>
  request<YouTubeJob>(`/api/v1/youtube/jobs/${encodeURIComponent(id)}/edit`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

// Character Studio: a YouTube job whose character is the customer's own pictures. Only creating
// and listing differ; status, video, cancel and archive are the job calls above.
export interface NewCharacterVideo {
  main: File
  references: { file: File; label: string }[]
  prompt: string
  durationSeconds: 15 | 30
}
/** A ready-made character: its small picture, and one sheet with every view, pose and expression. */
export type PredefinedCharacter = components['schemas']['PredefinedCharacterOut']
export const predefinedCharactersKey = ['youtube', 'characters'] as const
export const listPredefinedCharacters = () =>
  request<{ items: PredefinedCharacter[] }>('/api/v1/youtube/characters')
export const createPredefinedCharacterJob = (
  characterId: string,
  video: Pick<NewCharacterVideo, 'prompt' | 'durationSeconds'>,
  idempotencyKey: string,
) =>
  request<YouTubeJob>(`/api/v1/youtube/characters/${encodeURIComponent(characterId)}/jobs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Idempotency-Key': idempotencyKey },
    body: JSON.stringify({ prompt: video.prompt, target_duration_seconds: video.durationSeconds }),
  })
export const characterJobsKey = ['youtube', 'jobs', 'character'] as const
export const listCharacterJobs = () => request<{ items: YouTubeJob[] }>('/api/v1/youtube/character-jobs')
/** Sends the pictures as files. Call it only once the customer has confirmed they may use them. */
export function createCharacterJob(video: NewCharacterVideo, idempotencyKey: string): Promise<YouTubeJob> {
  const body = new FormData()
  body.append('main_image', video.main)
  for (const { file, label } of video.references) {
    body.append('reference_images', file)
    body.append('reference_labels', label)
  }
  body.append('prompt', video.prompt)
  body.append('target_duration_seconds', String(video.durationSeconds))
  body.append('rights_confirmed', 'true')
  return request<YouTubeJob>('/api/v1/youtube/character-jobs', {
    method: 'POST',
    headers: { 'Idempotency-Key': idempotencyKey },
    body,
  })
}

