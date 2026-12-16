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
const SMALL_SKIP_WINDOW = 4
const MAX_PHRASE_LOOKAHEAD = 20

export interface AdvanceLiveOptions {
  /** Holds matched indices > contiguous cursor until earlier unresolved words are matched. */
  pendingMatches?: Set<number>
  /** Tracks the forward scan position when buffering pending matches. */
  scanCursorRef?: { current: number }
  /** When true (interim previews), require 2 consecutive matching words before buffering ahead. */
  requirePhraseToSkip?: boolean
}

function releaseContiguous(
  normalizedTargets: string[],
  cursor: number,
  matchedIndices: Set<number>,
  pendingMatches: Set<number>,
): number {
  let next = cursor
  while (next < normalizedTargets.length) {
    if (normalizedTargets[next] === '') {
      next += 1
      continue
    }
    if (pendingMatches.has(next)) {
      pendingMatches.delete(next)
      matchedIndices.add(next)
      next += 1
      continue
    }
    break
  }
  return next
}

/**
 * Advances `startCursor` strictly in original script order through `normalizedTargets`.
 * - Only highlights contiguous words starting from `startCursor` (stored in `matchedIndices`).
 * - If a later word is recognized while an earlier word at `cursor` is still unresolved, the later
 *   match is buffered in `pendingMatches` (within `SMALL_SKIP_WINDOW` = 4 words for single words, or
 *   `MAX_PHRASE_LOOKAHEAD` = 20 words for 2+ consecutive words) and NOT highlighted yet.
 * - Once the earlier unresolved word is recognized, it highlights first and immediately releases
 *   subsequent pending matches in strict script order.
 */
export function advanceLiveWords(
  normalizedTargets: string[],
  startCursor: number,
  transcript: string,
  matchedIndices: Set<number>,
  options?: AdvanceLiveOptions,
): number {
  const pendingMatches = options?.pendingMatches ?? new Set<number>()
  let cursor = releaseContiguous(normalizedTargets, startCursor, matchedIndices, pendingMatches)
  let scanCursor = Math.max(cursor, options?.scanCursorRef?.current ?? cursor)
  const requirePhraseToSkip = options?.requirePhraseToSkip ?? false

  const spoken = transcript.trim().split(/\s+/).map(normalizeWord).filter(Boolean)
  for (let i = 0; i < spoken.length; i += 1) {
    if (cursor >= normalizedTargets.length) break
    const token = spoken[i]
    const nextToken = spoken[i + 1]

    // Fast path: matches the next unresolved word in strict script order.
    if (!matchedIndices.has(cursor) && normalizedTargets[cursor] === token) {
      matchedIndices.add(cursor)
      pendingMatches.delete(cursor)
      cursor = releaseContiguous(normalizedTargets, cursor + 1, matchedIndices, pendingMatches)
      if (scanCursor < cursor) scanCursor = cursor
      continue
    }
    if (
      !matchedIndices.has(cursor) &&
      nextToken &&
      `${token}${nextToken}` === normalizedTargets[cursor]
    ) {
      matchedIndices.add(cursor)
      pendingMatches.delete(cursor)
      i += 1
      cursor = releaseContiguous(normalizedTargets, cursor + 1, matchedIndices, pendingMatches)
      if (scanCursor < cursor) scanCursor = cursor
      continue
    }

    // Buffer later matches into `pendingMatches` without highlighting them out of order.
    let foundAt = -1
    let usedPair = false
    for (let k = scanCursor; k < normalizedTargets.length; k += 1) {
      if (k === cursor) continue
      const distanceFromCursor = k - cursor
      const distanceFromScan = k - scanCursor
      if (distanceFromCursor > MAX_PHRASE_LOOKAHEAD) break
      if (matchedIndices.has(k) || pendingMatches.has(k)) continue
      const target = normalizedTargets[k]
      if (!target) continue

      const hasTwoWordMatch =
        nextToken !== undefined &&
        k + 1 < normalizedTargets.length &&
        !matchedIndices.has(k + 1) &&
        !pendingMatches.has(k + 1) &&
        target === token &&
        normalizedTargets[k + 1] === nextToken

      if (distanceFromScan <= SMALL_SKIP_WINDOW && !requirePhraseToSkip) {
        if (target === token) {
          foundAt = k
          break
        }
        if (nextToken && `${token}${nextToken}` === target) {
          foundAt = k
          usedPair = true
          break
        }
      } else if (hasTwoWordMatch) {
        foundAt = k
        break
      }
    }

    if (foundAt !== -1) {
      pendingMatches.add(foundAt)
      scanCursor = foundAt + 1
      if (usedPair) i += 1
    }
  }

  if (options?.scanCursorRef) {
    options.scanCursorRef.current = Math.max(cursor, scanCursor)
  }
  return cursor
}

/**
 * Legacy prefix helper kept for direct unit tests; delegates to sequential exact matching.
 */
