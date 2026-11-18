import { useEffect, useMemo, useRef, useState } from 'react'
import { fetchSample } from '../../../api/client'
import { Banner } from '../../../components/feedback'
import { Button, Checkbox, Select, SelectableCard, SelectableCardGroup } from '../../../components/form'
import { clock } from './clock'
import { MyVoicesPanel } from './MyVoicesPanel'
import { useSamplePlayer } from './useSamplePlayer'
import { recorderSupported, useRecorder } from './useRecorder'
import type { VoiceChoice, VoiceOptions } from './types'
import styles from './VoicePicker.module.css'

type Mode = 'default' | 'preset' | 'spoken' | 'mine'
type Gender = 'female' | 'male'
/**
 * Choose the voice before it is made: the default, a ready-made voice (gender, then voice, with a sample to
 * play), or, for the languages the server lists, the customer's own recording. `onChange` gets the choice, or
 * null while a spoken choice still lacks its recording or its own-voice consent (the form must not submit).
 */
export function VoicePicker({
  options,
  language,
  script,
  onChange,
  error,
}: {
  options: VoiceOptions
  language: string
  /** The script text, shown to read aloud. */
  script: string
  onChange: (choice: VoiceChoice | null) => void
  error?: string
}) {
  const { spoken, clone } = options
  const canClone = !!clone && clone.languages.includes(language)
  const [myVoiceId, setMyVoiceId] = useState<string | undefined>()
  const canSpeak = spoken.languages.includes(language)
  const supported = recorderSupported()
  const [chosen, setChosen] = useState<Mode>('default')
  const [gender, setGender] = useState<Gender>('female')
  const [presetId, setPresetId] = useState('')
  const [consent, setConsent] = useState(false)
  const sample = useSamplePlayer()
  const rec = useRecorder({ maxSeconds: spoken.max_seconds })

  const mode: Mode =
    chosen === 'spoken' && !(canSpeak && supported) ? 'default' : chosen === 'mine' && !canClone ? 'default' : chosen
  const voices = useMemo(
    () => options.presets.filter((p) => p.gender === gender && p.languages.includes(language)),
    [options.presets, gender, language],
  )
  const hasAnyForLanguage = options.presets.some((p) => p.languages.includes(language))
  const preset = voices.find((p) => p.id === presetId) ?? voices[0]
  const sampleReady = !!preset && preset.sample_languages.includes(language)

  const choice: VoiceChoice | null =
    mode === 'preset' && preset
      ? { kind: 'preset', presetId: preset.id }
      : mode === 'mine'
        ? myVoiceId
          ? { kind: 'my_voice', myVoiceId }
          : null
        : mode === 'spoken'
        ? rec.blob && consent
          ? { kind: 'spoken', recording: rec.blob, consent: true, consentVersion: spoken.consent_version }
          : null
        : { kind: 'default' }

  // Tell the form only when the choice really changes.
  const key = choice ? `${choice.kind}:${'presetId' in choice ? choice.presetId : 'myVoiceId' in choice ? choice.myVoiceId : ''}:${'recording' in choice ? 'r' : ''}:${'consentVersion' in choice ? choice.consentVersion : ''}` : 'none'
  const blobKey = rec.blob
  const onChangeRef = useRef(onChange)
  useEffect(() => {
    onChangeRef.current = onChange
  })
  useEffect(() => {
    onChangeRef.current(choice)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, blobKey])

  // A sample belongs to one voice and language; stop it when either changes.
  const stopSample = sample.stop
  useEffect(() => stopSample(), [preset?.id, language, mode, stopSample])

  const resetRec = rec.reset
  useEffect(() => {
    if (mode !== 'spoken') {
      resetRec()
      setConsent(false)
    }
  }, [mode, resetRec])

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

  const spokenReason = !canSpeak
    ? `Reading it yourself is not available in ${language}.`
    : !supported
      ? 'This browser cannot record audio.'
      : undefined

  return (
    <div className={styles.picker}>
      <SelectableCardGroup legend="Voice" hint="Who the voice should sound like." error={error}>
        <SelectableCard label="Default voice" checked={mode === 'default'} onChange={() => setChosen('default')} />
        <SelectableCard
          label="Choose a ready-made voice"
          checked={mode === 'preset'}
          disabled={!hasAnyForLanguage}
          description={hasAnyForLanguage ? undefined : `No ready-made voices in ${language} yet.`}
          onChange={() => setChosen('preset')}
        />
        {clone && canClone && (
          <SelectableCard
            label="My voices"
            description="A copy of your own voice."
            checked={mode === 'mine'}
            onChange={() => setChosen('mine')}
          />
        )}
        {spoken.languages.length > 0 && (
          <SelectableCard
            label="Read it myself"
            checked={mode === 'spoken'}
            disabled={!!spokenReason}
            description={spokenReason}
            onChange={() => setChosen('spoken')}
          />
        )}
      </SelectableCardGroup>

      {mode === 'preset' && (
        <div className={styles.panel}>
          <div className={styles.row}>
            <Select label="Voice gender" value={gender} onChange={(e) => setGender(e.target.value as Gender)}>
              <option value="female">Female</option>
              <option value="male">Male</option>
            </Select>
            <Select label="Voice" value={preset?.id ?? ''} onChange={(e) => setPresetId(e.target.value)}>
              {voices.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </Select>
          </div>
          {voices.length === 0 && <p className={styles.note}>No {gender} voices in {language}. Try the other gender.</p>}
          {preset && (
            <div className={styles.play}>
              {sample.state === 'playing' ? (
                <Button variant="secondary" onClick={sample.stop} aria-label={`Stop the ${preset.name} sample`}>Stop</Button>
              ) : (
                <Button
                  variant="secondary"
                  disabled={!sampleReady}
                  busy={sample.state === 'loading'}
                  busyLabel="Loading sample…"
                  aria-label={`Play the ${preset.name} sample`}
                  onClick={() => void sample.play(() => fetchSample(preset.id, language))}
                >
                  Play sample
                </Button>
              )}
              {!sampleReady && <p className={styles.note}>No sample in {language} yet. You can still use the voice.</p>}
              {sample.state === 'missing' && (
                <p className={styles.note} role="alert">This sample is not ready yet. You can still use the voice.</p>
              )}
              {sample.state === 'error' && (
                <p className={styles.note} role="alert">We could not play the sample. Try again.</p>
              )}
            </div>
          )}
        </div>
      )}

      {mode === 'mine' && clone && (
        <div className={styles.panel}>
          <MyVoicesPanel clone={clone} language={language} selectedId={myVoiceId} onSelect={(id) => { setMyVoiceId(id || undefined); if (id) setChosen('mine') }} />
          {!choice && <p className={styles.note}>Choose one of your ready voices to continue.</p>}
        </div>
      )}

      {mode === 'spoken' && (
        <div className={styles.panel}>
          <p className={styles.note}>Read your script aloud in a quiet place. You can record up to {spoken.max_seconds} seconds.</p>
          {script.trim() && <p className={styles.script}>{script.trim()}</p>}
          {rec.state === 'error' && rec.error && (
            <Banner tone="warning" title="We could not record">{rec.error}</Banner>
          )}
          {(rec.state === 'idle' || rec.state === 'error') && (
            <Button variant="secondary" onClick={() => void rec.start()}>
              {rec.state === 'error' ? 'Try again' : 'Start recording'}
            </Button>
          )}
          {rec.state === 'requesting' && <p className={styles.note} role="status">Waiting for your microphone…</p>}
          {rec.state === 'recording' && (
            <div className={styles.play}>
              <p className={styles.timer} role="timer" aria-label="Recording time">
                {clock(rec.seconds)} / {clock(spoken.max_seconds)}
              </p>
              <Button variant="danger" onClick={rec.stop}>Stop recording</Button>
            </div>
          )}
          {rec.state === 'recorded' && (
            <div className={styles.play}>
              {playbackUrl && <audio className={styles.audio} controls src={playbackUrl} aria-label="Your recording" />}
              <Button variant="secondary" onClick={rec.reset}>Record again</Button>
            </div>
          )}
          <Checkbox
            label={spoken.consent_text}
            hint="Required. We keep a record of this agreement with your video."
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
          />
          {!choice && <p className={styles.note}>Record your voice and tick the box to continue.</p>}
        </div>
      )}
    </div>
  )
}
