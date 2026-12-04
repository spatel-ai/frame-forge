import type { VoiceCatalogItem, VoicePreset } from './types'

type RawPreset = VoicePreset & {
  description?: unknown
  characteristics?: unknown
  tags?: unknown
  sample_url?: unknown
  sample_urls?: unknown
}

function readString(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  return trimmed ? trimmed : null
}

function readTraits(primary: unknown, fallback: unknown): string[] {
  const source = Array.isArray(primary) ? primary : Array.isArray(fallback) ? fallback : []
  const seen = new Set<string>()
  const result: string[] = []
  for (const entry of source) {
    const trait = readString(entry)
    if (!trait) continue
    const key = trait.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    result.push(trait)
  }
  return result
}

function readSampleUrl(raw: RawPreset, language: string): string | null {
  const direct = readString(raw.sample_url)
  if (direct) return direct
  if (raw.sample_urls && typeof raw.sample_urls === 'object' && !Array.isArray(raw.sample_urls)) {
    return readString((raw.sample_urls as Record<string, unknown>)[language])
  }
  return null
}

/**
 * Normalizes voice presets from `/config` (or an enriched catalog endpoint) into a consistent shape
 * without inventing descriptions or characteristics that the backend metadata does not supply.
 */
export function normalizeVoiceCatalog(presets: readonly VoicePreset[], language: string): VoiceCatalogItem[] {
  return presets.map((preset) => {
    const raw = preset as RawPreset
    return {
      id: preset.id,
      name: preset.name,
      gender: preset.gender,
      languages: preset.languages,
      sample_languages: preset.sample_languages,
      description: readString(raw.description),
      characteristics: readTraits(raw.characteristics, raw.tags),
      sample_url: readSampleUrl(raw, language),
    }
  })
}

export function hasVoiceSample(voice: VoiceCatalogItem, language: string): boolean {
  return Boolean(voice.sample_url) || voice.sample_languages.includes(language)
}
