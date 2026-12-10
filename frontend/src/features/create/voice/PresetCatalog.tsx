import { useEffect, useId, useRef, useState } from 'react'
import { EmptyState, ErrorState, Pill, Skeleton, SkeletonGroup } from '../../../components/feedback'
import { Button } from '../../../components/form'
import { CheckIcon, ChevronRightIcon } from '../../../components/icons'
import type { SampleState } from './useSamplePlayer'
import type { VoiceCatalogItem, VoiceGender } from './types'
import { hasVoiceSample } from './voiceCatalog'
import styles from './PresetCatalog.module.css'

export type CatalogStatus = 'ready' | 'loading' | 'error'

const GENDER_OPTIONS: { value: VoiceGender; label: string }[] = [
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
]

function matchesSearch(voice: VoiceCatalogItem, query: string): boolean {
  if (!query) return true
  if (voice.name.toLowerCase().includes(query)) return true
  if (voice.style?.toLowerCase().includes(query)) return true
  return voice.characteristics.some((trait) => trait.toLowerCase().includes(query))
}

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
  onPauseSample,
  onResumeSample,
  onReplaySample,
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
  onPauseSample: () => void
  onResumeSample: () => void
  onReplaySample: () => void
  onStopSample: () => void
}) {
  const [search, setSearch] = useState('')
  const [openForLanguage, setOpenForLanguage] = useState<string | null>(null)
  const [submenuGender, setSubmenuGender] = useState<VoiceGender | null>(null)
  const searchId = useId()
  const genderLabelId = useId()
  const genderValueId = useId()
  const genderMenuId = useId()
  const voiceSubmenuId = useId()
  const dropdownRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const genderOpen = openForLanguage === language

  const closeMenus = () => {
    setOpenForLanguage(null)
    setSubmenuGender(null)
    setSearch('')
  }

  useEffect(() => {
    if (!genderOpen) return
    const onPointerDown = (event: PointerEvent) => {
      if (!dropdownRef.current?.contains(event.target as Node)) {
        setOpenForLanguage(null)
        setSubmenuGender(null)
        setSearch('')
      }
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpenForLanguage(null)
        setSubmenuGender(null)
        setSearch('')
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('pointerdown', onPointerDown)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('pointerdown', onPointerDown)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [genderOpen])

  if (catalogStatus === 'loading') {
    return (
      <div className={styles.catalog}>
        <SkeletonGroup label="Loading ready-made voices">
          <Skeleton height={44} />
          <div className={styles.skeletonList}>
            <Skeleton height={52} />
            <Skeleton height={52} />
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
  const selectedVoice = selectedId ? (languageVoices.find((v) => v.id === selectedId) ?? null) : null
  const summaryStyle = selectedVoice ? (selectedVoice.characteristics[0] ?? selectedVoice.style ?? null) : null
  const activeSubmenuGender = genderOpen ? submenuGender : null
  const submenuGenderVoices = activeSubmenuGender
    ? languageVoices.filter((v) => v.gender === activeSubmenuGender)
    : []
  const query = search.trim().toLowerCase()
  const submenuMatches = query
    ? submenuGenderVoices.filter((v) => matchesSearch(v, query))
    : submenuGenderVoices
  const submenuLabel = activeSubmenuGender === 'female' ? 'Female voices' : 'Male voices'

  const triggerText = selectedVoice
    ? `${selectedVoice.name} · ${selectedVoice.gender === 'female' ? 'Female' : 'Male'}`
    : `Select voice (${languageVoices.length})`

  const handleToggleTrigger = () => {
    if (genderOpen) {
      closeMenus()
    } else {
      setOpenForLanguage(language)
      setSubmenuGender(null)
      setSearch('')
    }
  }

  const handleSelectGender = (nextGender: VoiceGender) => {
    onGenderChange(nextGender)
    setSubmenuGender(nextGender)
    setSearch('')
  }

  const handlePickVoice = (voiceId: string) => {
    onSelectVoice(voiceId)
    closeMenus()
  }

  const renderSampleFeedback = (voice: VoiceCatalogItem) => {
    const sampleReady = hasVoiceSample(voice, language)
    const isThisSample = activeSampleId === voice.id
    const isMissing = isThisSample && sampleState === 'missing'
    const isError = isThisSample && sampleState === 'error'
    if (sampleReady && !isMissing && !isError) return null
    return (
      <div className={styles.rowFeedback}>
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
    )
  }

  const renderSampleControls = (voice: VoiceCatalogItem) => {
    const sampleReady = hasVoiceSample(voice, language)
    const isThisSample = activeSampleId === voice.id
    const isPlaying = isThisSample && sampleState === 'playing'
    const isPaused = isThisSample && sampleState === 'paused'
    const isEnded = isThisSample && sampleState === 'ended'
    const isLoading = isThisSample && sampleState === 'loading'

    if (isPlaying) {
      return (
        <div className={styles.sampleControls}>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onPauseSample}
            aria-label={`Pause the ${voice.name} sample`}
          >
            Pause
          </Button>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onReplaySample}
            aria-label={`Replay the ${voice.name} sample`}
          >
            Replay
          </Button>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onStopSample}
            aria-label={`Stop the ${voice.name} sample`}
          >
            Stop
          </Button>
        </div>
      )
    }

    if (isPaused) {
      return (
        <div className={styles.sampleControls}>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onResumeSample}
            aria-label={`Resume the ${voice.name} sample`}
          >
            Resume
          </Button>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onReplaySample}
            aria-label={`Replay the ${voice.name} sample`}
          >
            Replay
          </Button>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onStopSample}
            aria-label={`Stop the ${voice.name} sample`}
          >
            Stop
          </Button>
        </div>
      )
    }

    if (isEnded) {
      return (
        <div className={styles.sampleControls}>
          <Button
            variant="secondary"
            className={styles.sampleButton}
            onClick={onReplaySample}
            aria-label={`Replay the ${voice.name} sample`}
          >
            Replay
          </Button>
        </div>
      )
    }

    return (
      <Button
        variant="secondary"
        className={styles.sampleButton}
        disabled={!sampleReady}
        busy={isLoading}
        busyLabel="Loading sample…"
        aria-label={`Play the ${voice.name} sample`}
        onClick={() => onPlaySample(voice)}
      >
        Play sample
      </Button>
    )
  }

  return (
    <div className={styles.catalog}>
      <div className={styles.controls}>
        <div className={styles.genderDropdown} ref={dropdownRef}>
          <span id={genderLabelId} className={styles.srOnly}>
            Voice gender
          </span>
          <button
            ref={triggerRef}
            type="button"
            className={styles.genderTrigger}
            aria-haspopup="listbox"
            aria-expanded={genderOpen}
            aria-controls={genderMenuId}
            aria-labelledby={`${genderLabelId} ${genderValueId}`}
            onClick={handleToggleTrigger}
          >
            <span id={genderValueId}>{triggerText}</span>
            <svg
              aria-hidden="true"
              className={styles.genderChevron}
              width={16}
              height={16}
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.8}
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M6 9l6 6 6-6" />
            </svg>
          </button>

          {genderOpen && (
            <div className={styles.genderPopover}>
              <div id={genderMenuId} role="listbox" aria-label="Voice gender" className={styles.genderMenu}>
                {GENDER_OPTIONS.map((opt) => {
                  const isOptionSelected = gender === opt.value
                  const isSubmenuOpen = activeSubmenuGender === opt.value
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      role="option"
                      aria-selected={isOptionSelected}
                      aria-haspopup="listbox"
                      aria-expanded={isSubmenuOpen}
                      aria-controls={isSubmenuOpen ? voiceSubmenuId : undefined}
                      className={isSubmenuOpen ? `${styles.genderOption} ${styles.genderOptionActive}` : styles.genderOption}
                      onClick={() => handleSelectGender(opt.value)}
                    >
                      <span className={styles.genderOptionLabel}>
                        <span>{opt.label}</span>
                        <span className={styles.genderCount}>({counts[opt.value]})</span>
                      </span>
                      <ChevronRightIcon size={16} className={styles.submenuChevron} />
                    </button>
                  )
                })}
              </div>

              {activeSubmenuGender && (
                <div
                  id={voiceSubmenuId}
                  role="region"
                  aria-label={submenuLabel}
                  className={styles.voiceSubmenu}
                >
                  {submenuGenderVoices.length > 0 && (
                    <div className={styles.submenuSearchBar}>
                      <div className={styles.searchWrap}>
                        <svg
                          aria-hidden="true"
                          className={styles.searchIcon}
                          width={16}
                          height={16}
                          viewBox="0 0 24 24"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth={1.8}
                          strokeLinecap="round"
                          strokeLinejoin="round"
                        >
                          <circle cx="11" cy="11" r="7" />
                          <path d="M20 20l-3.5-3.5" />
                        </svg>
                        <label htmlFor={searchId} className={styles.srOnly}>
                          Search voices
                        </label>
                        <input
                          id={searchId}
                          type="search"
                          className={styles.searchInput}
                          placeholder={`Search ${activeSubmenuGender} voices by name or style`}
                          value={search}
                          onChange={(e) => setSearch(e.target.value)}
                        />
                      </div>
                    </div>
                  )}

                  <div className={styles.submenuScroll}>
                    {submenuGenderVoices.length === 0 ? (
                      <div className={styles.submenuEmptyWrap}>
                        <EmptyState
                          title={`No ${activeSubmenuGender} voices in ${language}`}
                          action={
                            counts[activeSubmenuGender === 'female' ? 'male' : 'female'] > 0 ? (
                              <Button
                                variant="secondary"
                                onClick={() =>
                                  handleSelectGender(activeSubmenuGender === 'female' ? 'male' : 'female')
                                }
                              >
                                Show {activeSubmenuGender === 'female' ? 'male' : 'female'} voices
                              </Button>
                            ) : undefined
                          }
                        >
                          {counts[activeSubmenuGender === 'female' ? 'male' : 'female'] > 0
                            ? `Switch to ${activeSubmenuGender === 'female' ? 'male' : 'female'} voices to see what is available in ${language}.`
                            : `Try another language or choose a different voice option above.`}
                        </EmptyState>
                      </div>
                    ) : submenuMatches.length === 0 ? (
                      <div className={styles.submenuEmptyWrap}>
                        <EmptyState
                          title="No matching voices"
                          action={
                            <Button variant="secondary" onClick={() => setSearch('')}>
                              Clear search
                            </Button>
                          }
                        >
                          No {activeSubmenuGender} voices matched &ldquo;{search.trim()}&rdquo;. Try another voice name or style.
                        </EmptyState>
                      </div>
                    ) : (
                      <div className={styles.list} role="radiogroup" aria-label={submenuLabel}>
                        {submenuMatches.map((voice) => {
                          const isSelected = voice.id === selectedId
                          return (
                            <div
                              key={voice.id}
                              className={isSelected ? `${styles.row} ${styles.rowSelected}` : styles.row}
                            >
                              <label className={styles.rowSelect}>
                                <input
                                  type="radio"
                                  className={styles.radioInput}
                                  name="voice-preset-submenu"
                                  value={voice.id}
                                  checked={isSelected}
                                  onChange={() => handlePickVoice(voice.id)}
                                />
                                <span className={styles.radioIndicator} aria-hidden="true" />
                                <span className={styles.rowText}>
                                  <span className={styles.rowMain}>
                                    <span className={styles.name}>{voice.name}</span>
                                    {voice.characteristics.length > 0 && (
                                      <span
                                        className={styles.traits}
                                        role="list"
                                        aria-label={`${voice.name} characteristics`}
                                      >
                                        {voice.characteristics.map((trait) => (
                                          <span key={trait} role="listitem">
                                            <Pill tone="neutral">{trait}</Pill>
                                          </span>
                                        ))}
                                      </span>
                                    )}
                                  </span>
                                  {voice.description && (
                                    <span className={styles.description}>{voice.description}</span>
                                  )}
                                </span>
                                {isSelected && <span className={styles.selectedBadge}>Selected</span>}
                              </label>

                              <div className={styles.rowActions}>{renderSampleControls(voice)}</div>
                              {renderSampleFeedback(voice)}
                            </div>
                          )
                        })}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {selectedVoice && (
        <div className={styles.selectionSummary} role="status" aria-live="polite" data-testid="selected-voice-summary">
          <div className={styles.summaryMain}>
            <CheckIcon size={16} className={styles.summaryIcon} />
            <p className={styles.summaryText}>
              Selected voice: <strong className={styles.summaryName}>{selectedVoice.name}</strong>
              {summaryStyle && <span className={styles.summaryMeta}> · {summaryStyle}</span>}
              <span className={styles.summaryMeta}>
                {' '}
                · {selectedVoice.gender === 'female' ? 'Female' : 'Male'}
              </span>
            </p>
          </div>
          <div className={styles.summaryActions}>{renderSampleControls(selectedVoice)}</div>
          {renderSampleFeedback(selectedVoice)}
        </div>
      )}

      {!selectedId && <p className={styles.note}>Select a voice from the Female or Male menu above to continue.</p>}
    </div>
  )
}
