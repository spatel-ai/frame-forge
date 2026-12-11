import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

interface SpeechRecognitionAlternativeLike {
  transcript: string
}

interface SpeechRecognitionResultLike {
  isFinal: boolean
  0: SpeechRecognitionAlternativeLike
}

interface SpeechRecognitionEventLike {
  resultIndex: number
  results: ArrayLike<SpeechRecognitionResultLike>
}

interface SpeechRecognitionInstance {
  continuous: boolean
  interimResults: boolean
  lang: string
  onresult: ((event: SpeechRecognitionEventLike) => void) | null
  onerror: ((event: { error: string }) => void) | null
  onend: (() => void) | null
  start(): void
  stop(): void
  abort(): void
}

type SpeechRecognitionCtor = new () => SpeechRecognitionInstance

const SPEECH_LANG: Record<string, string> = {
  English: 'en-IN',
  Hindi: 'hi-IN',
  Punjabi: 'pa-IN',
}

const FATAL_SPEECH_ERRORS = new Set(['not-allowed', 'service-not-allowed', 'audio-capture'])
const RESTART_DELAY_MS = 150

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === 'undefined') return null
  const win = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor
    webkitSpeechRecognition?: SpeechRecognitionCtor
  }
  return win.SpeechRecognition ?? win.webkitSpeechRecognition ?? null
}

export function speechRecognitionSupported(): boolean {
  return getSpeechRecognitionCtor() !== null
}

export function normalizeWord(word: string): string {
  return word.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
}

/**
 * Advances `startCursor` strictly one normalized word at a time when spoken tokens
 * match the expected script token at the current position.
 * - Never skips expected words to force a later match.
 * - Ignores incorrect or unrelated words without advancing.
 * - Advances past punctuation-only script tokens automatically.
 */
export function advanceExactWords(
  normalizedTargets: string[],
  startCursor: number,
  transcript: string,
): number {
  let cursor = startCursor
  while (cursor < normalizedTargets.length && normalizedTargets[cursor] === '') {
    cursor += 1
  }
  const spoken = transcript.trim().split(/\s+/).map(normalizeWord).filter(Boolean)
  for (const token of spoken) {
    if (cursor >= normalizedTargets.length) break
    if (normalizedTargets[cursor] === token) {
      cursor += 1
      while (cursor < normalizedTargets.length && normalizedTargets[cursor] === '') {
        cursor += 1
      }
    }
  }
  return cursor
}

/**
 * Tracks real-time word-by-word progress via the browser's Web Speech API (`SpeechRecognition`).
 * - Never fakes progress with a timer.
 * - Only final recognition results (`isFinal: true`) permanently advance `confirmedCount`.
 * - Interim results (`isFinal: false`) only preview `matchedCount` and do not complete the script.
 * - Finalized result indices are tracked so duplicate `onresult` events are never double-processed.
 * - Automatically restarts a fresh recognition session after silence (`onend` / transient `onerror`)
 *   while recording remains active.
 */
