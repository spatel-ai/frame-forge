import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  editYouTubeJob,
  getYouTubeScenes,
  type SceneEdit,
  type YouTubeJob,
  type YouTubeScene,
} from '../../api/client'
import { Banner, Skeleton } from '../../components/feedback'
import { Button, TextArea, TextField } from '../../components/form'
import { errMsg } from '../../lib/util'
import styles from './YouTubeEditPanel.module.css'

interface Row {
  scene: YouTubeScene
  narration: string
  instruction: string
  removed: boolean
}

export interface YouTubeEditPanelProps {
  job: YouTubeJob
  onClose: () => void
  onQueued: (job: YouTubeJob) => void
}

const NARRATION_MAX = 1000
const INSTRUCTION_MAX = 500
/** One change for the whole video (backend EditYouTubeJobIn.video_instruction, D-106). */
const VIDEO_INSTRUCTION_MAX = 500
/** The voice speaks at most this many characters in all (backend VOICE_MAX_CHARS, D-106). */
const VOICE_MAX = 800

function clock(seconds: number): string {
  const whole = Math.round(seconds)
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`
}

const squash = (text: string) => text.trim().replace(/\s+/g, ' ')

/** What the customer changed, as the server takes it: the kept scenes in their new order, each
 * with only the values that changed (D-106). */
function editsFrom(rows: Row[], hasNarration: boolean): SceneEdit[] {
  return rows
    .filter((row) => !row.removed)
    .map((row) => {
      const edit: SceneEdit = { source_index: row.scene.index }
      const words = squash(row.narration)
      if (hasNarration && words !== squash(row.scene.narration)) edit.narration = words
      const instruction = squash(row.instruction)
      if (instruction) edit.instruction = instruction
      return edit
    })
}

function isUnchanged(edits: SceneEdit[], sceneCount: number, videoInstruction: string): boolean {
  return (
    !videoInstruction &&
    edits.length === sceneCount &&
    edits.every((e) => e.narration === undefined && e.instruction === undefined)
  )
}

/** One scene played in its card: from its start to its end, then back to the picture. Only this
 * part of the video is fetched (the server answers byte ranges). */
function ScenePlayer({ src, scene, onDone }: { src: string; scene: YouTubeScene; onDone: () => void }) {
  return (
    <video
      className={styles.picture}
      src={`${src}#t=${scene.start_seconds},${scene.end_seconds}`}
      aria-label={`Scene ${scene.index} playing`}
      controls
      playsInline
      preload="auto"
      onLoadedMetadata={(e) => {
        const video = e.currentTarget
        if (video.currentTime < scene.start_seconds || video.currentTime >= scene.end_seconds) {
          video.currentTime = scene.start_seconds
        }
        void video.play()?.catch(() => {})
      }}
      onTimeUpdate={(e) => {
        if (e.currentTarget.currentTime >= scene.end_seconds) {
          e.currentTarget.pause()
          onDone()
        }
      }}
      onEnded={onDone}
    />
  )
}

