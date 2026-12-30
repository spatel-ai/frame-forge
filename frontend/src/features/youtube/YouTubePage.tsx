import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  ApiError,
  archiveYouTubeJob,
  cancelYouTubeJob,
  continueYouTubeJob,
  createYouTubeJob,
  getYouTubeConfig,
  getYouTubeQueueStats,
  listYouTubeJobs,
  restoreYouTubeJob,
  youtubeArchivedJobsKey,
  youtubeConfigKey,
  youtubeJobsKey,
  youtubeQueueStatsKey,
  type YouTubeJob,
  type YouTubeModeId,
} from '../../api/client'
import { Banner, EmptyState, Pill, Skeleton } from '../../components/feedback'
import {
  Button,
  Select,
  SelectableCard,
  SelectableCardGroup,
  TextArea,
  TextField,
  countChars,
} from '../../components/form'
import { Card, ExpandableText, Tabs } from '../../components/layout'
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
  cancelled: 'neutral',
  paused: 'neutral',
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
  if (job.status === 'cancelled') return 'Cancelled'
  if (job.status === 'paused') return 'Paused'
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

/** The typed length in whole seconds, or null when it is not a whole number in range. A null
 * `max` means no maximum (D-108); the credit balance limits the length instead. */
function parseLength(raw: string, min: number, max: number | null): number | null {
  const text = raw.trim()
  if (!/^\d+$/.test(text)) return null
  const seconds = Number(text)
  return seconds >= min && (max === null || seconds <= max) ? seconds : null
}

