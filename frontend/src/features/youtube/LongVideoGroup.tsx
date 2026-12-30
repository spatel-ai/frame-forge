import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  getLongVideo,
  longVideoKey,
  regenerateLongVideoSegment,
  youtubeJobsKey,
  type LongSegment,
  type LongVideoSummary,
  type YouTubeJob,
} from '../../api/client'
import { Banner, Pill } from '../../components/feedback'
import { Button } from '../../components/form'
import { errMsg } from '../../lib/util'
import styles from './LongVideoGroup.module.css'

type Tone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

const STAGES: Record<LongVideoSummary['stage'], { label: string; tone: Tone }> = {
  waiting: { label: 'Waiting', tone: 'neutral' },
  planning: { label: 'Planning the story', tone: 'info' },
  rendering: { label: 'Rendering segments', tone: 'info' },
  needs_attention: { label: 'A segment failed', tone: 'warning' },
  merging: { label: 'Joining the segments', tone: 'info' },
  completed: { label: 'Ready', tone: 'success' },
  failed: { label: 'Failed', tone: 'danger' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
}

const SEGMENT_STATES: Record<LongSegment['status'], { label: string; tone: Tone }> = {
  waiting: { label: 'Waiting', tone: 'neutral' },
  rendering: { label: 'Rendering', tone: 'info' },
  completed: { label: 'Completed', tone: 'success' },
  failed: { label: 'Failed', tone: 'danger' },
  cancelled: { label: 'Stopped', tone: 'neutral' },
}

export const longStage = (summary: LongVideoSummary) => STAGES[summary.stage]

const isFinal = (stage: LongVideoSummary['stage']) => ['completed', 'failed', 'cancelled'].includes(stage)

/** "1:05" */
function clock(seconds: number): string {
  const whole = Math.round(seconds)
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}

/** The inside of a long video's card (D-111): overall progress, and its segments on click. */
export function LongVideoGroup({ job, summary }: { job: YouTubeJob; summary: LongVideoSummary }) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const finished = isFinal(summary.stage)
  const detail = useQuery({
    queryKey: longVideoKey(job.id),
    queryFn: () => getLongVideo(job.id),
    enabled: open,
    // Its own answer decides when to stop: the list can hear of the end before the segments do.
    refetchInterval: (query) => {
      const stage = query.state.data?.job.long_video?.stage
      return stage && isFinal(stage) ? false : 3000
    },
  })
  const regenerate = useMutation({
    mutationFn: (index: number) => regenerateLongVideoSegment(job.id, index),
    onSuccess: (video) => {
      setError(null)
      queryClient.setQueryData(longVideoKey(job.id), video)
    },
    onError: (err) => {
      setError(errMsg(err))
      void queryClient.invalidateQueries({ queryKey: longVideoKey(job.id) })
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: youtubeJobsKey, exact: true }),
  })
  const { segments_total: total, segments_completed: done, segments_failed: failed } = summary
  const panelId = `segments-${job.id}`

  return (
    <div className={styles.group}>
      {!finished && (
        <div
          className={styles.track}
          role="progressbar"
          aria-label="Long video progress"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={summary.progress_percent}
          aria-valuetext={`${summary.progress_percent}%, ${STAGES[summary.stage].label}`}
        >
          <div className={styles.fill} style={{ width: `${summary.progress_percent}%` }} />
        </div>
      )}
      <div className={styles.line}>
        <p className={styles.count}>
          {total === 0
            ? 'The story is split into segments first.'
            : `${done} of ${total} segments completed${failed ? `, ${failed} failed` : ''}`}
          {!finished && ` · ${summary.progress_percent}%`}
        </p>
        {total > 0 && (
          <Button variant="quiet" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((v) => !v)}>
            {open ? 'Hide segments' : 'Show segments'}
          </Button>
        )}
      </div>
      {summary.stage === 'needs_attention' && (
        <Banner tone="warning" title={failed === 1 ? 'One segment failed' : `${failed} segments failed`}>
          Regenerate it for free; the finished segments are kept. You can also cancel the video to get
          your credits back.
        </Banner>
      )}
      {error && (
        <Banner tone="danger" title="Could not regenerate the segment">
          {error}
        </Banner>
      )}
      {open && (
        <div id={panelId}>
          {detail.isPending ? (
            <p className={styles.count}>Loading the segments…</p>
          ) : detail.isError ? (
            <p className={styles.count}>We could not load the segments. Try again in a moment.</p>
          ) : (
            <ol className={styles.segments}>
              {detail.data.segments.map((segment) => {
                const state = SEGMENT_STATES[segment.status]
                const busy = regenerate.isPending && regenerate.variables === segment.index
                return (
                  <li key={segment.index} className={styles.segment}>
                    <div className={styles.about}>
                      <p className={styles.name}>
                        {segment.index}. {segment.title}
                      </p>
                      <p className={styles.count}>
                        {clock(segment.start_seconds)} to{' '}
                        {clock(segment.start_seconds + segment.duration_seconds)}
                        {segment.attempts > 1 && ` · try ${segment.attempts}`}
                      </p>
                      {segment.error && <p className={styles.error}>{segment.error}</p>}
                    </div>
                    <Pill tone={state.tone}>{state.label}</Pill>
                    {segment.can_regenerate && (
                      <Button
                        variant="secondary"
                        aria-label={`Regenerate segment ${segment.index}`}
                        busy={busy}
                        busyLabel="Queueing…"
                        disabled={regenerate.isPending && !busy}
                        onClick={() => regenerate.mutate(segment.index)}
                      >
                        Regenerate
                      </Button>
                    )}
                  </li>
                )
              })}
            </ol>
          )}
        </div>
      )}
    </div>
  )
}
