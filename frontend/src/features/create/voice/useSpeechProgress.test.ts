import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { advanceExactWords, useSpeechProgress } from './useSpeechProgress'

describe('advanceExactWords', () => {
  it('matches normalized words in exact order and ignores punctuation/case', () => {
    const targets = ['hello', 'i', 'am', 'recording']
    expect(advanceExactWords(targets, 0, 'Hello, I am')).toBe(3)
    expect(advanceExactWords(targets, 3, 'RECORDING!')).toBe(4)
  })

  it('does not advance on incorrect words and does not skip expected words', () => {
    const targets = ['hello', 'world']
    // "Hi" does not match "hello"; "world" after "hi" cannot skip "hello".
    expect(advanceExactWords(targets, 0, 'Hi')).toBe(0)
    // Once "hello" is spoken, "hi" is ignored and "world" matches.
    expect(advanceExactWords(targets, 0, 'Hello')).toBe(1)
  })
})

describe('useSpeechProgress', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('tracks final vs interim results, ignores duplicates, pauses/resumes, and resets', () => {
    let instance: {
      onresult:
        | ((e: {
            resultIndex: number
            results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>
          }) => void)
        | null
      onend: (() => void) | null
    } | null = null

    class FakeSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend = null
      start() {
        instance = this
      }
      stop() {}
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', FakeSpeech)

    const { result } = renderHook(() =>
      useSpeechProgress({ script: 'Hello, I am here.', language: 'English' }),
    )
    expect(result.current.supported).toBe(true)
    expect(result.current.totalWords).toBe(4)

    act(() => result.current.start())

    // 1. Interim result previews 2 words, but confirmedCount stays 0.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello I' } }],
      })
    })
    expect(result.current.matchedCount).toBe(2)
    expect(result.current.confirmedCount).toBe(0)
    expect(result.current.isComplete).toBe(false)

    // 2. Stopping before finalization drops unconfirmed interim highlight.
    act(() => result.current.stop())
    expect(result.current.matchedCount).toBe(0)

    // 3. Restart and finalize "Hello" + incorrect "foo" -> only 1 word confirmed.
    act(() => result.current.start())
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Hello foo' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(1)
    expect(result.current.matchedCount).toBe(1)

    // 4. Duplicate final result at index 0 is ignored (must not advance if script had "Hello Hello").
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Hello I' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(1)

    // 5. Resume with new resultIndex 1 -> advances through remaining words.
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'Hello' } },
          { isFinal: true, 0: { transcript: 'I am here' } },
        ],
      })
    })
    expect(result.current.confirmedCount).toBe(4)
    expect(result.current.isComplete).toBe(true)

    // 6. Reset clears all progress.
    act(() => result.current.reset())
    expect(result.current.confirmedCount).toBe(0)
    expect(result.current.matchedCount).toBe(0)
    expect(result.current.isComplete).toBe(false)
  })

  it('restarts safely after silence (no-speech + onend) and stops on fatal errors', () => {
    vi.useFakeTimers()
    const instances: Array<{
      onresult:
        | ((e: {
            resultIndex: number
            results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>
          }) => void)
        | null
      onerror: ((e: { error: string }) => void) | null
      onend: (() => void) | null
    }> = []

    class FakeSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend = null
      start() {
        instances.push(this)
      }
      stop() {}
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', FakeSpeech)

    const { result } = renderHook(() =>
      useSpeechProgress({ script: 'Hello world', language: 'English' }),
    )
    act(() => result.current.start())
    expect(instances).toHaveLength(1)

    // Speak "Hello", then pause -> browser fires transient "no-speech" and onend.
    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Hello' } }],
      })
      instances[0].onerror?.({ error: 'no-speech' })
      instances[0].onend?.()
    })
    expect(result.current.confirmedCount).toBe(1)

    // After restart delay, a fresh session starts and preserves confirmedCount=1.
    act(() => {
      vi.advanceTimersByTime(200)
    })
    expect(instances).toHaveLength(2)

    // Resuming speech completes the script.
    act(() => {
      instances[1].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'world' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(2)
    expect(result.current.isComplete).toBe(true)

    // Fatal error ("not-allowed") prevents further restarts.
    act(() => {
      instances[1].onerror?.({ error: 'not-allowed' })
      instances[1].onend?.()
      vi.advanceTimersByTime(200)
    })
    expect(instances).toHaveLength(2)

    vi.useRealTimers()
  })

  it('preserves confirmed words across pause and resume without resetting progress', () => {
    const instances: Array<{
      onresult:
        | ((e: {
            resultIndex: number
            results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>
          }) => void)
        | null
    }> = []

    class FakeSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend = null
      start() {
        instances.push(this)
      }
      stop() {}
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', FakeSpeech)

    const { result } = renderHook(() =>
      useSpeechProgress({ script: 'Welcome to our store', language: 'English' }),
    )
    act(() => result.current.resume())
    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Welcome to' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(2)

    // Pause drops unconfirmed interim but preserves confirmedCount = 2.
    act(() => result.current.pause())
    expect(result.current.confirmedCount).toBe(2)
    expect(result.current.matchedCount).toBe(2)

    // Resume starts a fresh recognition session and keeps confirmedCount = 2.
    act(() => result.current.resume())
    expect(instances).toHaveLength(2)
    expect(result.current.confirmedCount).toBe(2)

    act(() => {
      instances[1].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'our store' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(4)
    expect(result.current.isComplete).toBe(true)
  })

  it('finalizes pending spoken words flushed by rec.stop() when pausing', () => {
    class FlushingSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult:
        | ((e: {
            resultIndex: number
            results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>
          }) => void)
        | null = null
      onerror: ((e: { error: string }) => void) | null = null
      onend: (() => void) | null = null
      start() {}
      stop() {
        this.onresult?.({
          resultIndex: 0,
          results: [{ isFinal: true, 0: { transcript: 'Welcome to' } }],
        })
        this.onend?.()
      }
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', FlushingSpeech)

    const { result } = renderHook(() =>
      useSpeechProgress({ script: 'Welcome to our store', language: 'English' }),
    )
    act(() => result.current.resume())
    act(() => result.current.pause())
    expect(result.current.confirmedCount).toBe(2)
    expect(result.current.matchedCount).toBe(2)
  })
})
