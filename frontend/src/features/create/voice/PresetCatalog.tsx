import { EmptyState, ErrorState, Pill, Skeleton, SkeletonGroup } from '../../../components/feedback'
import { Button } from '../../../components/form'
import type { SampleState } from './useSamplePlayer'
import type { VoiceCatalogItem, VoiceGender } from './types'
import { hasVoiceSample } from './voiceCatalog'
import styles from './PresetCatalog.module.css'

export type CatalogStatus = 'ready' | 'loading' | 'error'

const GENDER_OPTIONS: { value: VoiceGender; label: string }[] = [
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
]

export function PresetCatalog({
  voices,
  language,
  gender,
  selectedId,
  catalogStatus = 'ready',
  onRetryCatalog,
  onGenderChange,
  onSelectVoice,
  activeSampleId,
  sampleState,
  onPlaySample,
  onStopSample,
}: {
  voices: readonly VoiceCatalogItem[]
  language: string
  gender: VoiceGender
  selectedId: string
  catalogStatus?: CatalogStatus
  onRetryCatalog?: () => void
  onGenderChange: (gender: VoiceGender) => void
  onSelectVoice: (voiceId: string) => void
  activeSampleId: string | null
  sampleState: SampleState
  onPlaySample: (voice: VoiceCatalogItem) => void
  onStopSample: () => void
}) {
  if (catalogStatus === 'loading') {
    return (
      <div className={styles.catalog}>
        <SkeletonGroup label="Loading ready-made voices">
          <Skeleton height={44} />
          <div className={styles.skeletonList}>
            <Skeleton height={132} />
            <Skeleton height={132} />
          </div>
        </SkeletonGroup>
      </div>
    )
  }

  if (catalogStatus === 'error') {
    return (
      <div className={styles.catalog}>
        <ErrorState
          title="We could not load ready-made voices"
          message="Check your connection and try again, or pick another voice option above."
          onRetry={onRetryCatalog}
        />
      </div>
    )
  }

  const languageVoices = voices.filter((v) => v.languages.includes(language))
  if (languageVoices.length === 0) {
    return (
      <div className={styles.catalog}>
        <EmptyState title={`No ready-made voices in ${language} yet`}>
          Try another language, or choose Default voice or Read it myself above.
        </EmptyState>
      </div>
    )
  }

  const counts: Record<VoiceGender, number> = {
    female: languageVoices.filter((v) => v.gender === 'female').length,
    male: languageVoices.filter((v) => v.gender === 'male').length,
  }
  const filtered = languageVoices.filter((v) => v.gender === gender)
  const otherGender: VoiceGender = gender === 'female' ? 'male' : 'female'
  const otherLabel = otherGender === 'female' ? 'female' : 'male'

  return (
    <div className={styles.catalog}>
      <div className={styles.genderGroup} role="radiogroup" aria-label="Voice gender">
        {GENDER_OPTIONS.map((opt) => (
          <label key={opt.value} className={styles.genderOption}>
            <input
              type="radio"
              className={styles.radioInput}
              name="voice-gender"
              value={opt.value}
              checked={gender === opt.value}
              onChange={() => onGenderChange(opt.value)}
            />
            <span>{opt.label}</span>
            <span className={styles.genderCount} aria-hidden="true">
              ({counts[opt.value]})
            </span>
          </label>
        ))}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title={`No ${gender} voices in ${language}`}
          action={
            counts[otherGender] > 0 ? (
              <Button variant="secondary" onClick={() => onGenderChange(otherGender)}>
                Show {otherLabel} voices
              </Button>
            ) : undefined
          }
        >
          {counts[otherGender] > 0
            ? `Switch to ${otherLabel} voices to see what is available in ${language}.`
            : `Try another language or choose a different voice option above.`}
        </EmptyState>
      ) : (
        <>
          <div className={styles.grid} role="radiogroup" aria-label="Ready-made voices">
            {filtered.map((voice) => {
              const isSelected = voice.id === selectedId
              const sampleReady = hasVoiceSample(voice, language)
              const isThisSample = activeSampleId === voice.id
              const isPlaying = isThisSample && sampleState === 'playing'
              const isLoading = isThisSample && sampleState === 'loading'
              const isMissing = isThisSample && sampleState === 'missing'
              const isError = isThisSample && sampleState === 'error'

              return (
                <div
                  key={voice.id}
                  className={isSelected ? `${styles.card} ${styles.cardSelected}` : styles.card}
                >
                  <label className={styles.cardBody}>
                    <input
                      type="radio"
                      className={styles.radioInput}
                      name="voice-preset"
                      value={voice.id}
                      checked={isSelected}
                      onChange={() => onSelectVoice(voice.id)}
                    />
                    <span className={styles.cardHeader}>
                      <span className={styles.name}>{voice.name}</span>
                      {isSelected && <span className={styles.selectedBadge}>Selected</span>}
                    </span>
                    {voice.description && <p className={styles.description}>{voice.description}</p>}
                    {voice.characteristics.length > 0 && (
                      <ul className={styles.traits} aria-label={`${voice.name} characteristics`}>
                        {voice.characteristics.map((trait) => (
                          <li key={trait}>
                            <Pill tone="neutral">{trait}</Pill>
                          </li>
                        ))}
                      </ul>
                    )}
                  </label>

                  <div className={styles.cardActions}>
                    {isPlaying ? (
                      <Button
                        variant="secondary"
                        onClick={onStopSample}
                        aria-label={`Stop the ${voice.name} sample`}
                      >
                        Stop
                      </Button>
                    ) : (
                      <Button
                        variant="secondary"
                        disabled={!sampleReady}
                        busy={isLoading}
                        busyLabel="Loading sample…"
                        aria-label={`Play the ${voice.name} sample`}
                        onClick={() => onPlaySample(voice)}
                      >
                        Play sample
                      </Button>
                    )}
                    {!sampleReady && (
                      <p className={styles.note}>No sample in {language} yet. You can still use the voice.</p>
                    )}
                    {isMissing && (
                      <p className={styles.note} role="alert">
                        This sample is not ready yet. You can still use the voice.
                      </p>
                    )}
                    {isError && (
                      <p className={styles.note} role="alert">
                        We could not play the sample. Try again.
                      </p>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

          {!selectedId && <p className={styles.note}>Choose one of the voices above to continue.</p>}
        </>
      )}
    </div>
  )
}
