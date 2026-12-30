import { useQuery } from '@tanstack/react-query'
import { useRef } from 'react'
import { Link, useParams } from 'react-router'
import {
  getYouTubeMakingOf,
  type YouTubeDrawing,
  type YouTubeMakingOf,
  type YouTubeMakingOfPart,
} from '../../api/client'
import { ErrorState, Pill, Skeleton, type Tone } from '../../components/feedback'
import { Button } from '../../components/form'
import { Card } from '../../components/layout'
import { errMsg } from '../../lib/util'
import { clock } from './clock'
import styles from './YouTubeMakingOfPage.module.css'

const STATE_LABEL: Record<YouTubeMakingOfPart['status'], string> = {
  waiting: 'Waiting',
  making: 'Being made',
  done: 'Done',
  stopped: 'Stopped',
}
const STATE_TONE: Record<YouTubeMakingOfPart['status'], Tone> = {
  waiting: 'neutral',
  making: 'info',
  done: 'success',
  stopped: 'warning',
}
const GROUPS: { id: YouTubeDrawing['group']; title: string }[] = [
  { id: 'world', title: 'World' },
  { id: 'characters', title: 'Characters and objects' },
  { id: 'vehicles', title: 'Vehicles' },
  { id: 'crowd', title: 'Crowd' },
]

function stillMaking(data: YouTubeMakingOf | undefined): boolean {
  return data?.status === 'queued' || data?.status === 'rendering'
}

/** How a long video was made (D-109): its parts, the joins and the drawings made once. */
export default function YouTubeMakingOfPage() {
  const { jobId = '' } = useParams()
  const query = useQuery({
    queryKey: ['youtube', 'making-of', jobId],
    queryFn: () => getYouTubeMakingOf(jobId),
    // The parts change while the video is made; a finished video does not.
    refetchInterval: (q) => (stillMaking(q.state.data) ? 10_000 : false),
  })
  const back = (
    <Link className={styles.back} to="/youtube">
      ← Back to videos
    </Link>
  )
  const data = query.data

  if (query.isPending) {
    return (
      <section className={styles.page} aria-busy="true">
        {back}
        <h1 className={styles.title}>Making of</h1>
        <Skeleton height={240} />
      </section>
    )
  }
  if (!data) {
    return (
      <section className={styles.page}>
        {back}
        <h1 className={styles.title}>Making of</h1>
        <ErrorState
          title="We could not load how this video was made"
          message={errMsg(query.error)}
          onRetry={() => void query.refetch()}
        />
      </section>
    )
  }

  return (
    <section className={styles.page} aria-labelledby="h-yt-making-of">
      {back}
      <div className={styles.head}>
        <h1 id="h-yt-making-of" className={styles.title}>
          Making of
        </h1>
        <p className={styles.prompt}>{data.prompt}</p>
      </div>

      {data.part_count == null ? (
        // Still waiting or being planned (D-109): no parts or drawings yet.
        <Card title="Planning the video" action={<Pill tone="info">{data.planning_step ?? 'Waiting to start'}</Pill>} padding="md">
          <p className={styles.hint}>
            The story is being written and the characters and places drawn. The drawings and the parts appear here as
            soon as planning is done; this page updates by itself.
          </p>
        </Card>
      ) : (
        <MadeInParts data={data} />
      )}
    </section>
  )
}