function lengthReadout(seconds: number): string {
  const hours = Math.floor(seconds / 3600)
  const min = Math.floor((seconds % 3600) / 60)
  const sec = seconds % 60
  return (
    [hours && `${hours} h`, min && `${min} min`, sec && `${sec} s`].filter(Boolean).join(' ') ||
    '0 s'
  )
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

// Statuses a video can be archived in (D-105).
const FINISHED_STATUSES = new Set<YouTubeJob['status']>(['completed', 'failed', 'cancelled'])

type JobAction = 'archive' | 'restore' | 'cancel' | 'continue'
function runJobAction(id: string, action: JobAction): Promise<YouTubeJob> {
  if (action === 'archive') return archiveYouTubeJob(id)
  if (action === 'restore') return restoreYouTubeJob(id)
  if (action === 'continue') return continueYouTubeJob(id)
  return cancelYouTubeJob(id)
}

export default function YouTubePage() {
  const queryClient = useQueryClient()
  const { data: wallet } = useWallet()

  const cfgQuery = useQuery({ queryKey: youtubeConfigKey, queryFn: getYouTubeConfig })
  const jobsQuery = useQuery({
    queryKey: youtubeJobsKey,
    queryFn: () => listYouTubeJobs(),
    refetchInterval: (q) =>
      q.state.data?.items.some((j) => ACTIVE_STATUSES.has(j.status)) ? 3000 : false,
  })
  // Archived videos come in their own list, so none is pushed out of reach (D-105).
  const archivedQuery = useQuery({
    queryKey: youtubeArchivedJobsKey,
    queryFn: () => listYouTubeJobs(true),
  })
  const statsQuery = useQuery({
    queryKey: youtubeQueueStatsKey,
    queryFn: getYouTubeQueueStats,
    refetchInterval: (q) =>
      (q.state.data?.queued ?? 0) > 0 || (q.state.data?.active ?? 0) > 0 ? 4000 : false,
  })

  const [prompt, setPrompt] = useState('')
  const [language, setLanguage] = useState('English')
  // Typed in seconds and empty at first, so a length is never sent by accident (D-108).
  const [durationText, setDurationText] = useState('')
  const [lengthError, setLengthError] = useState<string | undefined>()
  const lengthRef = useRef<HTMLInputElement>(null)
  const [mode, setMode] = useState<YouTubeModeId>('standard')
  const [modeError, setModeError] = useState<string | undefined>()
  const [fieldError, setFieldError] = useState<string | undefined>()
  const [formError, setFormError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [confirmCancelId, setConfirmCancelId] = useState<string | null>(null)
  const [listTab, setListTab] = useState<'current' | 'archived'>('current')
  const [submitting, setSubmitting] = useState(false)
  const sentRef = useRef(false)
  const idempotencyKeyRef = useRef(makeIdempotencyKey())

  const cfg = cfgQuery.data
  const activeTier = cfg?.tiers.find((t) => t.id === 'standard') ?? cfg?.tiers[0]
  const minLength = cfg?.min_duration_seconds ?? 15
  const maxLength = cfg?.max_duration_seconds ?? null
  const lengthMessage =
    maxLength === null
      ? `Type the length in whole seconds, at least ${minLength}.`
      : `Type the length in whole seconds, from ${minLength} to ${maxLength}.`
  const duration = parseLength(durationText, minLength, maxLength)
  const estimatedCredits =
    duration === null ? null : computeCredits(activeTier?.credits_per_30s ?? 25, duration)
  const notEnoughCredits = !!wallet && estimatedCredits !== null && wallet.available_credits < estimatedCredits

  const create = useMutation({
    mutationFn: () =>
      createYouTubeJob(
        {
          prompt: prompt.trim().replace(/\s+/g, ' '),
          language,
          pipeline: 'animated-explainer',
          tier: 'standard',
          mode,
          target_duration_seconds: duration ?? 0,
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

  // D-105: videos are archived, restored or cancelled, never deleted.
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: JobAction }) => runJobAction(id, action),
    onSuccess: (_data, { id, action }) => {
      setConfirmCancelId((cur) => (cur === id ? null : cur))
      setActionError(null)
      if (action === 'cancel') void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
      void queryClient.invalidateQueries({ queryKey: youtubeQueueStatsKey })
    },
    onError: (err) => {
      setActionError(errMsg(err))
    },
  })
  const busyWith = (id: string, action: JobAction) =>
    act.isPending && act.variables?.id === id && act.variables.action === action

  const isBusy = submitting || create.isPending

  const current = jobsQuery.data?.items ?? []
  const archived = archivedQuery.data?.items ?? []

  function cancelControls(job: YouTubeJob) {
    return confirmCancelId === job.id ? (
      <>
        <Button
          variant="danger"
          busy={busyWith(job.id, 'cancel')}
          busyLabel="Cancelling…"
          onClick={() => act.mutate({ id: job.id, action: 'cancel' })}
        >
          Confirm cancel
        </Button>
        <Button variant="quiet" disabled={act.isPending} onClick={() => setConfirmCancelId(null)}>
          Keep it
        </Button>
      </>
    ) : (
      <Button
        variant="quiet"
        disabled={act.isPending}
        onClick={() => {
          setActionError(null)
          setConfirmCancelId(job.id)
        }}
      >
        Cancel video
      </Button>
    )
  }

  function jobActions(job: YouTubeJob) {
    if (job.archived_at) {
      return (
        <Button
          variant="quiet"
          busy={busyWith(job.id, 'restore')}
          busyLabel="Restoring…"
          disabled={act.isPending}
          onClick={() => act.mutate({ id: job.id, action: 'restore' })}
        >
          Restore
        </Button>
      )
    }
    if (job.status === 'paused') {
      // D-110: out of Claude's usage limit. Continue goes on from where it stopped; Cancel
      // returns the credits.
      return (
        <>
          {confirmCancelId !== job.id && (
            <Button
              busy={busyWith(job.id, 'continue')}
              busyLabel="Continuing…"
              disabled={act.isPending}
              onClick={() => {
                setActionError(null)
                act.mutate({ id: job.id, action: 'continue' })
              }}
            >
              Continue
            </Button>
          )}
          {cancelControls(job)}
        </>
      )
    }
    if (job.status === 'queued') return cancelControls(job)
    if (FINISHED_STATUSES.has(job.status)) {
      return (
        <>
          {job.editable && (
            // D-106: editing happens on its own page, with a picture of every scene.
            <Link className={styles.editLink} to={`/youtube/${encodeURIComponent(job.id)}/edit`}>
              Edit
            </Link>
          )}
        <Button
          variant="quiet"
          busy={busyWith(job.id, 'archive')}
          busyLabel="Archiving…"
          disabled={act.isPending}
          onClick={() => {
            setActionError(null)
            act.mutate({ id: job.id, action: 'archive' })
          }}
        >
          Archive
        </Button>
        </>
      )
    }
    return null
  }

  function editOf(job: YouTubeJob): string | null {
    if (!job.edited_from_id) return null
    const original = [...current, ...archived].find((j) => j.id === job.edited_from_id)
    return original ? `Edit of: ${original.prompt}` : null
  }

  function renderJob(job: YouTubeJob) {
    const editLine = editOf(job)
    return (
      <Card key={job.id} padding="md">
        <div className={styles.jobCard}>
          <div className={styles.jobHead}>
            <div className={styles.jobMeta}>
              <ExpandableText as="h3" text={job.prompt} textClassName={styles.jobPrompt} />
              <p className={styles.jobSub}>
                {modeLabel(cfg?.modes, job.mode)} · {job.language} · {job.target_duration_seconds}s ·{' '}
                {job.edited_from_id ? 'free edit' : `${job.credits_held} credits`}
              </p>
              {editLine && <p className={styles.jobSub}>{editLine}</p>}
            </div>
            <div className={styles.jobHeaderActions}>
              {job.edited_from_id && <Pill tone="info">Edited</Pill>}
              <Pill tone={STATUS_TONE[job.status]}>{statusLabel(job)}</Pill>
              {job.has_making_of ? (
                // D-109: a long video shows how it is made on its own page, from the moment it is queued.
                <Link
                  className={styles.editLink}
                  to={`/youtube/${encodeURIComponent(job.id)}/making-of`}
                >
                  Making of
                </Link>
              ) : null}
              {jobActions(job)}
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
              <a className={styles.downloadLink} href={job.video_url} download={`youtube-${job.id}.mp4`}>
                Download MP4
              </a>
            </div>
          )}

        </div>
      </Card>
    )
  }

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault()
    if (sentRef.current || isBusy) return
    const promptError = validatePrompt(prompt)
    if (promptError) setFieldError(promptError)
    if (duration === null) {
      setLengthError(lengthMessage)
      if (!promptError) lengthRef.current?.focus()
    }
    if (promptError || duration === null) return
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

              <TextField
                ref={lengthRef}
                label="Target length (seconds)"
                type="number"
                inputMode="numeric"
                min={minLength}
                max={maxLength ?? undefined}
                step={1}
                required
                value={durationText}
                error={lengthError}
                hint={
                  duration === null
                    ? maxLength === null
                      ? `At least ${minLength} seconds.`
                      : `From ${minLength} to ${maxLength} seconds.`
                    : `= ${lengthReadout(duration)}.` +
                      (duration > 60
                        ? ' Videos over a minute are made in parts at the same time, then joined.'
                        : '')
                }
                onChange={(e) => {
                  setDurationText(e.target.value)
                  if (lengthError && parseLength(e.target.value, minLength, maxLength) !== null) {
                    setLengthError(undefined)
                  }
                }}
                onBlur={() => {
                  if (durationText.trim() && duration === null) setLengthError(lengthMessage)
                }}
              />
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
                {estimatedCredits === null
                  ? 'Generate YouTube video'
                  : `Generate YouTube video · ${estimatedCredits} credits`}
              </Button>
            </div>
          </form>
        </Card>
      )}

      <section className={styles.listSection} aria-labelledby="h-youtube-jobs">
        <h2 id="h-youtube-jobs" className={styles.sectionTitle}>
          Your YouTube videos
        </h2>

        {actionError && (
          <Banner tone="danger" title="Could not update video">
            {actionError}
          </Banner>
        )}

        {/* Two tabs: the videos, and the archived ones (owner, 2026-12-23; D-105). */}
        <Tabs
          label="Which videos"
          idPrefix="yt-list"
          items={[
            { id: 'current', label: 'Videos', count: current.length },
            { id: 'archived', label: 'Archived', count: archived.length },
          ]}
          value={listTab}
          onChange={(id) => setListTab(id === 'archived' ? 'archived' : 'current')}
        />

        <div role="tabpanel" id={`yt-list-panel-${listTab}`} aria-labelledby={`yt-list-tab-${listTab}`}>
          {listTab === 'current' ? (
            jobsQuery.isPending ? (
              <Skeleton height={120} />
            ) : current.length === 0 ? (
              <EmptyState title="No YouTube videos yet">
                Submit a topic above to queue your first OpenMontage YouTube render.
              </EmptyState>
            ) : (
              <div className={styles.jobs}>{current.map(renderJob)}</div>
            )
          ) : archivedQuery.isPending ? (
            <Skeleton height={120} />
          ) : archived.length === 0 ? (
            <EmptyState title="No archived videos">
              Videos you archive appear here. You can restore them at any time.
            </EmptyState>
          ) : (
            <div className={styles.jobs}>{archived.map(renderJob)}</div>
          )}
        </div>
      </section>
    </div>
  )
}