export function YouTubeEditPanel({ job, onClose, onQueued }: YouTubeEditPanelProps) {
  const scenesQuery = useQuery({
    queryKey: ['youtube', 'scenes', job.id],
    queryFn: () => getYouTubeScenes(job.id),
  })
  const [rows, setRows] = useState<Row[] | null>(null)
  const [wholeVideo, setWholeVideo] = useState('')
  // The one scene playing in its own card (its picture turns into a player); null: none.
  const [playing, setPlaying] = useState<number | null>(null)
  // Scenes whose picture could not load show a plain "No preview" box instead.
  const [noPicture, setNoPicture] = useState<ReadonlySet<number>>(new Set())
  const hasNarration = scenesQuery.data?.has_narration ?? false
  const shown: Row[] =
    rows ??
    (scenesQuery.data?.scenes ?? []).map((scene) => ({
      scene,
      narration: scene.narration,
      instruction: '',
      removed: false,
    }))

  const update = (at: number, change: Partial<Row>) =>
    setRows(shown.map((row, i) => (i === at ? { ...row, ...change } : row)))

  const edits = editsFrom(shown, hasNarration)
  const sceneCount = scenesQuery.data?.scenes.length ?? 0
  const videoInstruction = squash(wholeVideo)
  const tooLong =
    videoInstruction.length > VIDEO_INSTRUCTION_MAX ||
    shown.some(
      (row) => squash(row.narration).length > NARRATION_MAX || squash(row.instruction).length > INSTRUCTION_MAX,
    )
  const spokenLength = hasNarration
    ? shown
        .filter((row) => !row.removed)
        .map((row) => squash(row.narration))
        .filter(Boolean)
        .join(' ').length
    : 0
  const tooMuchVoice = spokenLength > VOICE_MAX
  const canSave =
    edits.length > 0 && !isUnchanged(edits, sceneCount, videoInstruction) && !tooLong && !tooMuchVoice

  const save = useMutation({
    mutationFn: () =>
      editYouTubeJob(job.id, {
        scenes: edits,
        ...(videoInstruction ? { video_instruction: videoInstruction } : {}),
      }),
    onSuccess: (created) => onQueued(created),
  })

  return (
    <div className={styles.panel}>

      {scenesQuery.isPending ? (
        <Skeleton height={120} />
      ) : scenesQuery.isError ? (
        <Banner tone="danger" title="Could not load the scenes">
          {errMsg(scenesQuery.error)}
        </Banner>
      ) : (
        <>
        <TextArea
          label="Change for the whole video (optional)"
          hint="For example: make Bolt red instead of silver, or use warmer colours everywhere. This remakes every scene, so it takes about as long as a new video. The voice itself can’t be changed."
          rows={2}
          max={VIDEO_INSTRUCTION_MAX}
          value={wholeVideo}
          onChange={(e) => setWholeVideo(e.target.value)}
        />
        <ol className={styles.scenes}>
          {shown.map((row, i) => {
            const n = row.scene.index
            return (
              <li key={n} className={row.removed ? `${styles.scene} ${styles.removed}` : styles.scene}>
                <div className={styles.visual}>
                  {playing === n && job.video_url ? (
                    <ScenePlayer
                      key={n}
                      src={job.video_url}
                      scene={row.scene}
                      onDone={() => setPlaying((cur) => (cur === n ? null : cur))}
                    />
                  ) : (
                    <button
                      type="button"
                      className={styles.cover}
                      aria-label={`Play scene ${n}`}
                      disabled={!job.video_url}
                      onClick={() => setPlaying(n)}
                    >
                      {noPicture.has(n) ? (
                        <span className={styles.picture} role="img" aria-label={`Scene ${n}: no preview`}>
                          <span className={styles.noPicture}>No preview</span>
                        </span>
                      ) : (
                        <img
                          className={styles.picture}
                          src={row.scene.picture_url}
                          alt={`Scene ${n}: ${row.scene.description}`}
                          loading="lazy"
                          width={480}
                          height={270}
                          onError={() => setNoPicture((cur) => new Set(cur).add(n))}
                        />
                      )}
                      <span className={styles.playBadge} aria-hidden="true">
                        ▶
                      </span>
                    </button>
                  )}
                </div>
                <div className={styles.body}>
                <div className={styles.sceneHead}>
                  <span className={styles.sceneNumber}>Scene {n}</span>
                  <span className={styles.sceneTime}>
                    {clock(row.scene.start_seconds)}–{clock(row.scene.end_seconds)}
                  </span>
                </div>
                <p className={styles.description}>{row.scene.description}</p>
                {!row.removed && (
                  <>
                    {hasNarration && (
                      <TextArea
                        label="Narration"
                        aria-label={`Scene ${n} narration`}
                        rows={2}
                        max={NARRATION_MAX}
                        value={row.narration}
                        onChange={(e) => update(i, { narration: e.target.value })}
                      />
                    )}
                    <TextField
                      label="Animation or camera change (optional)"
                      aria-label={`Scene ${n} animation or camera change`}
                      placeholder="For example: make the robot wave before it bakes"
                      value={row.instruction}
                      onChange={(e) => update(i, { instruction: e.target.value })}
                    />
                  </>
                )}
                {row.removed && (
                  <p className={styles.removedNote}>Check that the next scene’s words still make sense.</p>
                )}
                <div className={styles.sceneActions}>
                  <Button
                    variant="quiet"
                    aria-label={row.removed ? `Undo remove scene ${n}` : `Remove scene ${n}`}
                    onClick={() => update(i, { removed: !row.removed })}
                  >
                    {row.removed ? 'Undo remove' : 'Remove'}
                  </Button>
                </div>
                </div>
              </li>
            )
          })}
        </ol>
        </>
      )}

      {save.isError && (
        <Banner tone="danger" title="Could not make the edit">
          {errMsg(save.error)}
        </Banner>
      )}

      {tooMuchVoice && (
        <p className={styles.limit} role="alert">
          The narration is too long for the voice: at most {VOICE_MAX} characters in all. Shorten some scenes’ words.
        </p>
      )}

      <div className={styles.footer}>
        <p className={styles.note}>Free · the original video stays</p>
        <div className={styles.footerActions}>
          <Button
            disabled={!canSave}
            busy={save.isPending}
            busyLabel="Sending…"
            onClick={() => save.mutate()}
          >
            Save and make the edited video
          </Button>
          <Button variant="quiet" disabled={save.isPending} onClick={onClose}>
            Cancel
          </Button>
        </div>
      </div>
    </div>
  )
}
