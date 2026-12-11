import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { PauseIcon, PlayIcon } from '../icons'
import styles from './AudioPlayer.module.css'

function formatTime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

export interface AudioPlayerProps {
  src: string
  label?: string
  /** Optional fallback duration (seconds) before audio metadata loads (e.g., MediaRecorder blobs). */
  fallbackDuration?: number
}

/**
 * Custom audio player styled with the Frameforge design tokens.
 * Supports play/pause, playback progress scrubbing, and tabular time display.
 */
export function AudioPlayer({
  src,
  label = 'Audio playback',
  fallbackDuration = 0,
}: AudioPlayerProps) {
  const audioRef = useRef<HTMLAudioElement>(null)
  const [playing, setPlaying] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(fallbackDuration)
  const [loadError, setLoadError] = useState(false)

  useEffect(() => {
    setPlaying(false)
    setCurrentTime(0)
    setDuration(fallbackDuration)
    setLoadError(false)
  }, [src, fallbackDuration])

  const effectiveDuration = Number.isFinite(duration) && duration > 0 ? duration : fallbackDuration
  const progressPct =
    effectiveDuration > 0 ? Math.min(100, (currentTime / effectiveDuration) * 100) : 0

  async function togglePlay() {
    const el = audioRef.current
    if (!el) return
    if (playing) {
      el.pause()
      return
    }
    try {
      await el.play()
    } catch {
      setPlaying(false)
    }
  }

  function handleSeek(e: ChangeEvent<HTMLInputElement>) {
    const next = Number(e.target.value)
    setCurrentTime(next)
    if (audioRef.current) audioRef.current.currentTime = next
  }

  return (
    <div className={styles.player} role="region" aria-label={label}>
      <audio
        ref={audioRef}
        src={src}
        preload="metadata"
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration
          if (Number.isFinite(d) && d > 0) setDuration(d)
        }}
        onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          setPlaying(false)
          setCurrentTime(0)
        }}
        onError={() => {
          setPlaying(false)
          setLoadError(true)
        }}
      />
      <button
        type="button"
        className={styles.playButton}
        onClick={() => void togglePlay()}
        aria-label={playing ? `Pause ${label}` : `Play ${label}`}
        disabled={loadError}
      >
        {playing ? <PauseIcon size={18} /> : <PlayIcon size={18} />}
      </button>
      <div className={styles.trackWrap}>
        <input
          type="range"
          className={styles.range}
          min={0}
          max={effectiveDuration > 0 ? effectiveDuration : 1}
          step={0.1}
          value={Math.min(currentTime, effectiveDuration > 0 ? effectiveDuration : 1)}
          onChange={handleSeek}
          aria-label="Playback progress"
          disabled={loadError || effectiveDuration <= 0}
          style={{ '--progress': `${progressPct}%` } as React.CSSProperties}
        />
      </div>
      <span className={styles.time} aria-live="off">
        {formatTime(currentTime)} / {formatTime(effectiveDuration)}
      </span>
      {loadError && (
        <span className={styles.error} role="alert">
          Unable to play recording.
        </span>
      )}
    </div>
  )
}
