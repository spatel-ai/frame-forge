import type { Config } from '../../../api/client'

export type VoiceOptions = NonNullable<Config['voice_options']>
export type VoicePreset = VoiceOptions['presets'][number]
export type VoiceGender = VoicePreset['gender']

/**
 * Normalized catalog entry for a ready-made voice. Supports the current `/config` preset shape as well as
 * richer catalog metadata (`description`, `characteristics` / `tags`, `sample_url`) when provided by the API.
 */
export interface VoiceCatalogItem {
  id: string
  name: string
  gender: VoiceGender
  style?: string | null
  languages: readonly string[]
  sample_languages: readonly string[]
  description: string | null
  characteristics: readonly string[]
  sample_url: string | null
}

/**
 * The voice for a new video. `default` sends no voice fields at all. A `spoken` choice only exists once a
 * recording is made and its own-voice box is ticked; `consentVersion` is the wording the customer saw.
 */
export type VoiceChoice =
  | { kind: 'default' }
  | { kind: 'preset'; presetId: string }
  | { kind: 'spoken'; recording: Blob; consent: true; consentVersion: string }
  | { kind: 'my_voice'; myVoiceId: string }
export type CloneOptions = NonNullable<VoiceOptions['clone']>