export function advanceExactWords(
  normalizedTargets: string[],
  startCursor: number,
  transcript: string,
): number {
  const dummy = new Set<number>()
  return advanceLiveWords(normalizedTargets, startCursor, transcript, dummy)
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
  const [nextWordIndex, setNextWordIndex] = useState(0)
  const [liveWordIndices, setLiveWordIndices] = useState<ReadonlySet<number>>(() => new Set())

  const confirmedRef = useRef(0)
  const confirmedIndicesRef = useRef<Set<number>>(new Set())
  const pendingMatchesRef = useRef<Set<number>>(new Set())
  const scanCursorRef = useRef(0)
  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null)
  const stoppingRecRef = useRef<SpeechRecognitionInstance | null>(null)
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
    stoppingRecRef.current = null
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

  const syncConfirmedOnly = useCallback(() => {
    setMatchedCount(confirmedIndicesRef.current.size)
    setNextWordIndex(confirmedRef.current)
    setLiveWordIndices(new Set(confirmedIndicesRef.current))
  }, [])

  const stopGracefully = useCallback(() => {
    const rec = recognitionRef.current
    if (!rec) {
      syncConfirmedOnly()
      return
    }
    if (stoppingRecRef.current === rec) return
    stoppingRecRef.current = rec
    rec.onerror = null
    // Keep rec.onresult attached until onend so rec.stop() flushes pending final words
    // before clearing any remaining unconfirmed interim highlights.
    rec.onend = () => {
      if (recognitionRef.current === rec) recognitionRef.current = null
      if (stoppingRecRef.current === rec) stoppingRecRef.current = null
      rec.onresult = null
      rec.onend = null
      syncConfirmedOnly()
    }
    try {
      rec.stop()
    } catch {
      if (recognitionRef.current === rec) recognitionRef.current = null
      if (stoppingRecRef.current === rec) stoppingRecRef.current = null
      rec.onresult = null
      rec.onend = null
      syncConfirmedOnly()
    }
  }, [syncConfirmedOnly])

  const stop = useCallback(() => {
    activeRef.current = false
    clearRestartTimer()
    stopGracefully()
  }, [clearRestartTimer, stopGracefully])

  const reset = useCallback(() => {
    activeRef.current = false
    clearRestartTimer()
    detachCurrent()
    confirmedRef.current = 0
    confirmedIndicesRef.current = new Set()
    pendingMatchesRef.current = new Set()
    scanCursorRef.current = 0
    processedFinalsRef.current.clear()
    setLiveWordIndices(new Set())
    setConfirmedCount(0)
    setMatchedCount(0)
    setNextWordIndex(0)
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
      let highestFinal = -1
      for (const idx of processedFinalsRef.current) {
        if (idx > highestFinal) highestFinal = idx
      }
      const interimParts: string[] = []
      for (let i = 0; i < event.results.length; i++) {
        const res = event.results[i]
        if (!res) continue
        const text = res[0]?.transcript ?? ''
        if (res.isFinal) {
          if (processedFinalsRef.current.has(i)) continue
          processedFinalsRef.current.add(i)
          if (i > highestFinal) highestFinal = i
          confirmedRef.current = advanceLiveWords(
            normalizedTargets,
            confirmedRef.current,
            text,
            confirmedIndicesRef.current,
            { pendingMatches: pendingMatchesRef.current, scanCursorRef },
          )
        } else if (i > highestFinal) {
          interimParts.push(text)
        }
      }
      const interimTranscript = interimParts.join(' ').trim()
      const previewIndices = new Set(confirmedIndicesRef.current)
      const previewPending = new Set(pendingMatchesRef.current)
      const previewScan = { current: scanCursorRef.current }
      const previewCursor = interimTranscript
        ? advanceLiveWords(
            normalizedTargets,
            confirmedRef.current,
            interimTranscript,
            previewIndices,
            {
              pendingMatches: previewPending,
              scanCursorRef: previewScan,
              requirePhraseToSkip: true,
            },
          )
        : confirmedRef.current
      setConfirmedCount(confirmedIndicesRef.current.size)
      setMatchedCount(previewIndices.size)
      setNextWordIndex(previewCursor)
      setLiveWordIndices(previewIndices)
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
      if (activeRef.current) {
        clearRestartTimer()
        restartTimerRef.current = setTimeout(() => {
          restartTimerRef.current = null
          if (activeRef.current) startSessionRef.current()
        }, RESTART_DELAY_MS)
      }
    }
  }, [clearRestartTimer, detachCurrent, language, normalizedTargets])

  useEffect(() => {
    startSessionRef.current = startSession
  }, [startSession])

  const pause = useCallback(() => {
    activeRef.current = false
    clearRestartTimer()
    stopGracefully()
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
    confirmedIndicesRef.current = new Set()
    pendingMatchesRef.current = new Set()
    scanCursorRef.current = 0
    processedFinalsRef.current.clear()
    setLiveWordIndices(new Set())
    setConfirmedCount(0)
    setMatchedCount(0)
    setNextWordIndex(0)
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
    nextWordIndex,
    spokenWordIndices: liveWordIndices,
    totalWords: words.length,
    isComplete,
    start,
    pause,
    resume,
    stop,
    reset,
  }
}
