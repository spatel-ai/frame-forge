import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  ApiError,
  createYouTubeJob,
  deleteYouTubeJob,
  getYouTubeConfig,
  getYouTubeQueueStats,
  listYouTubeJobs,
  youtubeConfigKey,
  youtubeJobsKey,
  youtubeQueueStatsKey,
  type YouTubeJob,
  type YouTubeModeId,
} from '../../api/client'
import { Banner, EmptyState, Pill, Skeleton } from '../../components/feedback'
import { Button, Select, SelectableCard, SelectableCardGroup, TextArea, countChars } from '../../components/form'
import { Card, ExpandableText } from '../../components/layout'
import { errMsg } from '../../lib/util'
import { invalidateWallet, useWallet } from '../../lib/wallet'
import { JobProgress } from './JobProgress'
import styles from './YouTubePage.module.css'

const ACTIVE_STATUSES = new Set(['queued', 'planning', 'assets_ready', 'rendering', 'uploading'])

const STATUS_TONE: Record<YouTubeJob['status'], 'neutral' | 'info' | 'success' | 'danger'> = {
  queued: 'neutral',
  planning: 'info',
  assets_ready: 'info',
  rendering: 'info',
  uploading: 'info',
  completed: 'success',
  failed: 'danger',
}

function statusLabel(job: YouTubeJob): string {
  if (job.status === 'queued') {
    return job.queue_position ? `Queued (#${job.queue_position} in queue)` : 'Queued'
  }
  if (job.status === 'planning') return 'Planning scenes'
  if (job.status === 'assets_ready') return 'Preparing audio & visuals'
  if (job.status === 'rendering') return 'Rendering video'
  if (job.status === 'uploading') return 'Saving video'
  if (job.status === 'completed') return 'Ready'
  return 'Failed'
}

function modeLabel(modes: { id: string; label: string }[] | undefined, id: string): string {
  return modes?.find((m) => m.id === id)?.label ?? id
}

const MIN_PROMPT_CHARS = 10
const MIN_PROMPT_WORDS = 2
/** Same limit as the server's `CreateYouTubeJobIn.prompt`. */
export const MAX_PROMPT_CHARS = 4000

function validatePrompt(raw: string): string | undefined {
  const normalized = raw.trim().replace(/\s+/g, ' ')
  if (normalized.length < MIN_PROMPT_CHARS || normalized.split(' ').filter(Boolean).length < MIN_PROMPT_WORDS) {
    return 'Describe your YouTube video idea in at least 10 characters and 2 words.'
  }
  if (countChars(normalized) > MAX_PROMPT_CHARS) {
    return `Keep your video idea to ${MAX_PROMPT_CHARS} characters or fewer.`
  }
  return undefined
}

function computeCredits(creditsPer30s: number, durationSeconds: number): number {
  const units = Math.max(1, Math.ceil(durationSeconds / 30))
  return units * creditsPer30s
}

function makeIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2, 10)}`
}

const RENDERING_STATUSES = new Set<YouTubeJob['status']>([
  'planning',
  'assets_ready',
  'rendering',
  'uploading',
])

export default function YouTubePage() {
  const queryClient = useQueryClient()
  const { data: wallet } = useWallet()

  const cfgQuery = useQuery({ queryKey: youtubeConfigKey, queryFn: getYouTubeConfig })
  const jobsQuery = useQuery({
    queryKey: youtubeJobsKey,
    queryFn: listYouTubeJobs,
    refetchInterval: (q) =>
      q.state.data?.items.some((j) => ACTIVE_STATUSES.has(j.status)) ? 3000 : false,
  })
  const statsQuery = useQuery({
    queryKey: youtubeQueueStatsKey,
    queryFn: getYouTubeQueueStats,
    refetchInterval: (q) =>
      (q.state.data?.queued ?? 0) > 0 || (q.state.data?.active ?? 0) > 0 ? 4000 : false,
  })

  const [prompt, setPrompt] = useState('')
  const [language, setLanguage] = useState('English')
  const [duration, setDuration] = useState(30)
  const [mode, setMode] = useState<YouTubeModeId>('standard')
  const [modeError, setModeError] = useState<string | undefined>()
  const [fieldError, setFieldError] = useState<string | undefined>()
  const [formError, setFormError] = useState<string | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const sentRef = useRef(false)
  const idempotencyKeyRef = useRef(makeIdempotencyKey())

  const cfg = cfgQuery.data
  const activeTier = cfg?.tiers.find((t) => t.id === 'standard') ?? cfg?.tiers[0]
  const estimatedCredits = activeTier ? computeCredits(activeTier.credits_per_30s, duration) : 25
  const notEnoughCredits = !!wallet && wallet.available_credits < estimatedCredits

  const create = useMutation({
    mutationFn: () =>
      createYouTubeJob(
        {
          prompt: prompt.trim().replace(/\s+/g, ' '),
          language,
          pipeline: 'animated-explainer',
          tier: 'standard',
          mode,
          target_duration_seconds: duration,
        },
        idempotencyKeyRef.current,
      ),
    onSettled: () => {
      sentRef.current = false
      setSubmitting(false)
    },
    onSuccess: () => {
      idempotencyKeyRef.current = makeIdempotencyKey()
      setPrompt('')
      setFieldError(undefined)
      setFormError(null)
      void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
      void queryClient.invalidateQueries({ queryKey: youtubeQueueStatsKey })
    },
    onError: (err) => {
      if (err instanceof ApiError && err.fields.prompt) {
        setFieldError(err.fields.prompt)
        setFormError(null)
      } else if (err instanceof ApiError && err.fields.mode) {
        setModeError(err.fields.mode)
        setFormError(null)
      } else {
        setFormError(errMsg(err))
      }
    },
  })

  const remove = useMutation({
    mutationFn: (id: string) => deleteYouTubeJob(id),
    onSuccess: (_data, id) => {
      setConfirmDeleteId((cur) => (cur === id ? null : cur))
      setDeleteError(null)
      void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
      void queryClient.invalidateQueries({ queryKey: youtubeQueueStatsKey })
    },
    onError: (err) => {
      setDeleteError(errMsg(err))
    },
  })

  const isBusy = submitting || create.isPending

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (sentRef.current || isBusy) return
    const promptError = validatePrompt(prompt)
    if (promptError) {
      setFieldError(promptError)
      return
    }
    sentRef.current = true
    setSubmitting(true)
    setFieldError(undefined)
    setFormError(null)
    create.mutate()
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1 className={styles.title}>YouTube Video Studio</h1>
          <p className={styles.subtitle}>
            Generate multi-scene YouTube videos from a single prompt via OpenMontage—separate from
            Talking Heads, using your Frameforge credits.
          </p>
        </div>
        {statsQuery.data && (
          <div className={styles.workerBadge} data-testid="youtube-queue-stats">
            <Pill tone="info">
              Workers: {statsQuery.data.desired_workers}/{statsQuery.data.max_workers}
            </Pill>
            <Pill tone="neutral">Queued: {statsQuery.data.queued}</Pill>
          </div>
        )}
      </header>

      {cfgQuery.isPending ? (
        <Skeleton height={240} />
      ) : cfgQuery.isError || !cfg ? (
        <Banner tone="warning" title="Could not load YouTube Studio settings">
          Check your connection and refresh the page.
        </Banner>
      ) : !cfg.enabled ? (
        <Banner tone="info" title="YouTube Video Studio is disabled">
          Ask an administrator to enable OpenMontage YouTube video generation.
        </Banner>
      ) : (
        <Card padding="lg">
          <form className={styles.form} onSubmit={handleSubmit} noValidate>
            <SelectableCardGroup legend="How to make it" error={modeError}>
              {cfg.modes.map((m) => (
                <SelectableCard
                  key={m.id}
                  value={m.id}
                  label={m.label}
                  description={m.description}
                  checked={mode === m.id}
                  disabled={!m.available}
                  onChange={() => {
                    setMode(m.id)
                    setModeError(undefined)
                  }}
                />
              ))}
            </SelectableCardGroup>

            <TextArea
              label="Video topic or prompt"
              hint={`Describe your YouTube video idea (at least 10 characters and 2 words, up to ${MAX_PROMPT_CHARS} characters).`}
              rows={4}
              max={MAX_PROMPT_CHARS}
              value={prompt}
              error={fieldError}
              onChange={(e) => {
                setPrompt(e.target.value)
                if (fieldError && !validatePrompt(e.target.value)) setFieldError(undefined)
              }}
            />

            <div className={styles.row}>
              <Select
                label="Language"
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
              >
                {cfg.languages.map((lang) => (
                  <option key={lang} value={lang}>
                    {lang}
                  </option>
                ))}
              </Select>

              <Select
                label="Target length"
                value={String(duration)}
                onChange={(e) => setDuration(Number(e.target.value))}
              >
                <option value="30">30 seconds</option>
                <option value="60">60 seconds</option>
                <option value="90">90 seconds</option>
                <option value="120">120 seconds</option>
              </Select>
            </div>

            {formError && (
              <Banner tone="danger" title="Could not queue YouTube video">
                {formError}
              </Banner>
            )}

            {notEnoughCredits && wallet && (
              <Banner
                tone="warning"
                title="Not enough credits"
                action={
                  <Link to="/wallet?buy=1">Buy credits</Link>
                }
              >
                This video needs {estimatedCredits} credits. You have {wallet.available_credits}.
              </Banner>
            )}

            <div className={styles.actions}>
              <Button
                type="submit"
                size="large"
                busy={isBusy}
                busyLabel="Queueing video…"
                disabled={notEnoughCredits || isBusy || prompt.trim().length === 0}
              >
                Generate YouTube video · {estimatedCredits} credits
              </Button>
            </div>
          </form>
        </Card>
      )}

      <section className={styles.listSection} aria-labelledby="h-youtube-jobs">
        <h2 id="h-youtube-jobs" className={styles.sectionTitle}>
          Your YouTube videos
        </h2>

        {deleteError && (
          <Banner tone="danger" title="Could not delete video">
            {deleteError}
          </Banner>
        )}

        {jobsQuery.isPending ? (
          <Skeleton height={120} />
        ) : !jobsQuery.data || jobsQuery.data.items.length === 0 ? (
          <EmptyState title="No YouTube videos yet">
            Submit a topic above to queue your first OpenMontage YouTube render.
          </EmptyState>
        ) : (
          <div className={styles.jobs}>
            {jobsQuery.data.items.map((job) => (
              <Card key={job.id} padding="md">
                <div className={styles.jobCard}>
                  <div className={styles.jobHead}>
                    <div className={styles.jobMeta}>
                      <ExpandableText as="h3" text={job.prompt} textClassName={styles.jobPrompt} />
                      <p className={styles.jobSub}>
                        {modeLabel(cfg?.modes, job.mode)} · {job.language} ·{' '}
                        {job.target_duration_seconds}s · {job.credits_held} credits
                      </p>
                    </div>
                    <div className={styles.jobHeaderActions}>
                      <Pill tone={STATUS_TONE[job.status]}>{statusLabel(job)}</Pill>
                      {!RENDERING_STATUSES.has(job.status) &&
                        (confirmDeleteId === job.id ? (
                          <>
                            <Button
                              variant="danger"
                              busy={remove.isPending}
                              busyLabel="Deleting…"
                              onClick={() => remove.mutate(job.id)}
                            >
                              Confirm delete
                            </Button>
                            <Button
                              variant="quiet"
                              disabled={remove.isPending}
                              onClick={() => setConfirmDeleteId(null)}
                            >
                              Cancel
                            </Button>
                          </>
                        ) : (
                          <Button
                            variant="quiet"
                            disabled={remove.isPending}
                            onClick={() => {
                              setDeleteError(null)
                              setConfirmDeleteId(job.id)
                            }}
                          >
                            Delete
                          </Button>
                        ))}
                    </div>
                  </div>

                  <JobProgress job={job} />

                  {job.error && (
                    <p className={styles.errorText} role="alert">
                      {job.error}
                    </p>
                  )}

                  {job.status === 'completed' && job.video_url && (
                    <div className={styles.playerWrap}>
                      <video
                        className={styles.video}
                        controls
                        src={job.video_url}
                        aria-label={`YouTube video ${job.id}`}
                      />
                      <a
                        className={styles.downloadLink}
                        href={job.video_url}
                        download={`youtube-${job.id}.mp4`}
                      >
                        Download MP4
                      </a>
                    </div>
                  )}
                </div>
              </Card>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
