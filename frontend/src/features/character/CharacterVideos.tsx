import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  archiveYouTubeJob,
  cancelYouTubeJob,
  characterJobsKey,
  listCharacterJobs,
  youtubeJobsKey,
  type YouTubeJob,
} from '../../api/client'
import { Banner, EmptyState, Pill, Skeleton } from '../../components/feedback'
import { Button } from '../../components/form'
import { Card, ExpandableText } from '../../components/layout'
import { errMsg } from '../../lib/util'
import { invalidateWallet } from '../../lib/wallet'
import styles from './CharacterStudioPage.module.css'

type Status = YouTubeJob['status']

const STATUS: Record<Status, { label: string; tone: 'neutral' | 'info' | 'success' | 'danger' }> = {
  queued: { label: 'Queued', tone: 'neutral' },
  planning: { label: 'Planning scenes', tone: 'info' },
  assets_ready: { label: 'Preparing audio & visuals', tone: 'info' },
  rendering: { label: 'Rendering video', tone: 'info' },
  uploading: { label: 'Saving video', tone: 'info' },
  completed: { label: 'Ready', tone: 'success' },
  failed: { label: 'Failed', tone: 'danger' },
  cancelled: { label: 'Cancelled', tone: 'neutral' },
}
const FINISHED = new Set<Status>(['completed', 'failed', 'cancelled'])

/** The customer's Character Studio videos, with progress and the finished video. */
export function CharacterVideos() {
  const queryClient = useQueryClient()
  const [confirmId, setConfirmId] = useState<string | null>(null)
  const jobs = useQuery({
    queryKey: characterJobsKey,
    queryFn: listCharacterJobs,
    refetchInterval: (q) => (q.state.data?.items.some((j) => !FINISHED.has(j.status)) ? 3000 : false),
  })
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: 'cancel' | 'archive' }) =>
      action === 'cancel' ? cancelYouTubeJob(id) : archiveYouTubeJob(id),
    onSuccess: (_job, { action }) => {
      setConfirmId(null)
      if (action === 'cancel') void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
    },
  })

  function renderJob(job: YouTubeJob) {
    const status = STATUS[job.status]
    const pictures = job.character_references ?? []
    const boxed = pictures.filter((p) => !p.transparent)
    return (
      <li key={job.id}>
        <Card padding="md">
          <div className={styles.job}>
            <div className={styles.jobHead}>
              <div className={styles.jobMeta}>
                <ExpandableText as="h3" text={job.prompt} textClassName={styles.jobPrompt} />
                <p className={styles.muted}>
                  {job.target_duration_seconds}s · {job.credits_held} credits ·{' '}
                  {job.character_name ?? pictures.map((p) => p.label).join(', ')}
                </p>
              </div>
              <div className={styles.jobActions}>
                <Pill tone={status.tone}>
                  {status.label}
                  {job.status === 'queued' && job.queue_position ? ` (#${job.queue_position} in queue)` : ''}
                </Pill>
                {job.status === 'queued' && (
                  <Button
                    variant={confirmId === job.id ? 'danger' : 'quiet'}
                    disabled={act.isPending}
                    onClick={() =>
                      confirmId === job.id ? act.mutate({ id: job.id, action: 'cancel' }) : setConfirmId(job.id)
                    }
                  >
                    {confirmId === job.id ? 'Confirm cancel' : 'Cancel video'}
                  </Button>
                )}
                {FINISHED.has(job.status) && (
                  <Button
                    variant="quiet"
                    disabled={act.isPending}
                    onClick={() => act.mutate({ id: job.id, action: 'archive' })}
                  >
                    Archive
                  </Button>
                )}
              </div>
            </div>
            {!FINISHED.has(job.status) && job.progress_latest && (
              <p className={styles.muted} aria-live="polite">
                {job.progress_latest.text}
              </p>
            )}
            {boxed.length > 0 && (
              <p className={styles.muted}>
                These pictures have their own background, so a box shows around the character:{' '}
                {boxed.map((p) => p.label).join(', ')}.
              </p>
            )}
            {job.error && (
              <p className={styles.error} role="alert">
                {job.error}
              </p>
            )}
            {job.status === 'completed' && job.video_url && (
              <>
                <video className={styles.video} controls src={job.video_url} aria-label={`Character video: ${job.prompt}`} />
                <a className={styles.download} href={job.video_url} download={`character-${job.id}.mp4`}>
                  Download MP4
                </a>
              </>
            )}
          </div>
        </Card>
      </li>
    )
  }

  const items = jobs.data?.items ?? []
  return (
    <section className={styles.section} aria-labelledby="h-character-videos">
      <h2 id="h-character-videos" className={styles.sectionTitle}>
        Your character videos
      </h2>
      {act.isError && (
        <Banner tone="danger" title="Could not update video">
          {errMsg(act.error)}
        </Banner>
      )}
      {jobs.isPending ? (
        <Skeleton height={120} />
      ) : jobs.isError ? (
        <Banner tone="warning" title="Could not load your videos">
          Check your connection and refresh the page.
        </Banner>
      ) : items.length === 0 ? (
        <EmptyState title="No character videos yet">Add a character and a story above to make your first one.</EmptyState>
      ) : (
        <ul className={styles.jobs}>{items.map(renderJob)}</ul>
      )}
    </section>
  )
}
