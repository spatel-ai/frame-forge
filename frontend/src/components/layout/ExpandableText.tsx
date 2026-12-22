import { useId, useState } from 'react'
import styles from './ExpandableText.module.css'

export interface ExpandableTextProps {
  /** Plain text to show; never HTML. */
  text: string
  /** Characters shown while collapsed. Shorter text is shown whole with no button. */
  previewChars?: number
  /** Element for the text, e.g. 'h3' when the text is a card title. */
  as?: 'p' | 'h2' | 'h3' | 'h4'
  textClassName?: string
}

/** Cuts at the last space before the limit, so a word is never split. */
function preview(text: string, limit: number): string {
  const chars = [...text]
  const cut = chars.slice(0, limit).join('')
  const lastSpace = cut.lastIndexOf(' ')
  return `${(lastSpace > limit / 2 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`
}

/** Long text shown short with "Read more", and in full with "Show less". */
export function ExpandableText({ text, previewChars = 240, as: Tag = 'p', textClassName }: ExpandableTextProps) {
  const [expanded, setExpanded] = useState(false)
  const id = useId()
  const isLong = [...text].length > previewChars

  return (
    <div className={styles.wrap}>
      <Tag id={id} className={[styles.text, textClassName ?? ''].filter(Boolean).join(' ')}>
        {isLong && !expanded ? preview(text, previewChars) : text}
      </Tag>
      {isLong && (
        <button
          type="button"
          className={styles.toggle}
          aria-expanded={expanded}
          aria-controls={id}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? 'Show less' : 'Read more'}
        </button>
      )}
    </div>
  )
}
