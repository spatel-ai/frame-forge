import { useRef, type KeyboardEvent } from 'react'
import styles from './Tabs.module.css'

export interface TabItem {
  id: string
  label: string
  /** Optional number shown after the label (for example how many items the tab holds). */
  count?: number
}

export interface TabsProps {
  /** Accessible name of the tab list. */
  label: string
  /**
   * Prefix for element ids: each tab is `${idPrefix}-tab-${id}` and controls the panel
   * `${idPrefix}-panel-${id}`, which the page renders with role="tabpanel" and
   * aria-labelledby pointing back at the tab.
   */
  idPrefix: string
  items: TabItem[]
  value: string
  onChange: (id: string) => void
}

/**
 * A row of tabs (WAI-ARIA tabs pattern, automatic activation): only the selected tab is in the
 * Tab order; Left and Right arrows move to the previous or next tab and select it (wrapping),
 * Home and End go to the first and last. Each tab is a native button at least 44 px tall.
 */
export function Tabs({ label, idPrefix, items, value, onChange }: TabsProps) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({})

  const select = (index: number) => {
    const item = items[(index + items.length) % items.length]
    onChange(item.id)
    refs.current[item.id]?.focus()
  }

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const moves: Record<string, number> = {
      ArrowRight: index + 1,
      ArrowLeft: index - 1,
      Home: 0,
      End: items.length - 1,
    }
    if (!(event.key in moves)) return
    event.preventDefault()
    select(moves[event.key])
  }

  return (
    <div role="tablist" aria-label={label} className={styles.tabs}>
      {items.map((item, index) => {
        const active = item.id === value
        return (
          <button
            key={item.id}
            ref={(el) => {
              refs.current[item.id] = el
            }}
            type="button"
            role="tab"
            id={`${idPrefix}-tab-${item.id}`}
            aria-selected={active}
            aria-controls={`${idPrefix}-panel-${item.id}`}
            tabIndex={active ? 0 : -1}
            className={active ? `${styles.tab} ${styles.active}` : styles.tab}
            onClick={() => onChange(item.id)}
            onKeyDown={(event) => onKeyDown(event, index)}
          >
            {item.label}
            {item.count !== undefined && (
              <>
                {' '}
                <span className={styles.count}>{item.count}</span>
              </>
            )}
          </button>
        )
      })}
    </div>
  )
}
