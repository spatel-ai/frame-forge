import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import {
  ApiError,
  createScript,
  generateScriptFromIdea,
  getScriptLanguages,
  scriptLanguagesKey,
  scriptsKey,
} from '../../api/client'
import type { GeneratedScriptResult, SavedScript } from '../../api/client'
import { Banner, Pill } from '../../components/feedback'
import { Button, Checkbox, Select, TextArea } from '../../components/form'
import { errMsg } from '../../lib/util'
import styles from './scripts.module.css'

const BEAT_LABELS: Record<string, string> = {
  hook: 'Hook',
  setup: 'Setup',
  turn: 'Turn',
  payoff: 'Payoff',
}

function spokenScriptText(result: GeneratedScriptResult): string {
  return result.plan.script_lines.map((line) => line.text.trim()).filter(Boolean).join(' ')
}

export function IdeaGeneratorPanel({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient()
  const [idea, setIdea] = useState('')
  const [language, setLanguage] = useState('English')
  const [useSonnetDraft, setUseSonnetDraft] = useState(false)
  const [fieldError, setFieldError] = useState<string | undefined>()
  const [formError, setFormError] = useState<string | null>(null)
  const [result, setResult] = useState<GeneratedScriptResult | null>(null)
  const [savedScript, setSavedScript] = useState<SavedScript | null>(null)

  const languagesQuery = useQuery({
    queryKey: scriptLanguagesKey,
    queryFn: getScriptLanguages,
  })

  const supportedLanguages = languagesQuery.data?.supported_languages ?? ['English']
  const allConfigured = languagesQuery.data?.all_configured_languages ?? supportedLanguages
  const gatedOut = allConfigured.filter((lang) => !supportedLanguages.includes(lang))
  const activeLanguage = supportedLanguages.includes(language)
    ? language
    : (supportedLanguages[0] ?? 'English')

  const generate = useMutation({
    mutationFn: () =>
      generateScriptFromIdea({
        idea: idea.trim(),
        language: activeLanguage,
        use_sonnet_draft: useSonnetDraft,
      }),
    onSuccess: (data) => {
      setFieldError(undefined)
      setFormError(null)
      setSavedScript(null)
      setResult(data)
    },
    onError: (err) => {
      if (err instanceof ApiError && err.fields.idea) {
        setFieldError(err.fields.idea)
        setFormError(null)
      } else {
        setFormError(errMsg(err))
      }
    },
  })

  const saveGenerated = useMutation({
    mutationFn: (generated: GeneratedScriptResult) =>
      createScript(generated.plan.language, spokenScriptText(generated)),
    onSuccess: (saved) => {
      setSavedScript(saved)
      setFormError(null)
      void queryClient.invalidateQueries({ queryKey: scriptsKey })
    },
    onError: (err) => {
      setFormError(errMsg(err))
    },
  })

  const handleSubmit = (event: React.FormEvent) => {
    event.preventDefault()
    const trimmed = idea.trim()
    if (trimmed.length < 3) {
      setFieldError('Enter at least 3 characters describing your idea.')
      return
    }
    setFieldError(undefined)
    setFormError(null)
    generate.mutate()
  }

  return (
    <section className={styles.ideaPanel} aria-label="Generate script from idea">
      <div className={styles.ideaHead}>
        <div>
          <h2 className={styles.ideaTitle}>Generate script and shot list from one idea</h2>
          <p className={styles.ideaSubtitle}>
            Produces a validated 10–20 s script (~2.5 words/s), character bible, 4 story beats, scene shot list, and publishing copy.
          </p>
        </div>
        <Button type="button" variant="quiet" onClick={onClose}>
          Close
        </Button>
      </div>

      <form className={styles.ideaForm} onSubmit={handleSubmit} noValidate>
        <TextArea
          label="What is your video idea?"
          hint="3 to 1000 characters."
          rows={3}
          max={1000}
          value={idea}
          error={fieldError}
          onChange={(e) => {
            setIdea(e.target.value)
            if (fieldError && e.target.value.trim().length >= 3) setFieldError(undefined)
          }}
        />

        <div className={styles.ideaRow}>
          <Select
            label="Script language"
            value={activeLanguage}
            hint={
              gatedOut.length > 0
                ? `${gatedOut.join(', ')} unlock after voice verification passes.`
                : 'All configured languages are voice-verified.'
            }
            onChange={(e) => setLanguage(e.target.value)}
          >
            {supportedLanguages.map((lang) => (
              <option key={lang} value={lang}>
                {lang}
              </option>
            ))}
          </Select>

          <Checkbox
            label="Draft with Sonnet before Opus final pass"
            hint="Optional two-stage generation to save tokens on final polish."
            checked={useSonnetDraft}
            onChange={(e) => setUseSonnetDraft(e.target.checked)}
          />
        </div>

        {formError && (
          <Banner tone="danger" title="Could not generate script">
            {formError}
          </Banner>
        )}

        <div className={styles.ideaActions}>
          <Button type="submit" busy={generate.isPending} busyLabel="Generating…">
            Generate script &amp; shot list
          </Button>
          {result && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setResult(null)
                setSavedScript(null)
                setFormError(null)
              }}
            >
              Clear output
            </Button>
          )}
        </div>
      </form>

      {result && (
        <div className={styles.planResult} aria-label="Generated script and shot list">
          <div className={styles.planMetrics}>
            <Pill>{result.plan.language}</Pill>
            <Pill>{result.plan.total_duration_seconds} s</Pill>
            <Pill>
              {result.word_count} words ({result.words_per_second} words/s)
            </Pill>
            <Pill>
              Tokens: {result.token_usage.input_tokens} in / {result.token_usage.output_tokens} out
            </Pill>
            <Pill>{result.model}</Pill>
          </div>

          <div className={styles.planSaveRow}>
            <Button
              type="button"
              variant="secondary"
              busy={saveGenerated.isPending}
              busyLabel="Saving…"
              onClick={() => saveGenerated.mutate(result)}
            >
              Save spoken script to My scripts
            </Button>
            {savedScript && (
              <Link className={styles.linkButton} to={`/create?script=${encodeURIComponent(savedScript.id)}`}>
                Use this script in Create
              </Link>
            )}
          </div>

          {savedScript && (
            <Banner tone="success" title="Saved to My scripts">
              Added to your script library and ready for Create.
            </Banner>
          )}

          <div className={styles.planGrid}>
            <div className={styles.planCard}>
              <h3 className={styles.cardHeading}>Character bible</h3>
              <dl className={styles.kvList}>
                <div>
                  <dt>Name</dt>
                  <dd>{result.plan.character_bible.name}</dd>
                </div>
                <div>
                  <dt>Personality</dt>
                  <dd>{result.plan.character_bible.personality}</dd>
                </div>
                <div>
                  <dt>Visual spec</dt>
                  <dd>{result.plan.character_bible.visual_spec}</dd>
                </div>
                <div>
                  <dt>Voice direction</dt>
                  <dd>{result.plan.character_bible.voice_direction}</dd>
                </div>
              </dl>
            </div>

            <div className={styles.planCard}>
              <h3 className={styles.cardHeading}>Publishing copy</h3>
              <dl className={styles.kvList}>
                <div>
                  <dt>Title</dt>
                  <dd>{result.plan.publishing_copy.title}</dd>
                </div>
                <div>
                  <dt>Cover text</dt>
                  <dd>{result.plan.publishing_copy.cover_text}</dd>
                </div>
                <div>
                  <dt>Description</dt>
                  <dd>{result.plan.publishing_copy.description}</dd>
                </div>
                <div>
                  <dt>Hashtags</dt>
                  <dd>{result.plan.publishing_copy.hashtags.join(' ')}</dd>
                </div>
              </dl>
            </div>
          </div>

          <div className={styles.planCard}>
            <h3 className={styles.cardHeading}>Four beats</h3>
            <ul className={styles.beatList}>
              {result.plan.beats.map((beat) => (
                <li key={beat.beat} className={styles.beatItem}>
                  <span className={styles.beatLabel}>
                    {BEAT_LABELS[beat.beat] ?? beat.beat} ({beat.start_seconds}–{beat.end_seconds} s)
                  </span>
                  <span>{beat.summary}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className={styles.planCard}>
            <h3 className={styles.cardHeading}>Spoken script lines</h3>
            <ol className={styles.lineList}>
              {result.plan.script_lines.map((line, index) => (
                <li key={`${line.beat}-${index}`} className={styles.lineItem}>
                  <span className={styles.lineSpeaker}>
                    {line.speaker} · {BEAT_LABELS[line.beat] ?? line.beat}:
                  </span>{' '}
                  <span>{line.text}</span>
                </li>
              ))}
            </ol>
          </div>

          <div className={styles.planCard}>
            <h3 className={styles.cardHeading}>Shot list</h3>
            <ul className={styles.shotList}>
              {result.plan.shot_list.map((shot) => (
                <li key={shot.scene_number} className={styles.shotItem}>
                  <div className={styles.shotTop}>
                    <strong>
                      Scene {shot.scene_number} · {BEAT_LABELS[shot.beat] ?? shot.beat} ({shot.duration_seconds} s)
                    </strong>
                    <span>
                      {shot.shot_size} · {shot.camera_move} · {shot.transition}
                    </span>
                  </div>
                  <p className={styles.shotLine}>
                    <strong>Dialogue:</strong> {shot.dialogue_line}
                  </p>
                  <p className={styles.shotMeta}>
                    <strong>On-screen text:</strong> {shot.on_screen_text || '—'} · <strong>SFX:</strong> {shot.sfx}
                  </p>
                  <p className={styles.shotSafe}>
                    <strong>Safe zone:</strong> {shot.caption_safe_zone}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </section>
  )
}
