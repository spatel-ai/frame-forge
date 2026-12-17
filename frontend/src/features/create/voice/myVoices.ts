import { useQuery } from '@tanstack/react-query'
import { listMyVoices, myVoicesKey, type MyVoice, type MyVoiceStatus } from '../../../api/client'

/** Plain words for each status. A voice that is not `ready` cannot be chosen. */
export const STATUS_LABEL: Record<MyVoiceStatus, string> = {
  ready: 'Ready',
  cloning: 'Being made',
  failed: 'Could not be made',
  needs_review: 'Being checked',
}

export const isReady = (v: MyVoice) => v.status === 'ready'

/**
 * How often to refresh the list: every 2 s while a voice is being made, so a closed dialog loses
 * nothing; every 30 s while one is being checked, because the server's reconciler (every 30 s)
 * may still make it ready; otherwise not at all.
 */
export const myVoicesRefetchInterval = (voices: MyVoice[] | undefined): number | false => {
  if (voices?.some((v) => v.status === 'cloning')) return 2000
  if (voices?.some((v) => v.status === 'needs_review')) return 30000
  return false
}

/** The customer's voices, refreshed as `myVoicesRefetchInterval` says. */
export const useMyVoices = (enabled: boolean) =>
  useQuery({
    queryKey: myVoicesKey,
    queryFn: listMyVoices,
    enabled,
    refetchInterval: (q) => myVoicesRefetchInterval(q.state.data?.voices),
  })
