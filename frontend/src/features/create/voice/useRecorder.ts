import { useCallback, useEffect, useRef, useState } from 'react'

export type RecorderState = 'idle' | 'requesting' | 'recording' | 'paused' | 'recorded' | 'error'

const MIME_TYPES = ['audio/webm', 'audio/mp4']

export function recorderSupported(): boolean {
  return typeof MediaRecorder !== 'undefined' && !!navigator.mediaDevices?.getUserMedia
}

function pickMime(): string | undefined {
  if (typeof MediaRecorder.isTypeSupported !== 'function') return undefined
  return MIME_TYPES.find((m) => MediaRecorder.isTypeSupported(m))
}

function describe(err: unknown): string {
  const name = (err as { name?: string } | null)?.name ?? ''
  if (name === 'NotAllowedError' || name === 'SecurityError')
    return "We could not use your microphone. Allow microphone access in your browser's site settings, then try again."
  if (name === 'NotFoundError' || name === 'OverconstrainedError')
    return 'We could not find a microphone on this device. Plug one in or switch it on, then try again.'
  return 'We could not record. Check your microphone, then try again.'
}

/** Records the microphone with MediaRecorder (audio/webm or audio/mp4) and stops by itself at `maxSeconds`. */
export function useRecorder({ maxSeconds }: { maxSeconds: number }) {
  const [state, setState] = useState<RecorderState>('idle')
  const [seconds, setSeconds] = useState(0)
  const [blob, setBlob] = useState<Blob | null>(null)
  const [error, setError] = useState<string | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const stream = useRef<MediaStream | null>(null)
  const timer = useRef<ReturnType<typeof setInterval> | null>(null)
  const elapsedRef = useRef(0)
  // Set before any await so a second press cannot open a second recording.
  const starting = useRef(false)
  // Bumped by discard/reset/unmount: a getUserMedia that resolves after that must not start recording.
  const generation = useRef(0)

  const clearTimer = useCallback(() => {
    if (timer.current) clearInterval(timer.current)
    timer.current = null
  }, [])

  const release = useCallback(() => {
    clearTimer()
    stream.current?.getTracks().forEach((t) => t.stop())
    stream.current = null
  }, [clearTimer])

  // Detaches and stops the recorder without producing a result.
  const discard = useCallback(() => {
    generation.current += 1
    const r = recorder.current
    recorder.current = null
    if (r) {
      r.ondataavailable = null
      r.onstop = null
      if (r.state !== 'inactive') r.stop()
    }
    release()
  }, [release])

  const stop = useCallback(() => {
    clearTimer()
    const rec = recorder.current
    if (rec && rec.state !== 'inactive') {
      if (rec.state === 'recording' && typeof rec.requestData === 'function') {
        try {
          rec.requestData()
        } catch {
          /* ignore if unsupported */
        }
      }
      rec.stop()
    }
  }, [clearTimer])

  const startTimer = useCallback(() => {
    clearTimer()
    timer.current = setInterval(() => {
      elapsedRef.current += 1
      setSeconds(elapsedRef.current)
      if (elapsedRef.current >= maxSeconds) stop()
    }, 1000)
  }, [clearTimer, maxSeconds, stop])

  const pause = useCallback(() => {
    const rec = recorder.current
    if (!rec || rec.state !== 'recording') return
    if (typeof rec.pause !== 'function') {
      setError('Pausing a recording is not supported in this browser.')
      return
    }
    clearTimer()
    if (typeof rec.requestData === 'function') {
      try {
        rec.requestData()
      } catch {
        /* ignore if unsupported */
      }
    }
    try {
      rec.pause()
      setState('paused')
    } catch {
      startTimer()
      setError('Could not pause the recording in this browser.')
    }
  }, [clearTimer, startTimer])

  const resume = useCallback(() => {
    const rec = recorder.current
    if (!rec || rec.state !== 'paused') return
    if (typeof rec.resume !== 'function') {
      setError('Resuming a recording is not supported in this browser.')
      return
    }
    try {
      rec.resume()
      setError(null)
      setState('recording')
      startTimer()
    } catch {
      setError('Could not resume the recording in this browser.')
    }
  }, [startTimer])

  const reset = useCallback(() => {
    discard()
    starting.current = false
    elapsedRef.current = 0
    setBlob(null)
    setSeconds(0)
    setError(null)
    setState('idle')
  }, [discard])

  const start = useCallback(async () => {
    if (starting.current) return
    if (!recorderSupported()) {
      setError('This browser cannot record audio.')
      setState('error')
      return
    }
    starting.current = true
    const mine = generation.current
    elapsedRef.current = 0
    setError(null)
    setBlob(null)
    setSeconds(0)
    setState('requesting')
    try {
      const media = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (mine !== generation.current) {
        media.getTracks().forEach((t) => t.stop())
        return
      }
      stream.current = media
      const mime = pickMime()
      const rec = new MediaRecorder(media, mime ? { mimeType: mime } : undefined)
      const chunks: Blob[] = []
      rec.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) chunks.push(e.data)
      }
      rec.onstop = () => {
        release()
        recorder.current = null
        starting.current = false
        setBlob(new Blob(chunks, { type: rec.mimeType || mime || 'audio/webm' }))
        setState('recorded')
      }
      recorder.current = rec
      rec.start(250)
      setState('recording')
      startTimer()
    } catch (err) {
      if (mine !== generation.current) return
      release()
      starting.current = false
      setError(describe(err))
      setState('error')
    }
  }, [release, startTimer])

  // Leaving the screen mid-recording frees the microphone and drops the audio.
  useEffect(() => discard, [discard])

  return { state, seconds, blob, start, pause, resume, stop, reset, error }
}
