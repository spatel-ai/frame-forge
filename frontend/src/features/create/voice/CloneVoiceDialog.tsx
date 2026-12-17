import { useEffect, useRef, useState, type FormEvent } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ApiError,
  NetworkError,
  createMyVoice,
  getMyVoice,
  meKey,
  myVoiceKey,
  myVoicesKey,
  type MyVoice,
  type MyVoices,
} from '../../../api/client'
import { Banner, Dialog, DialogActions } from '../../../components/feedback'
import { AudioPlayer, Button, Checkbox, TextField } from '../../../components/form'
import { invalidateWallet, useWallet } from '../../../lib/wallet'
import { formatCredits } from '../credits'
import { NotEnoughCredits } from '../NotEnoughCredits'
import { clock } from './clock'
import type { CloneOptions } from './types'
import { useRecorder } from './useRecorder'
import { useSpeechProgress } from './useSpeechProgress'
import styles from './CloneVoiceDialog.module.css'

const NAME_MAX = 40
const UNCONFIRMED = 'We could not confirm whether your voice copy started. Check your voices below before trying again.'
const POLL_MS = 2000

type Errors = { name?: string; sample?: string; consent?: string }
type Failure = { title: string; message: string; credits?: boolean }

/**
 * Make a copy of the customer's own voice (T-593): name, read the paragraph aloud, consent, then the server
 * clones it for the price it states. After the 202 the dialog polls the voice every 2 s and shows the outcome.
 * The price and the balance are shown as the server returned them; nothing is calculated here.
 */
export function CloneVoiceDialog({
  open,
  onClose,
  clone,
  language,
  onReady,
}: {
  open: boolean
  onClose: () => void
  clone: CloneOptions
  language: string
  /** The new voice is ready: the picker selects it. */
  onReady: (voiceId: string) => void
}) {
  // In the page body, not inside JobForm's <form>: a form in a form is invalid HTML and the dialog's submit then
  // reloaded the page instead of reaching onSubmit.
  return createPortal(
    <Dialog open={open} onClose={onClose} title="Make a copy of your voice">
      {open && <CloneForm clone={clone} language={language} onReady={onReady} onClose={onClose} />}
    </Dialog>,
    document.body,
  )
}

