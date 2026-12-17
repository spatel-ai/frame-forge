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

    // 1. Interim result highlights 2 words persistently for the session.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello I' } }],
      })
    })
    expect(result.current.matchedCount).toBe(2)
    expect(result.current.spokenWordIndices.has(0)).toBe(true)
    expect(result.current.spokenWordIndices.has(1)).toBe(true)
    expect(result.current.isComplete).toBe(false)

    // 2. Stopping preserves highlighted words; start() resets for a new session.
    act(() => result.current.stop())
    expect(result.current.matchedCount).toBe(2)

    // 3. Restart via start() resets and finalizes "Hello" + incorrect "foo" -> only 1 word highlighted.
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

    // Interim result skips "this" and "so that": immediately continues highlighting without blocking.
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
    expect(result.current.spokenWordIndices.has(7)).toBe(false) // "so"
    expect(result.current.spokenWordIndices.has(8)).toBe(false) // "that"
    expect(result.current.spokenWordIndices.has(5)).toBe(true) // "short"
    expect(result.current.spokenWordIndices.has(10)).toBe(true) // "videos"

    // Final result continues seamlessly to the end.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [
          {
            isFinal: true,
            0: { transcript: 'Hello I am recording short sample my videos can speak in my own voice.' },
          },
        ],
      })
    })
    expect(result.current.confirmedCount).toBe(14)
    expect(result.current.spokenWordIndices.has(4)).toBe(false) // "this"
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

    // At cursor 5 ("voice"), speaking "videos" (distance 12 > 3) alone must NOT jump to "videos" (index 17).
    const matched = new Set<number>([0, 1, 2, 3, 4])
    const cursorAfterFalse = advanceLiveWords(targets, 5, 'videos', matched)
    expect(cursorAfterFalse).toBe(5)
    expect(matched.has(17)).toBe(false)

    // Skipping "voice at" (2 words <= 3) and saying "my" recovers immediately without waiting for 3 words.
    const cursorAfterSmallSkip = advanceLiveWords(targets, 5, 'my normal pace', matched)
    expect(cursorAfterSmallSkip).toBe(10)
    expect(matched.has(5)).toBe(false) // "voice" stays unhighlighted
    expect(matched.has(6)).toBe(false) // "at" stays unhighlighted
    expect(matched.has(7)).toBe(true) // "my"
    expect(matched.has(9)).toBe(true) // "pace,"

    // Jumping 4..12 words works when 2 consecutive words match ("sharing my").
    const cursorAfterPhrase = advanceLiveWords(targets, 10, 'sharing my videos', matched)
    expect(cursorAfterPhrase).toBe(18)
    expect(matched.has(15)).toBe(true) // "sharing"
    expect(matched.has(16)).toBe(true) // "my"
    expect(matched.has(17)).toBe(true) // "videos"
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

    // An interim revision that does not re-emit "at my" must NOT erase previously highlighted words.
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
    expect(result.current.spokenWordIndices.has(7)).toBe(true) // "normal"
    expect(result.current.confirmedCount).toBe(8)

    // Session restart (onend while active) preserves all highlighted words.
    act(() => {
      instances[0]?.onend?.()
      vi.advanceTimersByTime(200)
    })
    expect(instances.length).toBe(2)

    // Pause and stop preserve all highlighted words.
    act(() => result.current.pause())
    expect(result.current.spokenWordIndices.has(5)).toBe(true)
    expect(result.current.spokenWordIndices.has(6)).toBe(true)
    expect(result.current.spokenWordIndices.has(7)).toBe(true)

    act(() => result.current.resume())
    act(() => result.current.stop())
    expect(result.current.spokenWordIndices.has(5)).toBe(true)
    expect(result.current.spokenWordIndices.has(6)).toBe(true)
    expect(result.current.confirmedCount).toBe(8)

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

    // Chrome flushes "is" as final, then fires onend; previously highlighted words stay persistent.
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
    expect(result.current.confirmedCount).toBe(4)
    expect(result.current.spokenWordIndices.has(0)).toBe(true)
    expect(result.current.spokenWordIndices.has(1)).toBe(true)
    expect(result.current.spokenWordIndices.has(2)).toBe(true)
    expect(result.current.spokenWordIndices.has(3)).toBe(true)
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

    const script = 'I am reading clearly and at my normal pace, in a quiet room.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Test A: Confirm "I am reading clearly and", then interim updates arrive (confirmed never disappear).
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'I am reading clearly and' } }],
      })
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'I am reading clearly and' } },
          { isFinal: false, 0: { transcript: 'banana' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "I"
    expect(result.current.spokenWordIndices.has(4)).toBe(true) // "and"
    expect(result.current.confirmedCount).toBe(5)

    // Missed "at" followed by "my" (1 word!) recovers immediately without waiting for 3 words or freezing.
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'I am reading clearly and' } },
          { isFinal: true, 0: { transcript: 'my normal pace in a quiet room' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(5)).toBe(false) // missed "at" stays unhighlighted
    expect(result.current.spokenWordIndices.has(6)).toBe(true) // "my" recovered immediately
    expect(result.current.spokenWordIndices.has(12)).toBe(true) // "room." reached smoothly
    expect(result.current.confirmedCount).toBe(12)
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

  it('preserves confirmed "videos" across pause, "video", and subsequent "I am reading"', () => {
    const instances: Array<{
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
      onend: (() => void) | null
    }> = []
    class SessionSpeech {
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
    vi.stubGlobal('SpeechRecognition', SessionSpeech)

    const script = 'videos so that I am reading clearly.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // 1. Say "videos" (confirmed).
    act(() => {
      instances[0]?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'videos' } }],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "videos"

    // 2. Pause and resume, then say "video" (not matched) followed by "I am reading".
    act(() => result.current.pause())
    expect(result.current.spokenWordIndices.has(0)).toBe(true)

    act(() => result.current.resume())
    act(() => {
      instances[1]?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'video' } }],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "videos" still highlighted

    act(() => {
      instances[1]?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'I am reading' } }],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "videos" NEVER disappears
    expect(result.current.spokenWordIndices.has(3)).toBe(true) // "I"
    expect(result.current.spokenWordIndices.has(4)).toBe(true) // "am"
    expect(result.current.spokenWordIndices.has(5)).toBe(true) // "reading"
  })

  it('recovers at expected "voice" after incorrect "videos" without requiring following words', () => {
    let instance: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class RecoverSpeech {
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
    vi.stubGlobal('SpeechRecognition', RecoverSpeech)

    const script = 'my own voice. I am reading clearly and sharing my videos soon.'
    const { result } = renderHook(() => useSpeechProgress({ script, language: 'English' }))
    act(() => result.current.start())

    // Confirm "my own".
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'my own' } }],
      })
    })
    expect(result.current.confirmedCount).toBe(2)

    // Say "videos" instead of "voice": must NOT highlight "voice." or jump to later "videos" (index 9).
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'my own' } },
          { isFinal: false, 0: { transcript: 'videos' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(2)).toBe(false)
    expect(result.current.spokenWordIndices.has(9)).toBe(false)

    // Repeat "voice" -> immediately highlights "voice." without needing "I am reading".
    act(() => {
      instance?.onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'my own' } },
          { isFinal: false, 0: { transcript: 'videos voice' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "my" intact
    expect(result.current.spokenWordIndices.has(1)).toBe(true) // "own" intact
    expect(result.current.spokenWordIndices.has(2)).toBe(true) // "voice." highlighted
    expect(result.current.spokenWordIndices.has(9)).toBe(false) // later "videos" untouched
  })

  it('never removes already highlighted words when Chrome revises interim or final transcripts', () => {
    let instance: {
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
    } | null = null
    class RevisionSpeech {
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
    vi.stubGlobal('SpeechRecognition', RevisionSpeech)

    const { result } = renderHook(() =>
      useSpeechProgress({ script: 'Hello I am recording my own voice.', language: 'English' }),
    )
    act(() => result.current.start())

    // Interim highlights "Hello I am".
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello I am' } }],
      })
    })
    expect([...result.current.spokenWordIndices]).toEqual([0, 1, 2])

    // Chrome revises the interim text and omits "I" -> "Hello" and "I" MUST remain highlighted.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'recording my' } }],
      })
    })
    expect(result.current.spokenWordIndices.has(0)).toBe(true) // "Hello"
    expect(result.current.spokenWordIndices.has(1)).toBe(true) // "I"
    expect(result.current.spokenWordIndices.has(2)).toBe(true) // "am"
    expect(result.current.spokenWordIndices.has(3)).toBe(true) // "recording"
    expect(result.current.spokenWordIndices.has(4)).toBe(true) // "my"

    // Subsequent final result with different words keeps all prior highlights.
    act(() => {
      instance?.onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'own voice' } }],
      })
    })
    expect(result.current.isComplete).toBe(true)

    // Starting a new recording session resets previous highlights.
    act(() => result.current.reset())
    expect(result.current.spokenWordIndices.size).toBe(0)
    expect(result.current.nextWordIndex).toBe(0)
  })

  it('keeps nextWordIndex stable across interim revisions, unrelated words, and recognition restarts', () => {
    vi.useFakeTimers()
    try {
      const instances: Array<{
        onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
        onend: (() => void) | null
      }> = []
      class StableCursorSpeech {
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
      vi.stubGlobal('SpeechRecognition', StableCursorSpeech)

      const { result } = renderHook(() =>
        useSpeechProgress({ script: 'Hello I am recording my voice.', language: 'English' }),
      )
      act(() => result.current.start())
      expect(result.current.nextWordIndex).toBe(0)

      // Interim matches "Hello I" -> nextWordIndex moves to 2 ("am").
      act(() => {
        instances[0].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: false, 0: { transcript: 'Hello I' } }],
        })
      })
      expect(result.current.nextWordIndex).toBe(2)
      expect(result.current.spokenWordIndices.has(2)).toBe(false)

      // Chrome revises interim to shorter/empty/unrelated text -> nextWordIndex MUST stay on 2 ("am").
      act(() => {
        instances[0].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: false, 0: { transcript: 'Hello' } }],
        })
      })
      expect(result.current.nextWordIndex).toBe(2)

      act(() => {
        instances[0].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: false, 0: { transcript: 'banana' } }],
        })
      })
      expect(result.current.nextWordIndex).toBe(2)

      // Recognition restarts after silence -> nextWordIndex remains 2 ("am") until matched.
      act(() => {
        instances[0].onend?.()
        vi.advanceTimersByTime(200)
      })
      expect(instances).toHaveLength(2)
      expect(result.current.nextWordIndex).toBe(2)

      // Speaking "am" advances nextWordIndex to 3 ("recording").
      act(() => {
        instances[1].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: true, 0: { transcript: 'am' } }],
        })
      })
      expect(result.current.spokenWordIndices.has(2)).toBe(true)
      expect(result.current.nextWordIndex).toBe(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('recovers past skipped "sample" and "speak" in full script without stalling across interim/final and pause/resume', () => {
    vi.useFakeTimers()
    try {
      const instances: Array<{
        onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
        onend: (() => void) | null
      }> = []
      class FullScriptSpeech {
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
      vi.stubGlobal('SpeechRecognition', FullScriptSpeech)

      const fullScript =
        'Hello! I am recording this short sample so that my videos can speak in my own voice. I am reading clearly and at my normal pace, in a quiet room, without music or other voices in the background. Thank you for listening, and I look forward to sharing my videos with you soon.'
      const { result } = renderHook(() =>
        useSpeechProgress({ script: fullScript, language: 'English' }),
      )
      act(() => result.current.start())

      // 1. Interim then final for "Hello I am recording this short" (indices 0..5).
      act(() => {
        instances[0].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: false, 0: { transcript: 'Hello I am recording this short' } }],
        })
      })
      expect(result.current.nextWordIndex).toBe(6) // "sample"
      act(() => {
        instances[0].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: true, 0: { transcript: 'Hello I am recording this short' } }],
        })
      })
      expect(result.current.nextWordIndex).toBe(6)

      // 2. Skip "sample" (6) and speak "so that my videos can" (7..11) as interim, then pause/resume before final.
      act(() => {
        instances[0].onresult?.({
          resultIndex: 1,
          results: [
            { isFinal: true, 0: { transcript: 'Hello I am recording this short' } },
            { isFinal: false, 0: { transcript: 'so that my videos can' } },
          ],
        })
      })
      expect(result.current.spokenWordIndices.has(6)).toBe(false) // "sample" skipped
      for (let idx = 7; idx <= 11; idx++) {
        expect(result.current.spokenWordIndices.has(idx)).toBe(true)
      }
      expect(result.current.nextWordIndex).toBe(12) // "speak"

      // Pause and resume while at "speak" (12).
      act(() => {
        result.current.pause()
        instances[0].onend?.()
      })
      expect(result.current.nextWordIndex).toBe(12)
      act(() => result.current.resume())
      expect(instances).toHaveLength(2)

      // 3. Interim misses "speak" (12) and recognizes "in my own voice" (13..16) -> must advance past "speak" to 17 ("I").
      act(() => {
        instances[1].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: false, 0: { transcript: 'in my own voice' } }],
        })
      })
      for (let idx = 13; idx <= 16; idx++) {
        expect(result.current.spokenWordIndices.has(idx)).toBe(true)
      }
      expect(result.current.nextWordIndex).toBe(17) // "I"

      // 4. Continue with "I am reading clearly and at my normal pace" (17..25).
      act(() => {
        instances[1].onresult?.({
          resultIndex: 0,
          results: [{ isFinal: true, 0: { transcript: 'I am reading clearly and at my normal pace' } }],
        })
      })
      for (let idx = 17; idx <= 25; idx++) {
        expect(result.current.spokenWordIndices.has(idx)).toBe(true)
      }
      expect(result.current.nextWordIndex).toBe(26) // "in"
      // Earlier highlights (0..5, 7..11, 13..16) remain intact.
      for (let idx = 0; idx <= 5; idx++) {
        expect(result.current.spokenWordIndices.has(idx)).toBe(true)
      }
    } finally {
      vi.useRealTimers()
    }
  })

  it('matches repeated "I am" and "in" sequentially at current script position without jumping ahead', () => {
    const instances: Array<{
      onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null
      onend: (() => void) | null
    }> = []
    class SequentialSpeech {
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
    vi.stubGlobal('SpeechRecognition', SequentialSpeech)

    const fullScript =
      'Hello! I am recording this short sample so that my videos can speak in my own voice. I am reading clearly and at my normal pace, in a quiet room, without music or other voices in the background. Thank you for listening, and I look forward to sharing my videos with you soon.'
    const { result } = renderHook(() =>
      useSpeechProgress({ script: fullScript, language: 'English' }),
    )
    act(() => result.current.start())

    // 1. Cumulative interim: "Hello" -> "Hello I am" -> "Hello I am recording"
    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello' } }],
      })
    })
    expect([...result.current.spokenWordIndices]).toEqual([0])
    expect(result.current.nextWordIndex).toBe(1) // "I"

    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello I am' } }],
      })
    })
    expect([...result.current.spokenWordIndices]).toEqual([0, 1, 2])
    expect(result.current.spokenWordIndices.has(17)).toBe(false) // second "I"
    expect(result.current.spokenWordIndices.has(18)).toBe(false) // second "am"
    expect(result.current.nextWordIndex).toBe(3) // "recording"

    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello I am recording' } }],
      })
    })
    // Re-emitting the same cumulative interim must NOT jump to second "I am" (17, 18).
    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: false, 0: { transcript: 'Hello I am recording' } }],
      })
    })
    expect([...result.current.spokenWordIndices]).toEqual([0, 1, 2, 3])
    expect(result.current.spokenWordIndices.has(17)).toBe(false)
    expect(result.current.spokenWordIndices.has(18)).toBe(false)
    expect(result.current.spokenWordIndices.has(13)).toBe(false) // "in"
    expect(result.current.nextWordIndex).toBe(4) // "this"

    // Finalize first utterance, then speak "this short", then "sample".
    act(() => {
      instances[0].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'Hello I am recording' } }],
      })
    })
    expect(result.current.nextWordIndex).toBe(4) // "this"

    act(() => {
      instances[0].onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'Hello I am recording' } },
          { isFinal: false, 0: { transcript: 'this short' } },
        ],
      })
    })
    expect(result.current.nextWordIndex).toBe(6) // "sample"

    // Pause and resume between "this short" and "sample": cursor stays at 6 ("sample").
    act(() => {
      result.current.pause()
      instances[0].onend?.()
    })
    expect(result.current.nextWordIndex).toBe(6)
    act(() => result.current.resume())
    expect(instances).toHaveLength(2)
    expect(result.current.nextWordIndex).toBe(6)

    act(() => {
      instances[1].onresult?.({
        resultIndex: 0,
        results: [{ isFinal: true, 0: { transcript: 'sample' } }],
      })
    })
    expect(result.current.spokenWordIndices.has(6)).toBe(true)
    expect(result.current.nextWordIndex).toBe(7) // "so"

    // Speak "so that my videos can speak" (7..12)
    act(() => {
      instances[1].onresult?.({
        resultIndex: 1,
        results: [
          { isFinal: true, 0: { transcript: 'sample' } },
          { isFinal: true, 0: { transcript: 'so that my videos can speak' } },
        ],
      })
    })
    expect(result.current.nextWordIndex).toBe(13) // first "in"

    // Speak "in my own voice" (13..16): only first "in" (13) highlighted, not second "in" (26).
    act(() => {
      instances[1].onresult?.({
        resultIndex: 2,
        results: [
          { isFinal: true, 0: { transcript: 'sample' } },
          { isFinal: true, 0: { transcript: 'so that my videos can speak' } },
          { isFinal: false, 0: { transcript: 'in my own voice' } },
        ],
      })
    })
    expect(result.current.spokenWordIndices.has(13)).toBe(true)
    expect(result.current.spokenWordIndices.has(26)).toBe(false)
    expect(result.current.spokenWordIndices.has(17)).toBe(false) // second "I" not yet spoken
    expect(result.current.nextWordIndex).toBe(17) // second "I"

    // Speak "I am reading clearly" (17..20) then "and at my normal pace" (21..25).
    act(() => {
      instances[1].onresult?.({
        resultIndex: 2,
        results: [
          { isFinal: true, 0: { transcript: 'sample' } },
          { isFinal: true, 0: { transcript: 'so that my videos can speak' } },
          { isFinal: true, 0: { transcript: 'in my own voice' } },
          { isFinal: false, 0: { transcript: 'I am reading clearly' } },
        ],
      })
    })
    for (let idx = 17; idx <= 20; idx++) {
      expect(result.current.spokenWordIndices.has(idx)).toBe(true)
    }
    expect(result.current.nextWordIndex).toBe(21) // "and"

    act(() => {
      instances[1].onresult?.({
        resultIndex: 3,
        results: [
          { isFinal: true, 0: { transcript: 'sample' } },
          { isFinal: true, 0: { transcript: 'so that my videos can speak' } },
          { isFinal: true, 0: { transcript: 'in my own voice' } },
          { isFinal: true, 0: { transcript: 'I am reading clearly and at my normal pace' } },
        ],
      })
    })
    for (let idx = 0; idx <= 25; idx++) {
      expect(result.current.spokenWordIndices.has(idx)).toBe(true)
    }
    expect(result.current.spokenWordIndices.has(26)).toBe(false) // second "in" still unhighlighted
    expect(result.current.nextWordIndex).toBe(26) // "in"
  })
})
