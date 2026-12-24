/** Same limits as the server's `character_refs.py`, which checks the real content again. */
export const MAX_REFERENCES = 8
const MAX_BYTES = 10 * 1024 * 1024
export const ACCEPT = '.png,.jpg,.jpeg,.webp'

export const LABELS = [
  'Front view',
  'Side view',
  'Left view',
  'Right view',
  'Back view',
  'Full body',
  'Walking pose',
  'Running pose',
  'Jumping pose',
  'Sitting pose',
  'Waving pose',
  'Happy expression',
  'Surprised expression',
]

/** Rounded up, so a file over the limit never reads as equal to it. */
export function formatSize(bytes: number): string {
  const kb = bytes / 1024
  return kb < 1024 ? `${Math.ceil(kb)} KB` : `${(Math.ceil((kb / 1024) * 10) / 10).toFixed(1)} MB`
}

/** Why a file cannot be used, or undefined. */
export function pictureError(file: File): string | undefined {
  if (!/.\.(png|jpe?g|webp)$/i.test(file.name)) return 'Use a PNG, JPG, JPEG or WebP picture.'
  if (file.size === 0) return 'This file is empty.'
  if (file.size > MAX_BYTES) return `This picture is ${formatSize(file.size)}. The limit is 10 MB.`
  return undefined
}

/** "girl-walking.png" -> "Walking pose"; '' when the name does not say, so the customer chooses. */
export function guessLabel(fileName: string): string {
  const words = fileName.toLowerCase().split(/[^a-z]+/)
  return LABELS.find((label) => words.includes(label.toLowerCase().split(' ')[0])) ?? ''
}
