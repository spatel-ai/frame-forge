import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { FormEvent } from 'react'
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { ApiError, changePassword, creditKey, getCredit, logout, logoutAll, meKey, NetworkError, resendVerification, saveCredit } from '../../api/client'
import type { Credit, User } from '../../api/client'
import { Banner, Dialog, Pill, Skeleton, SkeletonGroup } from '../../components/feedback'
import { Button, PasswordField, TextField } from '../../components/form'
import { Card } from '../../components/layout'
import { useMe } from '../../lib/session'
import { errMsg } from '../../lib/util'
import { useFields, validateConfirm, validateCurrentPassword, validateNewPassword } from '../../lib/validation'
import { storeId } from '../../lib/jobStorage'
import styles from './AccountPage.module.css'

const NETWORK_MESSAGE = 'We could not reach the server. Check your connection and try again.'
const failureMessage = (e: unknown) => (e instanceof NetworkError ? NETWORK_MESSAGE : errMsg(e))

function Profile({ user }: { user: User }) {
  const resend = useMutation({ mutationFn: resendVerification })
  const failure = resend.error ? failureMessage(resend.error) : null
  return (
    <Card>
      <h2 className={styles.heading}>Profile</h2>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt>Name</dt>
          <dd>{user.name}</dd>
        </div>
        <div className={styles.fact}>
          <dt>Email</dt>
          <dd>
            <span>{user.email}</span>
            {user.email_verified ? (
              <Pill tone="success" icon>Verified</Pill>
            ) : (
              <>
                <Pill tone="warning" icon>Not confirmed</Pill>
                <Button variant="secondary" busy={resend.isPending} busyLabel="Sending…" onClick={() => resend.mutate()}>
                  Send the link again
                </Button>
              </>
            )}
          </dd>
        </div>
      </dl>
      {!user.email_verified && resend.isSuccess && <p className={`${styles.note} ${styles.gap}`} role="status">The link was sent again. Check your inbox.</p>}
      {!user.email_verified && failure && <div className={styles.gap}><Banner tone="danger" title={failure} /></div>}
    </Card>
  )
}

/** The line shown on the closing card, as the customer will see it. Empty name means no credit. */
function CreditPreview({ name, phone, tagline }: { name: string; phone: string; tagline: string }) {
  const n = name.trim()
  if (!n) return <p className={styles.note}>No credit will be shown on your videos.</p>
  const p = phone.trim()
  const t = tagline.trim()
  return (
    <div className={styles.preview} aria-label="Preview">
      {t && <p className={styles.previewTag}>{t}</p>}
      <p className={styles.previewLine}>Created by: {n}{p ? ` · ${p}` : ''}</p>
    </div>
  )
}

/** Remounted (via key) once the saved credit loads, so the inputs start from it. */
function CreditForm({ credit }: { credit: Credit }) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(credit.name ?? '')
  const [phone, setPhone] = useState(credit.phone ?? '')
  const [tagline, setTagline] = useState(credit.tagline ?? '')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [banner, setBanner] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const edit = (set: (v: string) => void) => (e: { target: { value: string } }) => {
    set(e.target.value)
    setSaved(false)
  }
  const save = useMutation({
    mutationFn: () => saveCredit({ name, phone, tagline }),
    onSuccess: (c) => {
      queryClient.setQueryData(creditKey, c)
      setName(c.name ?? '')
      setPhone(c.phone ?? '')
      setTagline(c.tagline ?? '')
      setSaved(true)
    },
    onError: (err) => {
      const fields = err instanceof ApiError ? err.fields : {}
      const mine: Record<string, string> = {}
      for (const k of ['name', 'phone', 'tagline']) if (fields[k]) mine[k] = fields[k]
      setErrors(mine)
      setBanner(Object.keys(mine).length ? null : failureMessage(err))
    },
  })
  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (save.isPending) return
    setErrors({})
    setBanner(null)
    setSaved(false)
    save.mutate()
  }
  return (
    <form className={styles.form} onSubmit={onSubmit} noValidate>
      <div className={styles.narrow}>
        <TextField label="Name" placeholder="Heaven's" maxLength={40} autoComplete="organization" value={name} error={errors.name} onChange={edit(setName)} />
      </div>
      <div className={styles.narrow}>
        <TextField label="Phone" placeholder="98555-92799" type="tel" inputMode="tel" autoComplete="tel" value={phone} error={errors.phone} onChange={edit(setPhone)} />
      </div>
      <div className={styles.narrow}>
        <TextField label="Line above (optional)" placeholder="For Branding, Creativity & Printing" maxLength={60} value={tagline} error={errors.tagline} onChange={edit(setTagline)} />
      </div>
      <CreditPreview name={name} phone={phone} tagline={tagline} />
      <p className={styles.note}>Leave the name empty to show no credit.</p>
      {banner && <Banner tone="danger" title={banner} />}
      {saved && <Banner tone="success" title="Saved. New videos will show this credit." onDismiss={() => setSaved(false)} />}
      <Button type="submit" size="large" busy={save.isPending} busyLabel="Saving…">Save credit</Button>
    </form>
  )
}