function CloneForm({
  clone,
  language,
  onReady,
  onClose,
}: {
  clone: CloneOptions
  language: string
  onReady: (voiceId: string) => void
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const { data: wallet } = useWallet()
  const rec = useRecorder({ maxSeconds: clone.max_seconds })
  const text = clone.sample_texts[language] ?? Object.values(clone.sample_texts)[0] ?? ''
  const speech = useSpeechProgress({ script: text, language })
  const [name, setName] = useState('')
  const [consent, setConsent] = useState(false)
  const [submitted, setSubmitted] = useState(false)
  const [serverErrors, setServerErrors] = useState<Errors>({})
  const [failure, setFailure] = useState<Failure | null>(null)
  const [started, setStarted] = useState<MyVoice | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const sent = useRef(false)
  const idempotencyKeyRef = useRef<string>(crypto.randomUUID())
  const nameRef = useRef<HTMLInputElement>(null)
  const consentRef = useRef<HTMLInputElement>(null)

  const [playbackUrl, setPlaybackUrl] = useState<string | null>(null)
  useEffect(() => {
    if (!rec.blob) return
    const u = URL.createObjectURL(rec.blob)
    setPlaybackUrl(u)
    return () => {
      URL.revokeObjectURL(u)
      setPlaybackUrl(null)
    }
  }, [rec.blob])

  const { pause: pauseSpeech, resume: resumeSpeech, stop: stopSpeech } = speech
  const speechSyncedStateRef = useRef(rec.state)
  useEffect(() => {
    if (speechSyncedStateRef.current === rec.state) return
    speechSyncedStateRef.current = rec.state
    if (rec.state === 'recording') {
      resumeSpeech()
    } else if (rec.state === 'paused') {
      pauseSpeech()
    } else if (rec.state !== 'requesting') {
      stopSpeech()
    }
  }, [rec.state, pauseSpeech, resumeSpeech, stopSpeech])

  const startRecording = async () => {
    await rec.start()
  }

  const pauseRecording = () => {
    speechSyncedStateRef.current = 'paused'
    pauseSpeech()
    rec.pause()
  }

  const resumeRecording = () => {
    rec.resume()
  }

  const stopRecording = () => {
    speechSyncedStateRef.current = 'recorded'
    stopSpeech()
    rec.stop()
  }

  const resetRecording = () => {
    speech.reset()
    rec.reset()
  }

  const tooShort = rec.state === 'recorded' && rec.seconds < clone.min_seconds
  const tooShortMessage = `That recording is under ${clone.min_seconds} seconds. Record again and read the whole paragraph.`
  const incompleteScript =
    rec.state === 'recorded' && speech.supported && !speech.isComplete
  const incompleteMessage = `Read the complete script aloud before submitting (${speech.matchedCount} of ${speech.totalWords} words spoken).`
  const price = formatCredits(clone.price_credits)

  const validate = (): Errors => {
    const next: Errors = {}
    const trimmed = name.trim()
    if (trimmed.length < 1 || trimmed.length > NAME_MAX) next.name = `Give the voice a name of 1 to ${NAME_MAX} characters.`
    if (!rec.blob) next.sample = 'Record your voice reading the paragraph.'
    else if (tooShort) next.sample = tooShortMessage
    else if (incompleteScript) next.sample = incompleteMessage
    if (!consent) next.consent = 'Tick the box to confirm this is your own voice.'
    return next
  }

  const create = useMutation({
    mutationFn: (blob: Blob) =>
      createMyVoice(name.trim(), blob, clone.consent_version, idempotencyKeyRef.current),
    onSettled: () => {
      sent.current = false
      setSubmitting(false)
      void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: myVoicesKey })
    },
    onSuccess: (voice) => {
      setStarted(voice)
      void queryClient.invalidateQueries({ queryKey: myVoicesKey })
    },
    onError: (err) => {
      if (err instanceof NetworkError) return setFailure({ title: 'We could not reach Frameforge', message: UNCONFIRMED })
      if (!(err instanceof ApiError))
        return setFailure({ title: 'Something went wrong', message: UNCONFIRMED })
      if (err.status === 401) {
        return setFailure({ title: 'Session expired', message: err.message })
      }
      if (err.status === 402) return setFailure({ title: 'Not enough credits', message: err.message, credits: true })
      if (err.status === 409) {
        void queryClient.invalidateQueries({ queryKey: myVoicesKey })
        return setFailure({ title: 'Could not start your voice copy', message: err.message })
      }
      if (err.code === 'recording_unavailable') {
        return setFailure({
          title: 'Audio processing is unavailable on the server',
          message: err.message,
        })
      }
      if (err.code === 'email_not_verified') {
        void queryClient.invalidateQueries({ queryKey: meKey })
        return setFailure({ title: 'Confirm your email first', message: err.message })
      }
      if (err.code === 'voice_limit_reached') {
        void queryClient.invalidateQueries({ queryKey: myVoicesKey })
        return setFailure({ title: 'You have the most voices an account can keep', message: err.message })
      }
      if (err.code === 'voice_consent_outdated') {
        void queryClient.refetchQueries({ queryKey: ['config'] })
        setConsent(false)
        return setFailure({ title: 'The wording has changed', message: err.message })
      }
      if (err.code === 'voice_consent_required') {
        setServerErrors({ consent: err.fields.consent ?? err.message })
        return consentRef.current?.focus()
      }
      if (err.fields.name || err.fields.sample) {
        setServerErrors({ name: err.fields.name, sample: err.fields.sample })
        if (err.fields.name) nameRef.current?.focus()
        return
      }
      if (err.code === 'sample_too_short' || err.code === 'sample_too_long' || err.code.startsWith('recording_')) {
        return setServerErrors({ sample: err.message })
      }
      // A 4xx the server refused before charging says so; anything else (5xx, unknown) may have charged.
      if (err.status >= 400 && err.status < 500)
        return setFailure({ title: 'We could not start your voice copy', message: `${err.message} Nothing was charged.` })
      setFailure({ title: 'We could not start your voice copy', message: UNCONFIRMED })
    },
  })

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    // React bubbles a submit through the component tree, even across a portal: keep it from the job form.
    event.stopPropagation()
    if (sent.current || submitting || create.isPending) return
    setSubmitted(true)
    const next = validate()
    if (next.name) return nameRef.current?.focus()
    if (next.sample) return
    if (next.consent) return consentRef.current?.focus()
    if (!rec.blob) return
    sent.current = true
    setSubmitting(true)
    setFailure(null)
    setServerErrors({})
    create.mutate(rec.blob)
  }

  const live: Errors = submitted ? { ...serverErrors, ...validate() } : {}
  // A server message about a field stays until the customer changes that field's input.
  const messages: Errors = submitted ? { ...serverErrors, ...live } : {}

  if (started) {
    return (
      <Progress
        initial={started}
        onReady={onReady}
        onClose={onClose}
        onRetry={() => {
          idempotencyKeyRef.current = crypto.randomUUID()
          setStarted(null)
          resetRecording()
        }}
      />
    )
  }

  return (
    <form className={styles.form} onSubmit={onSubmit} noValidate>
      <p className={styles.note}>Only record your own voice. Someone else's voice cannot be copied here.</p>
      <TextField
        ref={nameRef}
        label="Name this voice"
        hint={`1 to ${NAME_MAX} characters.`}
        value={name}
        maxLength={NAME_MAX}
        error={messages.name}
        onChange={(e) => setName(e.target.value)}
        autoComplete="off"
      />

      <section className={styles.section} aria-labelledby="h-clone-read">
        <h3 id="h-clone-read" className={styles.heading}>Read the text below for at least {clone.min_seconds} seconds</h3>
        <p className={styles.script} aria-label="Recording script">
          {speech.supported && speech.words.length > 0
            ? speech.words.map((word, index) => {
                const stateClass = speech.spokenWordIndices.has(index)
                  ? styles.wordSpoken
                  : index === speech.nextWordIndex && rec.state === 'recording'
                    ? styles.wordCurrent
                    : ''
                return (
                  <span key={`${index}-${word}`}>
                    <span
                      className={stateClass ? `${styles.word} ${stateClass}` : styles.word}
                      data-word={word}
                    >
                      {word}
                    </span>
                    {index < speech.words.length - 1 ? ' ' : ''}
                  </span>
                )
              })
            : text}
        </p>
        {speech.supported ? (
          <p className={styles.note} role="status">
            {speech.isComplete
              ? 'All script words spoken.'
              : `Spoken: ${speech.matchedCount} of ${speech.totalWords} words`}
          </p>
        ) : (
          <p className={styles.note}>
            Live word highlighting is unavailable in this browser. Read the entire script aloud before stopping.
          </p>
        )}
        {rec.state === 'error' && rec.error && <Banner tone="warning" title="We could not record">{rec.error}</Banner>}
        {(rec.state === 'idle' || rec.state === 'error') && (
          <Button variant="secondary" onClick={() => void startRecording()}>
            {rec.state === 'error' ? 'Try again' : 'Start recording'}
          </Button>
        )}
        {rec.state === 'requesting' && <p className={styles.note} role="status">Waiting for your microphone…</p>}
        {rec.state === 'recording' && (
          <div className={styles.stack}>
            <p className={styles.timer} role="timer" aria-label="Recording time">
              {clock(rec.seconds)} / {clock(clone.max_seconds)}
            </p>
            <div className={styles.buttonRow}>
              <Button variant="secondary" onClick={pauseRecording}>Pause recording</Button>
              <Button variant="danger" onClick={stopRecording}>Stop recording</Button>
            </div>
            {rec.error && <p className={styles.error} role="alert">{rec.error}</p>}
          </div>
        )}
        {rec.state === 'paused' && (
          <div className={styles.stack}>
            <p className={styles.timer} role="timer" aria-label="Recording time">
              {clock(rec.seconds)} / {clock(clone.max_seconds)} (Paused)
            </p>
            <p className={styles.note}>Recording paused. Resume to continue speaking or stop to finish.</p>
            <div className={styles.buttonRow}>
              <Button variant="secondary" onClick={resumeRecording}>Resume recording</Button>
              <Button variant="danger" onClick={stopRecording}>Stop recording</Button>
              <Button variant="quiet" onClick={resetRecording}>Discard &amp; start over</Button>
            </div>
            {rec.error && <p className={styles.error} role="alert">{rec.error}</p>}
          </div>
        )}
        {rec.state === 'recorded' && (
          <div className={styles.stack}>
            <p className={styles.note}>Your recording, {rec.seconds} seconds.</p>
            {playbackUrl && (
              <AudioPlayer
                src={playbackUrl}
                label="Your recording"
                fallbackDuration={rec.seconds}
              />
            )}
            <Button variant="secondary" onClick={resetRecording}>Record again</Button>
          </div>
        )}
        {tooShort && <p className={styles.error} role="alert">{tooShortMessage}</p>}
        {incompleteScript && !tooShort && (
          <p className={styles.error} role="alert">{incompleteMessage}</p>
        )}
        {messages.sample && !tooShort && !incompleteScript && (
          <p className={styles.error} role="alert">{messages.sample}</p>
        )}
      </section>

      <Checkbox
        ref={consentRef}
        label={clone.consent_text}
        hint="Required. We keep a record of this agreement with your voice."
        checked={consent}
        error={messages.consent}
        onChange={(e) => setConsent(e.target.checked)}
      />

      <p className={styles.price}>Making a copy of your voice costs {price} credits.</p>
      {wallet && <p className={styles.note}>Your balance: {formatCredits(wallet.available_credits)} credits.</p>}

      {failure &&
        (failure.credits ? (
          <NotEnoughCredits>{failure.message}</NotEnoughCredits>
        ) : (
          <Banner tone="danger" title={failure.title}>{failure.message}</Banner>
        ))}

      <DialogActions>
        <Button
          type="submit"
          disabled={submitting || create.isPending}
          busy={submitting || create.isPending}
          busyLabel="Creating voice…"
        >
          {`Make this voice for ${price} credits`}
        </Button>
        <Button variant="quiet" onClick={onClose}>Cancel</Button>
      </DialogActions>
    </form>
  )
}

