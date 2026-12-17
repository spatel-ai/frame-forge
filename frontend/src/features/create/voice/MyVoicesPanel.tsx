import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError, deleteMyVoice, fetchMyVoicePreview, myVoicesKey, type MyVoice } from '../../../api/client'
import { Banner, Dialog, DialogActions, EmptyState, Pill, Skeleton } from '../../../components/feedback'
import { Button, Select } from '../../../components/form'
import { CloneVoiceDialog } from './CloneVoiceDialog'
import { STATUS_LABEL, isReady, useMyVoices } from './myVoices'
import type { CloneOptions } from './types'
import { useSamplePlayer } from './useSamplePlayer'
import styles from './MyVoicesPanel.module.css'

const TONE = { ready: 'success', cloning: 'info', failed: 'danger', needs_review: 'warning' } as const

/**
 * The "My voices" choice (T-593): pick a ready voice and play its preview, make a new copy, and manage the
 * saved ones. Only voices with status `ready` can be chosen. The cap and the price come from the server.
 */
export function MyVoicesPanel({
  clone,
  language,
  selectedId,
  onSelect,
}: {
  clone: CloneOptions
  language: string
  selectedId: string | undefined
  onSelect: (id: string) => void
}) {
  const queryClient = useQueryClient()
  const { data, isPending, isError, refetch } = useMyVoices(true)
  const player = useSamplePlayer()
  const [recording, setRecording] = useState(false)
  const [confirming, setConfirming] = useState<MyVoice | null>(null)
  const [playingId, setPlayingId] = useState<string | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)

  const del = useMutation({
    mutationFn: (id: string) => deleteMyVoice(id),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: myVoicesKey }),
    onSuccess: (_data, deletedId) => {
      if (playingId === deletedId) {
        player.stop()
        setPlayingId(null)
      }
      setConfirming(null)
      setDeleteError(null)
    },
    onError: (err) => {
      if (err instanceof ApiError && err.code === 'voice_not_found') {
        setConfirming(null) // already gone; the refreshed list shows it
        return
      }
      setDeleteError(err instanceof Error ? err.message : 'We could not delete the voice. Try again.')
    },
  })

  // Tell the picker which voice is really chosen (the first ready one until the customer picks), or none.
  const readyNow = data?.voices.filter((v) => isReady(v) && v.languages.includes(language)) ?? []
  const effectiveId = (readyNow.find((v) => v.id === selectedId) ?? readyNow[0])?.id ?? ''
  useEffect(() => {
    if (data && effectiveId !== (selectedId ?? '')) onSelect(effectiveId)
  }, [data, effectiveId, selectedId, onSelect])

  if (isPending) return <Skeleton height={48} />
  if (isError || !data) {
    return (
      <Banner tone="warning" title="We could not load your voices" action={<Button variant="secondary" onClick={() => void refetch()}>Try again</Button>}>
        Check your connection and try again.
      </Banner>
    )
  }

  const ready = readyNow
  const chosen = ready.find((v) => v.id === effectiveId)
  const atCap = data.used >= data.max_voices
  const capReason = `You have ${data.used} voices, the most an account can keep. Delete one to add another.`

  const stopPreview = () => {
    player.stop()
    setPlayingId(null)
  }
  const preview = (v: MyVoice) => {
    if (playingId === v.id && player.state === 'playing') return stopPreview()
    setPlayingId(v.id)
    void player.play(() => fetchMyVoicePreview(v.id))
  }
  const playButton = (v: MyVoice) => {
    const mine = playingId === v.id
    return mine && player.state === 'playing' ? (
      <Button variant="secondary" onClick={stopPreview} aria-label={`Stop the ${v.name} preview`}>Stop</Button>
    ) : (
      <Button
        variant="secondary"
        busy={mine && player.state === 'loading'}
        busyLabel="Loading…"
        aria-label={`Play the ${v.name} preview`}
        onClick={() => preview(v)}
      >
        Play preview
      </Button>
    )
  }
  const previewMessage = (v: MyVoice) =>
    playingId === v.id && (player.state === 'missing' || player.state === 'error') ? (
      <p className={styles.note} role="alert">We could not play the preview. Try again.</p>
    ) : null

  const recordButton = (
    <Button
      variant="secondary"
      disabled={atCap}
      onClick={() => {
        if (player.state === 'playing' || player.state === 'loading') stopPreview()
        setRecording(true)
      }}
    >
      Record a new voice
    </Button>
  )

  return (
    <div className={styles.panel}>
      {ready.length === 0 ? (
        <EmptyState
          headingLevel={4}
          title="Make a copy of your voice"
          action={recordButton}
        >
          Read a short paragraph aloud for at least {clone.min_seconds} seconds. It costs {clone.price_credits} credits once per voice.
        </EmptyState>
      ) : (
        <>
          <div className={styles.row}>
            <Select label="My voice" value={chosen?.id ?? ''} onChange={(e) => onSelect(e.target.value)}>
              {ready.map((v) => (
                <option key={v.id} value={v.id}>{v.name}</option>
              ))}
            </Select>
          </div>
          {chosen && (
            <div className={styles.play}>
              {playButton(chosen)}
              {previewMessage(chosen)}
            </div>
          )}
          {recordButton}
        </>
      )}
      {atCap && <p className={styles.note}>{capReason}</p>}

      {data.voices.length > 0 && (
        <section aria-labelledby="h-my-voices-list">
          <h4 id="h-my-voices-list" className={styles.heading}>Your saved voices ({data.used} of {data.max_voices})</h4>
          <ul className={styles.list}>
            {data.voices.map((v) => (
              <li key={v.id} className={styles.item}>
                <div className={styles.itemHead}>
                  <p className={styles.name}>{v.name}</p>
                  <Pill tone={TONE[v.status]} icon>{STATUS_LABEL[v.status]}</Pill>
                </div>
                {v.status === 'failed' && v.failure_reason && <p className={styles.note}>{v.failure_reason}</p>}
                {v.status === 'needs_review' && (
                  <p className={styles.note}>
                    {v.failure_reason ?? 'We are checking this voice. Staff will review it. See your wallet for any credits returned.'}
                  </p>
                )}
                <div className={styles.actions}>
                  {isReady(v) && playButton(v)}
                  <Button variant="quiet" aria-label={`Delete ${v.name}`} onClick={() => { setDeleteError(null); setConfirming(v) }}>Delete</Button>
                </div>
                {previewMessage(v)}
              </li>
            ))}
          </ul>
        </section>
      )}

      <CloneVoiceDialog
        open={recording}
        onClose={() => setRecording(false)}
        clone={clone}
        language={language}
        onReady={onSelect}
      />

      {createPortal(
      <Dialog
        open={!!confirming}
        onClose={() => {
          if (!del.isPending) {
            setConfirming(null)
            setDeleteError(null)
          }
        }}
        title="Delete this voice?"
      >
        <div className={styles.panel}>
          <p>Deleting removes your copy here. Our voice provider may keep its copy (it cannot be deleted there).</p>
          <p className={styles.note}>Videos already made keep their sound.</p>
          {deleteError && <Banner tone="danger" title="We could not delete the voice">{deleteError}</Banner>}
          <DialogActions>
            <Button variant="danger" busy={del.isPending} busyLabel="Deleting…" onClick={() => confirming && del.mutate(confirming.id)}>
              Delete voice
            </Button>
            <Button variant="quiet" disabled={del.isPending} onClick={() => { setConfirming(null); setDeleteError(null) }}>Keep voice</Button>
          </DialogActions>
        </div>
      </Dialog>,
      document.body,
      )}
    </div>
  )
}
