import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { Tabs, type TabItem } from './Tabs'

const ITEMS: TabItem[] = [
  { id: 'current', label: 'Videos', count: 3 },
  { id: 'archived', label: 'Archived', count: 1 },
]

function Controlled({ onChange }: { onChange?: (id: string) => void }) {
  const [value, setValue] = useState('current')
  return (
    <>
      <Tabs
        label="Your videos"
        idPrefix="t"
        items={ITEMS}
        value={value}
        onChange={(id) => {
          setValue(id)
          onChange?.(id)
        }}
      />
      <div role="tabpanel" id={`t-panel-${value}`} aria-labelledby={`t-tab-${value}`}>
        Panel {value}
      </div>
    </>
  )
}

describe('Tabs', () => {
  it('names the tab list, shows each count and marks the selected tab', () => {
    render(<Controlled />)
    expect(screen.getByRole('tablist', { name: 'Your videos' })).not.toBeNull()
    const videos = screen.getByRole('tab', { name: 'Videos 3' })
    const archived = screen.getByRole('tab', { name: 'Archived 1' })
    expect(videos.getAttribute('aria-selected')).toBe('true')
    expect(archived.getAttribute('aria-selected')).toBe('false')
    expect(videos.getAttribute('aria-controls')).toBe('t-panel-current')
    // Only the selected tab is in the Tab order; arrows move between tabs.
    expect(videos.getAttribute('tabindex')).toBe('0')
    expect(archived.getAttribute('tabindex')).toBe('-1')
    expect(screen.getByRole('tabpanel', { name: 'Videos 3' })).not.toBeNull()
  })

  it('switches tabs by click and by the arrow, Home and End keys', async () => {
    const onChange = vi.fn()
    const user = userEvent.setup()
    render(<Controlled onChange={onChange} />)
    await user.click(screen.getByRole('tab', { name: 'Archived 1' }))
    expect(screen.getByText('Panel archived')).not.toBeNull()

    screen.getByRole('tab', { name: 'Archived 1' }).focus()
    await user.keyboard('{ArrowRight}')
    expect(document.activeElement?.textContent).toBe('Videos 3')
    await user.keyboard('{ArrowLeft}')
    expect(document.activeElement?.textContent).toBe('Archived 1')
    await user.keyboard('{Home}')
    expect(document.activeElement?.textContent).toBe('Videos 3')
    await user.keyboard('{End}')
    expect(document.activeElement?.textContent).toBe('Archived 1')
    expect(onChange.mock.calls).toEqual([['archived'], ['current'], ['archived'], ['current'], ['archived']])
  })

  it('leaves the count out when it is not given', () => {
    render(
      <Tabs label="L" idPrefix="x" items={[{ id: 'a', label: 'Alpha' }]} value="a" onChange={() => {}} />,
    )
    expect(screen.getByRole('tab', { name: 'Alpha' })).not.toBeNull()
  })
})
