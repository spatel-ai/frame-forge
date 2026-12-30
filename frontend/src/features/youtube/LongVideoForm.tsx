import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import {
  ApiError,
  createLongVideo,
  youtubeJobsKey,
  youtubeQueueStatsKey,
  type LongVideoConfig,
} from '../../api/client'
import { Banner } from '../../components/feedback'
import { Button, Select, TextArea, countChars } from '../../components/form'
import { errMsg } from '../../lib/util'
import { invalidateWallet, useWallet } from '../../lib/wallet'
import styles from './YouTubePage.module.css'

/** The script as the server keeps it: single spaces, no empty lines, line breaks kept. */
export function cleanScript(raw: string): string {
  return raw
    .split(/\r\n|\r|\n/)
    .map((line) => line.trim().replace(/\s+/g, ' '))
    .filter(Boolean)
    .join('\n')
}

/** The length the server charges for: the estimated speaking time in full half minutes. */
export function scriptSeconds(chars: number, charsPerSecond: number): number {
  return 30 * Math.max(1, Math.ceil(chars / charsPerSecond / 30))
}

function lengthLabel(seconds: number): string {
  const minutes = seconds / 60
  return `${Number.isInteger(minutes) ? minutes : minutes.toFixed(1)} min`
}

interface Props {
  limits: LongVideoConfig
  languages: string[]
  creditsPer30s: number
  makeKey: () => string
}

/** Create a long video from a finished script (D-111). */
export function LongVideoForm({ limits, languages, creditsPer30s, makeKey }: Props) {
  const queryClient = useQueryClient()
  const { data: wallet } = useWallet()
  const [script, setScript] = useState('')
  const [language, setLanguage] = useState('English')
  const [fieldError, setFieldError] = useState<string | undefined>()
  const [formError, setFormError] = useState<string | null>(null)
  // One key for one script: a double click or a retry after a lost answer never pays twice.
  const keyRef = useRef(makeKey())
  const sentRef = useRef(false)

  const cleaned = cleanScript(script)
  const chars = countChars(cleaned)
  const seconds = scriptSeconds(chars, limits.chars_per_second)
  const credits = (seconds / 30) * creditsPer30s
  const longEnough = chars >= limits.min_script_chars
  const notEnoughCredits = longEnough && !!wallet && wallet.available_credits < credits

  const create = useMutation({
    mutationFn: () => createLongVideo({ script: cleaned, language }, keyRef.current),
    onSettled: () => {
      sentRef.current = false
    },
    onSuccess: () => {
      keyRef.current = makeKey()
      setScript('')
      setFieldError(undefined)
      setFormError(null)
      void invalidateWallet(queryClient)
      void queryClient.invalidateQueries({ queryKey: youtubeJobsKey })
      void queryClient.invalidateQueries({ queryKey: youtubeQueueStatsKey })
    },
    onError: (err) => {
      const onScript = err instanceof ApiError ? err.fields.script : undefined
      setFieldError(onScript)
      setFormError(onScript ? null : errMsg(err))
    },
  })

  function change(value: string) {
    setScript(value)
    setFieldError(undefined)
    // Another script is another video.
    if (cleanScript(value) !== cleaned) keyRef.current = makeKey()
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (sentRef.current || create.isPending) return
    if (!longEnough || chars > limits.max_script_chars) {
      setFieldError(
        longEnough
          ? `Keep your script to ${limits.max_script_chars} characters or fewer.`
          : `Your script has ${chars} characters. A long video needs at least ${limits.min_script_chars}.`,
      )
      return
    }
    sentRef.current = true
    setFieldError(undefined)
    setFormError(null)
    create.mutate()
  }

  return (
    <form className={styles.form} onSubmit={submit} noValidate>
      <TextArea
        label="Script"
        hint={`Paste the finished script, ${limits.min_script_chars} to ${limits.max_script_chars} characters. It is spoken word for word. Start a new line where a new part of the story begins.`}
        rows={10}
        max={limits.max_script_chars}
        value={script}
        error={fieldError}
        onChange={(e) => change(e.target.value)}
      />
      <div className={styles.row}>
        <Select
          label="Language"
          value={language}
          onChange={(e) => {
            setLanguage(e.target.value)
            keyRef.current = makeKey()
          }}
        >
          {languages.map((lang) => (
            <option key={lang} value={lang}>
              {lang}
            </option>
          ))}
        </Select>
      </div>

      {formError && (
        <Banner tone="danger" title="Could not queue the long video">
          {formError}
        </Banner>
      )}
      {notEnoughCredits && (
        <Banner tone="warning" title="Not enough credits" action={<Link to="/wallet?buy=1">Buy credits</Link>}>
          This video needs {credits} credits. You have {wallet?.available_credits}.
        </Banner>
      )}

      <div className={styles.actions}>
        <Button
          type="submit"
          size="large"
          busy={create.isPending}
          busyLabel="Queueing video…"
          disabled={notEnoughCredits || chars === 0}
        >
          {longEnough
            ? `Generate long video · about ${lengthLabel(seconds)} · ${credits} credits`
            : 'Generate long video'}
        </Button>
      </div>
    </form>
  )
}
