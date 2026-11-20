import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { useOutletContext } from 'react-router'
import { ApiError, approveJob, bannersKey, meKey, NetworkError } from '../../api/client'
import type { ShellContext } from '../../components/AppShell'
import type { Job } from '../../api/client'
import { Banner } from '../../components/feedback'
import { Button, TextField } from '../../components/form'
import { Card } from '../../components/layout'
import { useBanners } from '../../lib/banners'
import { errMsg } from '../../lib/util'
import { invalidateWallet, useWallet } from '../../lib/wallet'
import { BannerPicker } from './BannerPicker'
import { formatCredits } from './credits'
import { jobKey, NETWORK_MESSAGE } from './jobQueries'
import { NotEnoughCredits } from './NotEnoughCredits'
import styles from './screens.module.css'

const isNotVerified = (e: unknown) => e instanceof ApiError && e.status === 403 && e.code === 'email_not_verified'

const isInsufficient = (e: unknown) => e instanceof ApiError && e.code === 'insufficient_credits'

/** A banner the server no longer accepts: 422 on `banner_id`, or 404 `banner_not_found` (D-067). */
const isBannerError = (e: unknown) =>
  e instanceof ApiError && ((e.status === 422 && !!e.fields.banner_id) || (e.status === 404 && e.code === 'banner_not_found'))

/** A speaker name the server rejects: 422 with a message on `speaker_name`. */
const isSpeakerError = (e: unknown): e is ApiError => e instanceof ApiError && e.status === 422 && !!e.fields.speaker_name

