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

function isUnchanged(edits: SceneEdit[], sceneCount: number): boolean {
  return (
    edits.length === sceneCount &&
    edits.every((e, i) => e.source_index === i + 1 && e.narration === undefined && e.instruction === undefined)
  )
}

export function YouTubeEditPanel({ job, onClose, onQueued }: YouTubeEditPanelProps) {
  const scenesQuery = useQuery({
    queryKey: ['youtube', 'scenes', job.id],
    queryFn: () => getYouTubeScenes(job.id),
  })
  const [rows, setRows] = useState<Row[] | null>(null)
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
  const move = (from: number, to: number) => {
    const next = [...shown]
    const [row] = next.splice(from, 1)
    next.splice(to, 0, row)
    setRows(next)
  }

  const edits = editsFrom(shown, hasNarration)
  const sceneCount = scenesQuery.data?.scenes.length ?? 0
  const tooLong = shown.some(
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
  const canSave = edits.length > 0 && !isUnchanged(edits, sceneCount) && !tooLong && !tooMuchVoice

  const save = useMutation({
    mutationFn: () => editYouTubeJob(job.id, { scenes: edits }),
    onSuccess: (created) => onQueued(created),
  })

  const title = job.prompt.length > 60 ? `${job.prompt.slice(0, 60)}…` : job.prompt

  return (
    <section className={styles.panel} aria-labelledby={`yt-edit-${job.id}`}>
      <h4 id={`yt-edit-${job.id}`} className={styles.title}>
        Edit “{title}”
      </h4>

      {scenesQuery.isPending ? (
        <Skeleton height={120} />
      ) : scenesQuery.isError ? (
        <Banner tone="danger" title="Could not load the scenes">
          {errMsg(scenesQuery.error)}
        </Banner>
      ) : (
        <ol className={styles.scenes}>
          {shown.map((row, i) => {
            const n = row.scene.index
            return (
              <li key={n} className={row.removed ? `${styles.scene} ${styles.removed}` : styles.scene}>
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
                      label="Animation change (optional)"
                      aria-label={`Scene ${n} animation change`}
                      placeholder="For example: make the sun spin slowly"
                      value={row.instruction}
                      onChange={(e) => update(i, { instruction: e.target.value })}
                    />
                  </>
                )}
                <div className={styles.sceneActions}>
                  {!row.removed && (
                    <>
                      <Button
                        variant="quiet"
                        aria-label={`Move scene ${n} up`}
                        disabled={i === 0}
                        onClick={() => move(i, i - 1)}
                      >
                        Move up
                      </Button>
                      <Button
                        variant="quiet"
                        aria-label={`Move scene ${n} down`}
                        disabled={i === shown.length - 1}
                        onClick={() => move(i, i + 1)}
                      >
                        Move down
                      </Button>
                    </>
                  )}
                  <Button
                    variant="quiet"
                    aria-label={row.removed ? `Undo remove scene ${n}` : `Remove scene ${n}`}
                    onClick={() => update(i, { removed: !row.removed })}
                  >
                    {row.removed ? 'Undo remove' : 'Remove'}
                  </Button>
                </div>
              </li>
            )
          })}
        </ol>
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
    </section>
  )
}
