import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router'
import { getYouTubeJob, youtubeJobsKey, youtubeQueueStatsKey } from '../../api/client'
import { Banner, ErrorState, Skeleton } from '../../components/feedback'
import { errMsg } from '../../lib/util'
import { YouTubeEditPanel } from './YouTubeEditPanel'
import styles from './YouTubeEditPage.module.css'

/** Edit one finished YouTube video scene by scene, on its own page (D-106). */
export default function YouTubeEditPage() {
  const { jobId = '' } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const jobQuery = useQuery({
    queryKey: ['youtube', 'job', jobId],
    queryFn: () => getYouTubeJob(jobId),
  })
  const back = (
    <Link className={styles.back} to="/youtube">
      ← Back to videos
    </Link>
  )
  const job = jobQuery.data

  if (jobQuery.isPending) {
    return (
      <section className={styles.page} aria-busy="true">
        {back}
        <h1 className={styles.title}>Edit video</h1>
        <Skeleton height={240} />
      </section>
    )
  }
  if (!job) {
    return (
      <section className={styles.page}>
        {back}
        <h1 className={styles.title}>Edit video</h1>
        <ErrorState
          title="We could not load this video"
          message={errMsg(jobQuery.error)}
          onRetry={() => void jobQuery.refetch()}
        />
      </section>
    )
  }

  return (
    <section className={styles.page} aria-labelledby="h-yt-edit">
      {back}
      <div className={styles.head}>
        <h1 id="h-yt-edit" className={styles.title}>
          Edit video
        </h1>
        <p className={styles.prompt}>{job.prompt}</p>
      </div>

      {!job.editable || !job.video_url ? (
        <Banner tone="warning" title="This video can't be edited">
          Only finished videos from the last 15 days can be edited.
        </Banner>
      ) : (
        <>
          <video
            className={styles.player}
            controls
            preload="metadata"
            src={job.video_url}
            aria-label="The video you are editing"
          />
          <p className={styles.hint}>
            Press a scene’s picture to play just that scene, then change its words or say how its
            animation should change.
          </p>
          <YouTubeEditPanel
            job={job}
            onClose={() => navigate('/youtube')}
            onQueued={() => {
              void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
              void queryClient.invalidateQueries({ queryKey: youtubeQueueStatsKey })
              navigate('/youtube')
            }}
          />
        </>
      )}
    </section>
  )
}