export function ReviewScreen({ job, onReset }: { job: Job; onReset: () => void }) {
  const queryClient = useQueryClient()
  const { config } = useOutletContext<ShellContext>()
  const bannersOn = config?.banners_enabled === true
  const banners = useBanners(bannersOn)
  // Remembered for this job in component state only (D-067).
  const [bannerId, setBannerId] = useState<string | null>(null)
  const [bannerError, setBannerError] = useState<string | null>(null)
  // The name on the closing card (optional); a 422 on `speaker_name` shows under the field.
  const [speakerName, setSpeakerName] = useState('')
  const [speakerError, setSpeakerError] = useState<string | null>(null)
  // isPending only turns true on the next render, so a fast double tap could send two approves.
  // This ref is set synchronously by the first tap and cleared when that request settles.
  const approveSent = useRef(false)
  const approveMutation = useMutation({
    mutationFn: ({ id, name }: { id: string | null; name: string }) => approveJob(job.id, id ?? undefined, name || undefined),
    onSettled: () => {
      approveSent.current = false
    },
    onSuccess: (j) => {
      queryClient.setQueryData(jobKey(job.id), j)
      void invalidateWallet(queryClient)
    },
    onError: (e) => {
      if (isSpeakerError(e)) {
        setSpeakerError(e.fields.speaker_name)
        return
      }
      if (isBannerError(e)) {
        setBannerError(e instanceof ApiError ? e.fields.banner_id || e.message : '')
        setBannerId(null)
        void queryClient.invalidateQueries({ queryKey: bannersKey })
        return
      }
      if (isInsufficient(e)) {
        void invalidateWallet(queryClient)
        return
      }
      if (isNotVerified(e)) {
        void queryClient.invalidateQueries({ queryKey: meKey })
        return
      }
      // e.g. 409: state changed elsewhere; refresh
      if (e instanceof ApiError) void queryClient.invalidateQueries({ queryKey: jobKey(job.id) })
    },
  })
  const approving = approveMutation.isPending
  const { data: wallet } = useWallet()
  const price = job.price_credits
  const notEnough = !!wallet && price !== null && wallet.available_credits < price
  const creditsError = isInsufficient(approveMutation.error) ? errMsg(approveMutation.error) : null
  const approveError =
    approveMutation.error && !isNotVerified(approveMutation.error) && !isBannerError(approveMutation.error) && !isSpeakerError(approveMutation.error) && !creditsError
      ? approveMutation.error instanceof NetworkError
        ? NETWORK_MESSAGE
        : errMsg(approveMutation.error)
      : null

  const needsBanner = bannersOn && !bannerId

  const approve = () => {
    if (approving || approveSent.current) return
    if (bannersOn && !bannerId) return
    approveSent.current = true
    if (speakerError) setSpeakerError(null)
    // The closing card (and so the name) exists only while banners are on (D-083).
    approveMutation.mutate({ id: bannersOn ? bannerId : null, name: bannersOn ? speakerName.trim() : '' })
  }

  // The voice the customer chose (M5.7): the server's name for a preset or a saved voice, or their own recording.
  const voiceLabel = job.voice_kind === 'spoken' ? 'Your own recording' : (job.voice_name ?? null)

  return (
    <div className={`${styles.grid} ${styles.review}`}>
      <div className={styles.panel}>
        <Card padding="lg">
          <section className={styles.cardBody} aria-labelledby="h-voice">
            <h2 id="h-voice" className={styles.heading}>Listen to the voice</h2>
            {job.audio_url && <audio className={styles.media} controls src={job.audio_url} aria-label="Voice preview" />}
            {(job.audio_duration_seconds !== null || voiceLabel) && (
              <dl className={styles.facts}>
                {voiceLabel && (
                  <div className={styles.fact}>
                    <dt>Voice</dt>
                    <dd>{voiceLabel}</dd>
                  </div>
                )}
                {job.audio_duration_seconds !== null && (
                  <div className={styles.fact}>
                    <dt>Duration</dt>
                    <dd>{job.audio_duration_seconds.toFixed(1)} seconds</dd>
                  </div>
                )}
              </dl>
            )}
            <div>
              <span className={styles.label}>Script</span>
              <p className={styles.script}>{job.script}</p>
            </div>
          </section>
        </Card>
      </div>

      <div className={`${styles.panel} ${styles.reviewSide}`}>
        {bannersOn && (
          <Card padding="lg">
            <BannerPicker
              banners={banners}
              selected={bannerId}
              onSelect={(id) => {
                setBannerId(id)
                setBannerError(null)
              }}
              error={bannerError}
              disabled={approving}
            />
          </Card>
        )}
        {bannersOn && (
        <Card padding="lg">
          <section className={styles.cardBody} aria-labelledby="h-closing">
            <h2 id="h-closing" className={styles.heading}>Closing card</h2>
            <TextField
              label="Name on the closing card"
              hint="Shown at the end of the video, under the logo. English letters only."
              maxLength={60}
              autoComplete="off"
              value={speakerName}
              error={speakerError ?? undefined}
              disabled={approving}
              onChange={(e) => {
                setSpeakerName(e.target.value)
                setSpeakerError(null)
              }}
            />
          </section>
        </Card>
        )}
        <Card padding="lg">
          <section className={styles.cardBody} aria-labelledby="h-approve">
            <h2 id="h-approve" className={styles.heading}>Approve</h2>
            <p className={styles.note}>Happy with how it sounds? Approve it and we will make the video. Otherwise start over.</p>
            {job.image_reframed && (
              <Banner tone="info" title="Your photo was extended">
                Your photo wasn't portrait, so we extended it to a portrait shape. This is the photo the video will use; check that it looks right before you approve.
                {job.image_url && <img className={styles.reframed} src={job.image_url} alt="Your photo, extended to portrait" />}
              </Banner>
            )}
            {job.error && <Banner tone="danger" title="Something went wrong">{job.error}</Banner>}
            <dl className={styles.facts}>
              <div className={styles.fact}>
                <dt>Video price</dt>
                <dd>{price === null ? 'Price not available yet' : `${formatCredits(price)} credits`}</dd>
              </div>
              {wallet && (
                <div className={styles.fact}>
                  <dt>Available</dt>
                  <dd>{formatCredits(wallet.available_credits)} credits</dd>
                </div>
              )}
            </dl>
            {notEnough && wallet && price !== null ? (
              <NotEnoughCredits jobId={job.id}>
                {`This video costs ${formatCredits(price)} credits. You have ${formatCredits(wallet.available_credits)}.`}
              </NotEnoughCredits>
            ) : (
              creditsError && <NotEnoughCredits jobId={job.id}>{creditsError}</NotEnoughCredits>
            )}
            {approveError && <Banner tone="danger" title="We could not start your video">{approveError}</Banner>}
            <div className={styles.actions}>
              <Button size="large" busy={approving} busyLabel="Starting your video…" disabled={price === null || notEnough || needsBanner} onClick={approve}>
                Approve and make video
              </Button>
              <Button variant="secondary" size="large" disabled={approving} onClick={onReset}>
                Start over
              </Button>
            </div>
            {needsBanner && <p className={styles.note}>Choose a banner to continue.</p>}
            <p className={styles.note}>Credits are reserved now and only taken when your video is ready. If it fails, they are returned.</p>
          </section>
        </Card>
      </div>
    </div>
  )
}
