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

/** The customer's voices. Refreshes every 2 s while any voice is still being made, so a closed dialog loses nothing. */
export const useMyVoices = (enabled: boolean) =>
  useQuery({
    queryKey: myVoicesKey,
    queryFn: listMyVoices,
    enabled,
    refetchInterval: (q) => (q.state.data?.voices.some((v) => v.status === 'cloning') ? 2000 : false),
  })