/** The finished or partly made video: player, parts, joins and drawings. */
function MadeInParts({ data }: { data: YouTubeMakingOf }) {
  const player = useRef<HTMLVideoElement>(null)
  const stopAt = useRef<number | null>(null)
  const playPart = (part: YouTubeMakingOfPart) => {
    const video = player.current
    if (!video || part.start_seconds == null || part.end_seconds == null) return
    stopAt.current = part.end_seconds
    video.currentTime = part.start_seconds
    void video.play()
  }
  const last = data.parts[data.parts.length - 1]
  const length = last?.end_seconds != null ? ` · ${clock(last.end_seconds)}` : ''
  const byIndex = new Map(data.parts.map((p) => [p.index, p]))

  return (
    <>
      {data.video_url ? (
        <video
          ref={player}
          className={styles.player}
          controls
          preload="metadata"
          src={data.video_url}
          aria-label="The finished video"
          onTimeUpdate={(e) => {
            if (stopAt.current != null && e.currentTarget.currentTime >= stopAt.current) {
              e.currentTarget.pause()
              stopAt.current = null
            }
          }}
        />
      ) : (
        <p className={styles.hint}>
          {stillMaking(data)
            ? 'The video is still being made. Each part shows its pictures when it is done, and this page updates by itself.'
            : 'This video is not available to play.'}
        </p>
      )}

      <h2 className={styles.section}>
        {data.part_count} parts{length}
      </h2>
      <ol className={styles.parts}>
        {data.parts.map((part) => {
          const next = byIndex.get(part.index + 1)
          const join = data.joins.find((j) => j.after_part === part.index)
          return (
            <li key={part.index} className={styles.partItem}>
              <Card
                title={`Part ${part.index}`}
                action={<Pill tone={STATE_TONE[part.status]}>{STATE_LABEL[part.status]}</Pill>}
                padding="md"
              >
                <div className={styles.partBody}>
                  {part.start_seconds != null && part.end_seconds != null && (
                    <p className={styles.meta}>
                      {clock(part.start_seconds)} – {clock(part.end_seconds)}
                    </p>
                  )}
                  {part.pictures ? (
                    <div className={styles.pictures}>
                      <img src={part.pictures.first} alt={`Part ${part.index}, start`} loading="lazy" />
                      <img src={part.pictures.middle} alt={`Part ${part.index}, middle`} loading="lazy" />
                      <img src={part.pictures.last} alt={`Part ${part.index}, end`} loading="lazy" />
                    </div>
                  ) : (
                    <p className={styles.hint}>Pictures appear when this part is done.</p>
                  )}
                  {part.narration && <p className={styles.words}>“{part.narration}”</p>}
                  {data.video_url && part.start_seconds != null && (
                    <Button variant="secondary" onClick={() => playPart(part)}>
                      Play this part
                    </Button>
                  )}
                </div>
              </Card>
              {next && (
                <div className={styles.join}>
                  <h3 className={styles.joinTitle}>
                    Join {part.index} → {next.index}
                  </h3>
                  {part.pictures && next.pictures && (
                    <div className={styles.joinPictures}>
                      <img src={part.pictures.last} alt={`End of part ${part.index}`} loading="lazy" />
                      <img src={next.pictures.first} alt={`Start of part ${next.index}`} loading="lazy" />
                    </div>
                  )}
                  {join?.moment && <p className={styles.words}>Planned meeting frame: {join.moment}</p>}
                </div>
              )}
            </li>
          )
        })}
      </ol>

      <h2 className={styles.section}>Drawings</h2>
      {data.drawings.length > 0 ? (
        <>
          <p className={styles.hint}>Drawn once and used in every part, so the whole video looks the same.</p>
          {GROUPS.map((group) => {
            const items = data.drawings.filter((d) => d.group === group.id)
            if (items.length === 0) return null
            return (
              <div key={group.id} className={styles.group}>
                <h3 className={styles.joinTitle}>{group.title}</h3>
                <ul className={group.id === 'world' ? styles.worlds : styles.drawings}>
                  {items.map((d) => (
                    <li key={d.id}>
                      <figure className={styles.figure}>
                        <img src={d.picture_url} alt={d.description} loading="lazy" />
                        <figcaption className={styles.caption}>{d.description}</figcaption>
                      </figure>
                    </li>
                  ))}
                </ul>
              </div>
            )
          })}
        </>
      ) : (
        <p className={styles.hint}>
          This video has no separate drawings to show; its parts above show how it looks.
        </p>
      )}
    </>
  )
}
