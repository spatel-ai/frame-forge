import { useEffect, useMemo, useRef, useState } from 'react'
import { fetchSample } from '../../../api/client'
import { Banner } from '../../../components/feedback'
import { Button, Checkbox, SelectableCard, SelectableCardGroup } from '../../../components/form'
import { clock } from './clock'
import { MyVoicesPanel } from './MyVoicesPanel'
import { PresetCatalog, type CatalogStatus } from './PresetCatalog'
import { useSamplePlayer } from './useSamplePlayer'
import { recorderSupported, useRecorder } from './useRecorder'
import type { VoiceCatalogItem, VoiceChoice, VoiceGender, VoiceOptions } from './types'
import { normalizeVoiceCatalog } from './voiceCatalog'
import styles from './VoicePicker.module.css'

type Mode = 'default' | 'preset' | 'spoken' | 'mine'
/**
 * Choose the voice before it is made: the default, a ready-made voice (gender, then voice card with
 * metadata and sample playback), or, for the languages the server lists, the customer's own recording.
 * `onChange` gets the choice, or null while a preset or spoken choice is still incomplete.
 */
export function VoicePicker({
  options,
  language,
  script,
  onChange,
  error,
  catalogStatus = 'ready',
  onRetryCatalog,
}: {
  options: VoiceOptions
  language: string
  /** The script text, shown to read aloud. */
  script: string
  onChange: (choice: VoiceChoice | null) => void
  error?: string
  catalogStatus?: CatalogStatus
  onRetryCatalog?: () => void
}) {
  const { spoken, clone } = options
  const canClone = !!clone && clone.languages.includes(language)
  const [myVoiceId, setMyVoiceId] = useState<string | undefined>()
  const canSpeak = spoken.languages.includes(language)
  const supported = recorderSupported()
  const [chosen, setChosen] = useState<Mode>('default')
  const [gender, setGender] = useState<VoiceGender>('female')
  const [presetId, setPresetId] = useState('')
  const [consent, setConsent] = useState(false)
  const sample = useSamplePlayer()
  const rec = useRecorder({ maxSeconds: spoken.max_seconds })

  const mode: Mode =
    chosen === 'spoken' && !(canSpeak && supported) ? 'default' : chosen === 'mine' && !canClone ? 'default' : chosen
  const catalogVoices = useMemo(() => normalizeVoiceCatalog(options.presets, language), [options.presets, language])
  const languagePresets = useMemo(
    () => catalogVoices.filter((p) => p.languages.includes(language)),
    [catalogVoices, language],
  )
  const catalogAvailable = catalogStatus !== 'ready' || languagePresets.length > 0
  // Keep the chosen preset across gender and search filter changes; only clear if incompatible with language.
  const selectedPreset = languagePresets.find((p) => p.id === presetId) ?? null

  const scopeKey = `${mode}:${gender}:${language}`
  const [sampleTarget, setSampleTarget] = useState<{ id: string; scope: string } | null>(null)
  const activeSampleId = sampleTarget?.scope === scopeKey ? sampleTarget.id : null

  const choice: VoiceChoice | null =
    mode === 'preset'
      ? selectedPreset
        ? { kind: 'preset', presetId: selectedPreset.id }
        : null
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

  // A sample belongs to one voice, gender filter and language; stop it when scope changes.
  const stopSample = sample.stop
  useEffect(() => stopSample(), [scopeKey, stopSample])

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

  const handleGenderChange = (nextGender: VoiceGender) => {
    if (nextGender === gender) return
    setGender(nextGender)
    setSampleTarget(null)
    stopSample()
  }

  const handlePlaySample = (voice: VoiceCatalogItem) => {
    setSampleTarget({ id: voice.id, scope: scopeKey })
    void sample.play(() => fetchSample(voice.id, language, voice.sample_url))
  }

  const spokenReason = !canSpeak
    ? `Reading it yourself is not available in ${language}.`
    : !supported
      ? 'This browser cannot record audio.'
      : undefined

  return (
    <div className={styles.picker}>
      <SelectableCardGroup legend="Voice" hint="Who the voice should sound like." error={error}>
        <SelectableCard
          label="Default voice"
          description="A natural voice picked for your language."
          checked={mode === 'default'}
          onChange={() => setChosen('default')}
        />
        <SelectableCard
          label="Choose a ready-made voice"
          checked={mode === 'preset'}
          disabled={!catalogAvailable}
          description={catalogAvailable ? undefined : `No ready-made voices in ${language} yet.`}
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
          <PresetCatalog
            voices={catalogVoices}
            language={language}
            gender={gender}
            selectedId={selectedPreset?.id ?? ''}
            catalogStatus={catalogStatus}
            onRetryCatalog={onRetryCatalog}
            onGenderChange={handleGenderChange}
            onSelectVoice={setPresetId}
            activeSampleId={activeSampleId}
            sampleState={sample.state}
            onPlaySample={handlePlaySample}
            onPauseSample={sample.pause}
            onResumeSample={sample.resume}
            onReplaySample={sample.replay}
            onStopSample={stopSample}
          />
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
