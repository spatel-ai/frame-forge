import { describe, expect, it } from 'vitest'
import { shouldShowEmailNotice } from './CreateLayout'

describe('shouldShowEmailNotice', () => {
  it('hides the banner in local Vite development mode for unverified users', () => {
    expect(shouldShowEmailNotice({ email_verified: false }, 'development', true)).toBe(false)
  })

  it('shows the banner in production for unverified users and hides it once verified', () => {
    expect(shouldShowEmailNotice({ email_verified: false }, 'production', false)).toBe(true)
    expect(shouldShowEmailNotice({ email_verified: true }, 'production', false)).toBe(false)
    expect(shouldShowEmailNotice(undefined, 'production', false)).toBe(false)
  })
})
