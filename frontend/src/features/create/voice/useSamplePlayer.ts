import { useCallback, useEffect, useRef, useState } from 'react'

export type SampleState = 'idle' | 'loading' | 'playing' | 'missing' | 'error'

/** Plays a preset's stored sample. The blob URL and the audio are released on stop, on a new choice and on unmount. */
export function useSamplePlayer() {
  const [state, setState] = useState<SampleState>('idle')
  const audio = useRef<HTMLAudioElement | null>(null)
  const url = useRef<string | null>(null)
  const token = useRef(0)

  const stop = useCallback(() => {
    token.current += 1
    if (audio.current) {
      audio.current.onended = null
      audio.current.onerror = null
      audio.current.pause()
      audio.current = null
    }
    if (url.current) URL.revokeObjectURL(url.current)
    url.current = null
    setState('idle')
  }, [])
  useEffect(() => stop, [stop])

  const play = async (fetchBlob: () => Promise<Blob>) => {
    stop()
    const mine = token.current
    setState('loading')
    try {
      const blob = await fetchBlob()
      if (mine !== token.current) return
      url.current = URL.createObjectURL(blob)
      const el = new Audio(url.current)
      audio.current = el
      el.onended = () => {
        if (mine === token.current) stop()
      }
      el.onerror = () => {
        if (mine !== token.current) return
        stop()
        setState('error')
      }
      await el.play()
      if (mine === token.current) setState('playing')
    } catch (err) {
      if (mine !== token.current) return
      const missing = (err as { status?: number } | null)?.status === 404
      stop()
      setState(missing ? 'missing' : 'error')
    }
  }
  return { state, play, stop }
}