function CreditOnVideos() {
  const credit = useQuery({ queryKey: creditKey, queryFn: getCredit })
  return (
    <Card>
      <h2 className={styles.heading}>Credit on your videos</h2>
      <p className={styles.line}>The closing card of each video ends with this line.</p>
      {credit.data ? (
        <CreditForm credit={credit.data} />
      ) : credit.isError ? (
        <Banner tone="danger" title="We could not load your credit line" action={<Button variant="secondary" onClick={() => void credit.refetch()}>Try again</Button>}>
          {failureMessage(credit.error)}
        </Banner>
      ) : (
        <SkeletonGroup label="Loading your credit line"><Skeleton height={160} /></SkeletonGroup>
      )}
    </Card>
  )
}

/** Remounted (via key) after a successful save, which is how the typed passwords are cleared. */
function PasswordForm({ onSaved, onStart }: { onSaved: () => void; onStart: () => void }) {
  const queryClient = useQueryClient()
  const [banner, setBanner] = useState<string | null>(null)
  const f = useFields({ current: '', next: '', confirm: '' }, {
    current: (v) => validateCurrentPassword(v.current),
    next: (v) => validateNewPassword(v.next),
    confirm: (v) => validateConfirm(v.next, v.confirm),
  }, ['current', 'next', 'confirm'])

  const save = useMutation({
    mutationFn: ({ current, next }: { current: string; next: string }) => changePassword(current, next),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: meKey })
      onSaved()
    },
    onError: (err) => {
      const fields = err instanceof ApiError ? err.fields : {}
      if (f.showServerErrors({ current: fields.current_password, next: fields.new_password })) setBanner(null)
      else setBanner(failureMessage(err))
    },
  })

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    if (save.isPending) return
    setBanner(null)
    if (!f.checkAll()) return
    onStart()
    save.mutate({ current: f.values.current, next: f.values.next })
  }

  return (
    <form className={styles.form} onSubmit={onSubmit} noValidate>
      <div className={styles.narrow}>
        <PasswordField
          ref={f.ref('current')}
          label="Current password"
          autoComplete="current-password"
          value={f.values.current}
          error={f.error('current')}
          onChange={(e) => f.set('current', e.target.value)}
          onBlur={() => f.blur('current')}
        />
      </div>
      <div className={styles.narrow}>
        <PasswordField
          ref={f.ref('next')}
          label="New password"
          hint="At least 10 characters."
          autoComplete="new-password"
          value={f.values.next}
          error={f.error('next')}
          onChange={(e) => f.set('next', e.target.value)}
          onBlur={() => f.blur('next')}
        />
      </div>
      <div className={styles.narrow}>
        <PasswordField
          ref={f.ref('confirm')}
          label="Confirm new password"
          autoComplete="new-password"
          value={f.values.confirm}
          error={f.error('confirm')}
          onChange={(e) => f.set('confirm', e.target.value)}
          onBlur={() => f.blur('confirm')}
        />
      </div>
      {banner && <Banner tone="danger" title={banner} />}
      <Button type="submit" size="large" busy={save.isPending} busyLabel="Saving…">Save new password</Button>
    </form>
  )
}

