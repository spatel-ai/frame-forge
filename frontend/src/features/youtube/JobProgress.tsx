import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { getYouTubeJob, type YouTubeJob } from '../../api/client'
import { Button } from '../../components/form'
import styles from './JobProgress.module.css'

const ACTIVE = new Set<YouTubeJob['status']>(['queued', 'planning', 'assets_ready', 'rendering', 'uploading'])

/** "12 min", "1 h 5 min" or "45 s" between two times. */
export function formatElapsed(fromIso: string, to: number): string {
  const seconds = Math.max(0, Math.round((to - Date.parse(fromIso)) / 1000))
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} min`
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

/** "+2:05" from the start of the work. */
function offset(fromIso: string, atIso: string): string {
  const seconds = Math.max(0, Math.round((Date.parse(atIso) - Date.parse(fromIso)) / 1000))
  const m = Math.floor(seconds / 60)
  return `+${m}:${String(seconds % 60).padStart(2, '0')}`
}

/** The worker's step messages for one video (D-101): the newest under the status, all on click. */
export function JobProgress({ job }: { job: YouTubeJob }) {
  const [open, setOpen] = useState(false)
  const active = ACTIVE.has(job.status)
  const detail = useQuery({
    queryKey: ['youtube', 'jobs', job.id, 'progress'],
    queryFn: () => getYouTubeJob(job.id),
    enabled: open,
    refetchInterval: open && active ? 3000 : false,
  })
  const latest = job.progress_latest
  const started = job.progress_started_at
  if (!latest || !started) return null
  const steps = detail.data?.progress ?? []
  const listId = `progress-${job.id}`

  return (
    <div className={styles.progress}>
      <div className={styles.line}>
        {active && (
          <p className={styles.latest}>
            <span className={styles.dot} aria-hidden="true" />
            <span aria-live="polite">{latest.text}</span> · {formatElapsed(started, Date.now())}
          </p>
        )}
        <Button
          variant="quiet"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? 'Hide details' : 'Details'}
        </Button>
      </div>
      {open && (
        <div id={listId} className={styles.panel}>
          {detail.isPending ? (
            <p className={styles.muted}>Loading the steps…</p>
          ) : detail.isError ? (
            <p className={styles.muted}>We could not load the steps. Try again in a moment.</p>
          ) : (
            <ol className={styles.steps}>
              {steps.map((step, i) => (
                <li key={`${step.at}-${i}`} className={styles.step}>
                  <span className={styles.time}>{offset(started, step.at)}</span>
                  <span>{step.text}</span>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </div>
  )
}
