import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, Outlet, useLocation } from 'react-router'
import { getConfig } from '../api/client'
import type { Config } from '../api/client'
import { useMe } from '../lib/session'
import { useWallet } from '../lib/wallet'
import { errMsg } from '../lib/util'
import { Banner, CreditsPill } from './feedback'
import { BottomNav, Sidebar, TopBar, usePageTitle } from './shell'
import styles from './AppShell.module.css'

const RETRY_MS = 3000

export type ShellContext = { config: Config | null; configError: string | null }

export default function AppShell() {
  usePageTitle()
  const { pathname } = useLocation()

  // Phones: with the keyboard, a focused control that is partly under the fixed bottom bar is scrolled clear of it.
  // The browser only does this when the control is wholly hidden; scroll-margin (base.css) sets the gap. Taps,
  // clicks, the content region itself, controls outside the tab order and controls already clear are left alone.
  useEffect(() => {
    let keyboard = false
    const onKey = (e: KeyboardEvent) => {
      if (!['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) keyboard = true
    }
    const onPointer = () => { keyboard = false }
    const onFocusIn = (e: FocusEvent) => {
      const el = e.target
      if (!keyboard || !(el instanceof HTMLElement) || typeof window.matchMedia !== 'function') return
      if (el.tabIndex < 0 || !window.matchMedia('(max-width: 767px)').matches || el.closest('nav, dialog')) return
      requestAnimationFrame(() => {
        const limit = window.innerHeight - (parseFloat(getComputedStyle(el).scrollMarginBottom) || 0)
        if (el.getBoundingClientRect().bottom > limit) el.scrollIntoView?.({ block: 'nearest' })
      })
    }
    document.addEventListener('keydown', onKey, true)
    document.addEventListener('pointerdown', onPointer, true)
    document.addEventListener('focusin', onFocusIn)
    return () => {
      document.removeEventListener('keydown', onKey, true)
      document.removeEventListener('pointerdown', onPointer, true)
      document.removeEventListener('focusin', onFocusIn)
    }
  }, [])
  const query = useQuery({
    queryKey: ['config'],
    queryFn: getConfig,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    // While the configuration has not loaded, try again every few seconds.
    refetchInterval: (q) => (q.state.data ? false : RETRY_MS),
    refetchIntervalInBackground: true,
  })
  const { data: me } = useMe()
  const wallet = useWallet(!!me)
  const config = query.data ?? null
  const configError = query.error && !config ? errMsg(query.error) : null

  const context: ShellContext = { config, configError }

  return (
    <div className={styles.shell}>
      <a href="#content" className={styles.skip}>Skip to content</a>
      <Sidebar />
      <div className={styles.column}>
        <TopBar mockMode={config?.provider === 'mock'} razorpayPayments={config?.payments === 'razorpay'}>
          {me && !wallet.isError && (
            <>
              <Link to="/wallet" className={styles.pillLink}>
                <CreditsPill balance={wallet.data?.available_credits} loading={wallet.isPending} />
              </Link>
              <Link to="/wallet?buy=1" className={styles.buyLink}>Buy credits</Link>
            </>
          )}
          {me && <span className={styles.userName} title={me.name}>{me.name}</span>}
        </TopBar>
        <main id="content" tabIndex={-1} className={styles.content}>
          {!pathname.startsWith('/youtube') && (
            <Banner tone="info" title="Internal testing only">
              Use only a photo of yourself, or of someone who has agreed. The output is AI-generated.
            </Banner>
          )}
          <Outlet context={context} />
        </main>
      </div>
      <BottomNav />
    </div>
  )
}
