import type { ReactNode } from 'react'
import { Stepper } from '../../components/layout'
import { useMe } from '../../lib/session'
import { EmailNotice } from './EmailNotice'
import { STEPS } from './steps'
import styles from './CreateLayout.module.css'

/** Temporarily hide the email-confirmation banner in local Vite dev (`npm run dev`) only. */
export function shouldShowEmailNotice(
  me: { email_verified: boolean } | null | undefined,
  mode = import.meta.env.MODE,
  isDev = import.meta.env.DEV,
): boolean {
  if (!me || me.email_verified) return false
  if (isDev && mode === 'development') return false
  return true
}

/** Heading and stepper shared by every create screen. Omit `step` while the step is not yet known. */
export function CreateLayout({ step, children }: { step?: number; children: ReactNode }) {
  const { data: me } = useMe()
  return (
    <div className={styles.layout}>
      <h1 className={styles.title}>Create a video</h1>
      {shouldShowEmailNotice(me) && me && <EmailNotice user={me} />}
      {step !== undefined && <Stepper steps={STEPS} current={step} label="Create a video" />}
      {children}
    </div>
  )
}