function ChangePassword() {
  const [saved, setSaved] = useState(false)
  const [formKey, setFormKey] = useState(0)
  const savedRef = useRef<HTMLDivElement>(null)
  // After a save the form is remounted empty; bring the confirmation into view and tell screen readers where focus went.
  useEffect(() => {
    if (!saved || !savedRef.current) return
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    savedRef.current.scrollIntoView?.({ block: 'center', behavior: reduce ? 'auto' : 'smooth' })
    savedRef.current.focus({ preventScroll: true })
  }, [saved])
  return (
    <Card>
      <h2 className={styles.heading}>Change password</h2>
      {saved && (
        <div className={styles.savedBanner} ref={savedRef} tabIndex={-1}>
          <Banner tone="success" title="Password changed. Your other devices were logged out." onDismiss={() => setSaved(false)} />
        </div>
      )}
      <PasswordForm
        key={formKey}
        onStart={() => setSaved(false)}
        onSaved={() => {
          setSaved(true)
          setFormKey((k) => k + 1)
        }}
      />
    </Card>
  )
}

function Sessions({ user }: { user: User }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [dialogError, setDialogError] = useState<string | null>(null)

  // Same clearing as a 401 (lib/session.ts): forget server data and the stored job id, then log in again.
  const leave = () => {
    queryClient.clear()
    storeId(null)
    void navigate('/login', { replace: true })
  }
  const onError = (err: unknown) => {
    setConfirming(false)
    setError(failureMessage(err))
  }
  // A failed "log out everywhere" stays in its dialog, next to the buttons.
  // The ref closes the gap before React re-renders the busy state (a fast double click).
  const everywhereSent = useRef(false)
  const everywhere = useMutation({
    mutationFn: logoutAll,
    onSuccess: leave,
    onError: (err) => setDialogError(failureMessage(err)),
    onSettled: () => { everywhereSent.current = false },
  })
  const single = useMutation({ mutationFn: logout, onSuccess: leave, onError })
  const n = user.active_sessions

  return (
    <>
      <Card>
        <h2 className={styles.heading}>Sessions</h2>
        <p className={styles.line}>You are logged in on {n} {n === 1 ? 'device' : 'devices'}.</p>
        <div className={styles.row}>
          <Button
            variant="danger"
            aria-describedby="logout-all-hint"
            onClick={() => {
              setError(null)
              setDialogError(null)
              setConfirming(true)
            }}
          >
            Log out everywhere
          </Button>
          <span id="logout-all-hint" className={styles.note}>You will need to log in again on every device, including this one.</span>
        </div>
      </Card>
      {error && <Banner tone="danger" title={error} onDismiss={() => setError(null)} />}
      <div className={styles.logout}>
        <Button
          variant="secondary"
          busy={single.isPending}
          busyLabel="Logging out…"
          onClick={() => {
            setError(null)
            single.mutate()
          }}
        >
          Log out
        </Button>
      </div>
      <Dialog open={confirming} onClose={() => !everywhere.isPending && setConfirming(false)} title="Log out everywhere?">
        <p className={styles.line}>You will need to log in again on every device, including this one.</p>
        {dialogError && <Banner tone="danger" title="We could not log you out everywhere">{dialogError}</Banner>}
        <div className={styles.actions}>
          <Button variant="secondary" onClick={() => setConfirming(false)} disabled={everywhere.isPending}>Cancel</Button>
          <Button
            variant="danger"
            busy={everywhere.isPending}
            busyLabel="Logging out…"
            onClick={() => {
              if (everywhere.isPending || everywhereSent.current) return
              everywhereSent.current = true
              setError(null)
              setDialogError(null)
              everywhere.mutate()
            }}
          >
            Log out everywhere
          </Button>
        </div>
      </Dialog>
    </>
  )
}

export default function AccountPage() {
  const { data: me } = useMe()
  return (
    <div className={styles.page}>
      <h1 className={styles.title}>Account</h1>
      {me ? (
        <>
          <Profile user={me} />
          <CreditOnVideos />
          <ChangePassword />
          <Sessions user={me} />
        </>
      ) : (
        <SkeletonGroup label="Loading your account">
          <Skeleton height={120} />
          <Skeleton height={240} />
        </SkeletonGroup>
      )}
    </div>
  )
}
