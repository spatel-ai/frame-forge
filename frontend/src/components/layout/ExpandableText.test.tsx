import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { ExpandableText } from './ExpandableText'

const LONG = 'word '.repeat(100).trim() // 499 characters

describe('ExpandableText', () => {
  it('shows short text whole, with no button', () => {
    render(<ExpandableText text="A short prompt" />)
    expect(screen.getByText('A short prompt')).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('shows long text cut at a word with Read more, and in full with Show less', async () => {
    render(<ExpandableText text={LONG} previewChars={50} as="h3" />)
    const heading = screen.getByRole('heading', { level: 3 })
    expect(heading.textContent).toBe(`${'word '.repeat(10).trim()}…`)
    const button = screen.getByRole('button', { name: 'Read more' })
    expect(button.getAttribute('aria-expanded')).toBe('false')
    expect(button.getAttribute('aria-controls')).toBe(heading.id)

    await userEvent.click(button)
    expect(heading.textContent).toBe(LONG)
    expect(screen.getByRole('button', { name: 'Show less' }).getAttribute('aria-expanded')).toBe('true')

    await userEvent.click(screen.getByRole('button', { name: 'Show less' }))
    expect(heading.textContent?.endsWith('…')).toBe(true)
  })

  it('counts characters like the server (code points), not UTF-16 units', () => {
    const emoji = '😀 '.repeat(10).trim() // 19 characters, 29 UTF-16 units
    render(<ExpandableText text={emoji} previewChars={20} />)
    expect(screen.queryByRole('button')).toBeNull()
  })
})