function Progress({
  initial,
  onReady,
  onClose,
  onRetry,
}: {
  initial: MyVoice
  onReady: (voiceId: string) => void
  onClose: () => void
  onRetry: () => void
}) {
  const queryClient = useQueryClient()
  const { data, error } = useQuery({
    queryKey: myVoiceKey(initial.id),
    queryFn: () => getMyVoice(initial.id),
    placeholderData: initial,
    retry: false,
    refetchInterval: (q) => (q.state.status === 'error' || (q.state.data && q.state.data.status !== 'cloning') ? false : POLL_MS),
  })
  const voice = data ?? initial
  const done = useRef(false)
  useEffect(() => {
    if (voice.status === 'cloning' || done.current) return
    done.current = true
    // Keep the cached voice list aligned synchronously before onReady selects this voice,
    // so MyVoicesPanel does not revert selection to an older voice while listMyVoices refetches.
    queryClient.setQueryData<MyVoices>(myVoicesKey, (prev) => {
      if (!prev) return prev
      const exists = prev.voices.some((v) => v.id === voice.id)
      const voices = exists
        ? prev.voices.map((v) => (v.id === voice.id ? voice : v))
        : [voice, ...prev.voices]
      const used = voices.filter((v) => v.status !== 'failed').length
      return { ...prev, voices, used }
    })
    void invalidateWallet(queryClient)
    void queryClient.invalidateQueries({ queryKey: myVoicesKey })
    if (voice.status === 'ready') onReady(voice.id)
  }, [voice, queryClient, onReady])

  const gone = error instanceof ApiError && error.status === 404
  return (
    <div className={styles.form}>
      {gone && (
        <Banner tone="warning" title="This voice is no longer available">
          This voice is no longer available.
        </Banner>
      )}
      {!gone && voice.status === 'cloning' && (
        <>
          <p className={styles.heading} role="status">Making "{voice.name}"</p>
          <p className={styles.note}>This can take a minute. You can leave this page.</p>
        </>
      )}
      {!gone && voice.status === 'ready' && (
        <Banner tone="success" title="Your voice is ready">
          "{voice.name}" is now chosen for your video.
        </Banner>
      )}
      {!gone && voice.status === 'failed' && (
        <Banner tone="danger" title="We could not copy your voice">
          {voice.failure_reason ?? 'The copy did not finish.'}
          {voice.failure_reason ? '' : ' See your wallet for any credits returned.'}
        </Banner>
      )}
      {!gone && voice.status === 'needs_review' && (
        <Banner tone="info" title="We are checking this voice">
          {voice.failure_reason ?? 'Staff will review it. You do not need to do anything. See your wallet for any credits returned.'}
        </Banner>
      )}
      <DialogActions>
        {voice.status === 'failed' && <Button onClick={onRetry}>Record again</Button>}
        <Button variant={voice.status === 'failed' ? 'quiet' : 'primary'} onClick={onClose}>
          {voice.status === 'cloning' ? 'Close' : 'Done'}
        </Button>
      </DialogActions>
    </div>
  )
}