export function useSpeechProgress({ script, language }: { script: string; language: string }) {
  const words = useMemo(() => script.trim().split(/\s+/).filter(Boolean), [script])
  const normalizedTargets = useMemo(() => words.map(normalizeWord), [words])
  const supported = speechRecognitionSupported()

  const [confirmedCount, setConfirmedCount] = useState(0)
  const [matchedCount, setMatchedCount] = useState(0)

  const confirmedRef = useRef(0)
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null)
  const activeRef = useRef(false)
  const restartTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const startSessionRef = useRef<() => void>(() => {})
  const processedFinalsRef = useRef<Set<number>>(new Set())

  const clearRestartTimer = useCallback(() => {
    if (restartTimerRef.current !== null) {
      clearTimeout(restartTimerRef.current)
      restartTimerRef.current = null
    }
  }, [])

  const detachCurrent = useCallback(() => {
    const rec = recognitionRef.current
    recognitionRef.current = null
    if (rec) {
      rec.onresult = null
      rec.onerror = null
      rec.onend = null
      try {
        rec.stop()
      } catch {
        /* already stopped */
      }
    }
  }, [])

  const stopGracefully = useCallback(() => {
    const rec = recognitionRef.current
    if (!rec) return
    rec.onerror = null
    // Keep rec.onresult attached until onend so rec.stop() flushes pending final words.
    rec.onend = () => {
      if (recognitionRef.current === rec) recognitionRef.current = null
      rec.onresult = null
      rec.onend = null
      setMatchedCount(confirmedRef.current)
    }
    try {
      rec.stop()
    } catch {
      if (recognitionRef.current === rec) recognitionRef.current = null
      rec.onresult = null
      rec.onend = null
    }
  }, [])

  const stop = useCallback(() => {
    activeRef.current = false
    clearRestartTimer()
    stopGracefully()
    // Drop unconfirmed interim highlights when recognition stops.
    setMatchedCount(confirmedRef.current)
  }, [clearRestartTimer, stopGracefully])

  const reset = useCallback(() => {
    activeRef.current = false
    clearRestartTimer()
    detachCurrent()
    confirmedRef.current = 0
    processedFinalsRef.current.clear()
    setConfirmedCount(0)
    setMatchedCount(0)
  }, [clearRestartTimer, detachCurrent])

  const startSession = useCallback(() => {
    const Ctor = getSpeechRecognitionCtor()
    if (!Ctor || !activeRef.current) return
    detachCurrent()
    processedFinalsRef.current.clear()

    const rec = new Ctor()
    rec.continuous = true
    rec.interimResults = true
    rec.lang = SPEECH_LANG[language] ?? 'en-IN'

    rec.onresult = (event) => {
      if (recognitionRef.current !== rec) return
      let interimTranscript = ''
      const startIndex = Math.max(0, event.resultIndex ?? 0)
      for (let i = startIndex; i < event.results.length; i++) {
        const res = event.results[i]
        if (!res) continue
        const text = res[0]?.transcript ?? ''
        if (res.isFinal) {
          if (processedFinalsRef.current.has(i)) continue
          processedFinalsRef.current.add(i)
          confirmedRef.current = advanceExactWords(
            normalizedTargets,
            confirmedRef.current,
            text,
          )
        } else {
          interimTranscript += ` ${text}`
        }
      }
      const nextConfirmed = confirmedRef.current
      const nextPreview = interimTranscript.trim()
        ? advanceExactWords(normalizedTargets, nextConfirmed, interimTranscript)
        : nextConfirmed
      setConfirmedCount(nextConfirmed)
      setMatchedCount(nextPreview)
    }

    rec.onerror = (event) => {
      if (FATAL_SPEECH_ERRORS.has(event.error)) {
        activeRef.current = false
        clearRestartTimer()
      }
      // Transient errors ("no-speech", "aborted", "network") keep activeRef=true so onend restarts.
    }

    rec.onend = () => {
      if (recognitionRef.current === rec) recognitionRef.current = null
      if (!activeRef.current) return
      clearRestartTimer()
      restartTimerRef.current = setTimeout(() => {
        restartTimerRef.current = null
        if (activeRef.current) startSessionRef.current()
      }, RESTART_DELAY_MS)
    }

    recognitionRef.current = rec
    try {
      rec.start()
    } catch {
      recognitionRef.current = null
      activeRef.current = false
    }
  }, [clearRestartTimer, detachCurrent, language, normalizedTargets])

  useEffect(() => {
    startSessionRef.current = startSession
  }, [startSession])

  const pause = useCallback(() => {
    activeRef.current = false
    clearRestartTimer()
    stopGracefully()
    // Drop unconfirmed interim highlights when paused, keeping confirmedCount intact.
    setMatchedCount(confirmedRef.current)
  }, [clearRestartTimer, stopGracefully])

  const resume = useCallback(() => {
    if (activeRef.current) return
    clearRestartTimer()
    activeRef.current = true
    startSession()
  }, [clearRestartTimer, startSession])

  const start = useCallback(() => {
    if (activeRef.current) return
    clearRestartTimer()
    confirmedRef.current = 0
    processedFinalsRef.current.clear()
    setConfirmedCount(0)
    setMatchedCount(0)
    activeRef.current = true
    startSession()
  }, [clearRestartTimer, startSession])

  useEffect(() => () => stop(), [stop])

  const isComplete = words.length > 0 && confirmedCount >= words.length

  return {
    supported,
    words,
    confirmedCount,
    matchedCount,
    totalWords: words.length,
    isComplete,
    start,
    pause,
    resume,
    stop,
    reset,
  }
}
