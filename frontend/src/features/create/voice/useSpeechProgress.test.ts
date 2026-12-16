import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { advanceExactWords, advanceLiveWords, normalizeWord, useSpeechProgress } from './useSpeechProgress'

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
      stop() {
        ;(this.onend as (() => void) | null)?.()
      }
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
      stop() {
        ;(this.onend as (() => void) | null)?.()
      }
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
      stop() {
        ;(this.onend as (() => void) | null)?.()
      }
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

  it('handles split contractions and punctuation without highlighting unspoken words', () => {
    const targets = "Hello! It's our store.".split(/\s+/).map(normalizeWord)
    const matched = new Set<number>()
    const cursor = advanceLiveWords(targets, 0, "hello it 's our", matched)
    expect(cursor).toBe(3)
    expect([...matched]).toEqual([0, 1, 2])
    expect(matched.has(3)).toBe(false)
  })

  it('live highlights across skipped words and phrases without getting stuck', () => {
    let instance: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class LiveSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend = null
      start() {
        instance = this
      }
      stop() {
        ;(this.onend as (() => void) | null)?.()
      }
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', LiveSpeech)

    const script =
      'Hello I am recording this short sample so that my videos can speak in my own voice.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Interim result skips "this" and "so that": holds subsequent matches pending until earlier words resolve.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [
          {
            isFinal: false,
            0: { transcript: 'Hello I am recording short sample my videos' },
          },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(4)).toBe(false) // "this"
    expect(result.current.spokenWordIndices.has(5)).toBe(false) // "short" stays pending until "this" resolves
    expect(result.current.spokenWordIndices.has(10)).toBe(false) // "videos" stays pending

    // Once the missing earlier words ("this", "so", "that") are spoken, pending matches release in order.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [
          {
            isFinal: true,
            0: { transcript: 'Hello I am recording this short sample so that my videos can speak in my own voice.' },
          },
        ],
      })
    })
    expect(result.current.confirmedCount).toBe(17)
    expect(result.current.spokenWordIndices.has(4)).toBe(true) // "this"
    expect(result.current.spokenWordIndices.has(7)).toBe(true) // "so"
    expect(result.current.spokenWordIndices.has(8)).toBe(true) // "that"
    expect(result.current.spokenWordIndices.has(16)).toBe(true) // "voice."
  })

  it('highlights only the first "in" when spoken once, and both when spoken twice', () => {
    let instance: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class RepeatSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend = null
      start() {
        instance = this
      }
      stop() {
        ;(this.onend as (() => void) | null)?.()
      }
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', RepeatSpeech)

    const script = 'I am speaking in my normal voice, in a quiet room.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Interim then final for "I am speaking in my normal voice." -> only first "in" (index 3) highlighted.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'I am speaking in' } }],
      })
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'I am speaking in my normal voice.' } }],
      })
      // Duplicate final event at index 0 must not advance to the second "in".
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'I am speaking in my normal voice.' } }],
      })
    })
    expect(result.current.spokenWordIndices.has(3)).toBe(true) // first "in"
    expect(result.current.spokenWordIndices.has(7)).toBe(false) // second "in"
    expect(result.current.confirmedCount).toBe(7)

    // Speaking the second phrase highlights the second "in" (index 7).
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'I am speaking in my normal voice.' } },
          { isFinal: true, 0: { transcript: 'in a quiet room.' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(7)).toBe(true)
    expect(result.current.confirmedCount).toBe(11)
  })

  it('ignores distant single-word false match ("voice" -> "videos") and requires 2-word phrase beyond 4 words', () => {
    const script =
      'I am speaking in my voice at my normal pace, in a quiet room, and sharing my videos with you soon.'
    const targets = script.split(/\s+/).map(normalizeWord)

    // At cursor 5 ("voice"), speaking "videos" (distance 12 > 4) alone must NOT jump or buffer "videos" (index 17).
    const matched = new Set<number>([0, 1, 2, 3, 4])
    const pendingMatches = new Set<number>()
    const scanCursorRef = { current: 5 }
    const cursorAfterFalse = advanceLiveWords(targets, 5, 'videos', matched, {
      pendingMatches,
      scanCursorRef,
    })
    expect(cursorAfterFalse).toBe(5)
    expect(matched.has(17)).toBe(false)
    expect(pendingMatches.has(17)).toBe(false)

    // Skipping "voice at" and saying 2 words ("my normal") buffers {7, 8} without highlighting out of order.
    const cursorAfterSmallSkip = advanceLiveWords(targets, 5, 'my normal', matched, {
      pendingMatches,
      scanCursorRef,
    })
    expect(cursorAfterSmallSkip).toBe(5)
    expect(matched.has(7)).toBe(false)
    expect(pendingMatches.has(7)).toBe(true) // "my"
    expect(pendingMatches.has(8)).toBe(true) // "normal"

    // Saying "voice at" releases "voice", "at", and the pending "my normal" in strict script order.
    const cursorAfterResolved = advanceLiveWords(targets, 5, 'voice at', matched, {
      pendingMatches,
      scanCursorRef,
    })
    expect(cursorAfterResolved).toBe(9)
    expect(matched.has(5)).toBe(true)
    expect(matched.has(6)).toBe(true)
    expect(matched.has(7)).toBe(true)
    expect(matched.has(8)).toBe(true)
  })

  it('keeps confirmed highlights permanent across interim revisions, session restarts, pause/resume, and stop', () => {
    const instances: Array<{
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
      onend: (() => void) | null
    }> = []
    class StickySpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult = null
      onerror = null
      onend: (() => void) | null = null
      start() {
        instances.push(this)
      }
      stop() {
        this.onend?.()
      }
      abort() {}
    }
    vi.stubGlobal('SpeechRecognition', StickySpeech)
    vi.useFakeTimers()

    const script = 'I am reading clearly and at my normal pace.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Confirm "I am reading clearly and at my" via final result.
    act(() => {
      instances[0]?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'I am reading clearly and at my' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(7)
    expect(result.current.spokenWordIndices.has(5)).toBe(true) // "at"
    expect(result.current.spokenWordIndices.has(6)).toBe(true) // "my"

    // An interim revision that does not re-emit "at my" must NOT erase confirmed highlights,
    // and an interim-only word ("normal") must NOT become permanently confirmed.
    act(() => {
      instances[0]?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'I am reading clearly and at my' } },
          { isFinal: false, 0: { transcript: 'normal' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(5)).toBe(true)
    expect(result.current.spokenWordIndices.has(6)).toBe(true)
    expect(result.current.spokenWordIndices.has(7)).toBe(true) // interim "normal"
    expect(result.current.confirmedCount).toBe(7)

    // Session restart (onend while active) drops interim "normal" but keeps confirmed "at my".
    act(() => {
      instances[0]?.onend?.()
      vi.advanceTimersByTime(200)
    })
    expect(instances.length).toBe(2)

    // Pause and stop preserve confirmed "at my" while dropping unconfirmed interim highlights.
    act(() => result.current.pause())
    expect(result.current.spokenWordIndices.has(5)).toBe(true)
    expect(result.current.spokenWordIndices.has(6)).toBe(true)
    expect(result.current.spokenWordIndices.has(7)).toBe(false)

    act(() => result.current.resume())
    act(() => result.current.stop())
    expect(result.current.spokenWordIndices.has(5)).toBe(true)
    expect(result.current.spokenWordIndices.has(6)).toBe(true)
    expect(result.current.confirmedCount).toBe(7)

    vi.useRealTimers()
  })

  it('does not flicker on pause: waits for rec.stop() flush before dropping remaining interim highlights', () => {
    class DeferredStopSpeech {
      continuous = false
      interimResults = false
      lang = ''
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null = null
      onerror = null
      onend: (() => void) | null = null
      stopCalls = 0
      start() {
        instance = this
      }
      stop() {
        this.stopCalls += 1
        // Do NOT call onend synchronously — simulates Chrome flushing asynchronously.
      }
      abort() {}
    }
    let instance: DeferredStopSpeech | null = null
    vi.stubGlobal('SpeechRecognition', DeferredStopSpeech)

    const { result } = renderHook(() =>
      useSpeechProgress({ script: 'My name is Ananya today', language: 'English' }),
    )
    act(() => result.current.start())

    // Confirm "My name" and show interim "is Ananya".
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [
          { isFinal: true, 0: { transcript: 'My name' } },
          { isFinal: false, 0: { transcript: 'is Ananya' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(2)).toBe(true) // "is"
    expect(result.current.spokenWordIndices.has(3)).toBe(true) // "Ananya"

    // Calling pause() (even twice) must NOT synchronously wipe "is Ananya" or call stop() twice.
    act(() => {
      result.current.pause()
      result.current.pause()
    })
    expect((instance as DeferredStopSpeech | null)?.stopCalls).toBe(1)
    expect(result.current.spokenWordIndices.has(2)).toBe(true)
    expect(result.current.spokenWordIndices.has(3)).toBe(true)

    // Chrome flushes "is" as final, leaves "Ananya" unconfirmed, then fires onend.
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'My name' } },
          { isFinal: true, 0: { transcript: 'is' } },
        ],
      })
      instance?.onend?.()
    })
    expect(result.current.confirmedCount).toBe(3)
    expect(result.current.spokenWordIndices.has(0)).toBe(true)
    expect(result.current.spokenWordIndices.has(1)).toBe(true)
    expect(result.current.spokenWordIndices.has(2)).toBe(true)
    expect(result.current.spokenWordIndices.has(3)).toBe(false) // unconfirmed interim dropped after onend
  })

  it('keeps "Hello" highlighted across interim revisions and reconciles an earlier word recognized late', () => {
    let instance: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class ReconcileSpeech {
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
    vi.stubGlobal('SpeechRecognition', ReconcileSpeech)

    const script = 'Hello I am recording that short sample.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Test A: Confirm "Hello", then subsequent interim updates arrive (must never unhighlight "Hello").
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Hello' } }],
      })
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'Hello' } },
          { isFinal: false, 0: { transcript: 'banana' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "Hello" stays highlighted
    expect(result.current.confirmedCount).toBe(1)

    // Final event detects words after "that" ("I am recording short sample") while missing "that":
    // "I am recording" highlights, while "short" (5) and "sample." (6) stay pending and NOT highlighted.
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'Hello' } },
          { isFinal: true, 0: { transcript: 'I am recording short sample' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true)
    expect(result.current.spokenWordIndices.has(3)).toBe(true) // "recording"
    expect(result.current.spokenWordIndices.has(4)).toBe(false) // "that" still unresolved
    expect(result.current.spokenWordIndices.has(5)).toBe(false) // "short" held in pending queue
    expect(result.current.spokenWordIndices.has(6)).toBe(false) // "sample." held in pending queue
    expect(result.current.confirmedCount).toBe(4)

    // When "that" is recognized later, "that" highlights first and releases "short" & "sample." in script order.
    act(() => {
      instance?.onresult?.({
        resultIndex: 2,
        results: [
          { isFinal: true, 0: { transcript: 'Hello' } },
          { isFinal: true, 0: { transcript: 'I am recording short sample' } },
          { isFinal: true, 0: { transcript: 'that' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(4)).toBe(true) // "that"
    expect(result.current.spokenWordIndices.has(5)).toBe(true) // "short"
    expect(result.current.spokenWordIndices.has(6)).toBe(true) // "sample."
    expect(result.current.confirmedCount).toBe(7)
    expect(result.current.isComplete).toBe(true)
  })

  it('recovers from a genuinely missed word on a confident phrase without freezing continuous speech', () => {
    let instance: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class ContinuousSpeech {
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
    vi.stubGlobal('SpeechRecognition', ContinuousSpeech)

    const script =
      'Hello I am recording this short sample so that my videos can speak in my own voice.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Miss "this" (4) completely and continue speaking at normal speed ("short sample so that my videos can speak in my own voice.").
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [
          { isFinal: true, 0: { transcript: 'Hello I am recording' } },
          { isFinal: true, 0: { transcript: 'short sample so that my videos can speak in my own voice.' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(4)).toBe(false) // genuinely missed "this" stays unhighlighted
    expect(result.current.spokenWordIndices.has(5)).toBe(true) // "short" recovered
    expect(result.current.spokenWordIndices.has(16)).toBe(true) // "voice." reached without freezing
    expect(result.current.confirmedCount).toBe(16)
  })
})
