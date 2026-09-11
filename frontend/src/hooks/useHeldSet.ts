import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import * as api from '../api'
import { describeError, isAbort, isConflict } from '../api'
import {
  HELD_MAX,
  HELD_SIZE,
  VISIT_GAP_MS,
  contextFor,
  describeHeldAt,
  heldQueueLabel,
  heldTime,
  noteAfterLike,
  unique,
  type HeldWhen,
} from '../lib/held'
import { toast } from '../lib/toast'
import type { Profile, Queue, QueueItem, Track } from '../types'

export interface HeldOffer {
  /** `${profileId}:${madeAt}`: whose set, and which one. */
  key: string
  madeAt: string
  when: HeldWhen | null
  note: string | null
  /** The songs the catalog still has, in the order they were put aside. */
  tracks: Track[]
}

export interface HeldSetControls {
  /** A set the server says was waiting, with its songs looked up; null otherwise. */
  offer: HeldOffer | null
  /** Play was pressed and the server has not answered yet. */
  starting: boolean
  /** Ids kept for another visit, for the queue to leave out. */
  holdBack: readonly string[]
  /** A set put aside in this visit, for the Up next foot. */
  keeping: { count: number; time: string } | null
  /** Bumped when a write is worth acknowledging; `count` is how many songs it put aside. */
  kept: { tick: number; count: number }
  keepAfterLike: (item: QueueItem) => void // never throws
  /** The offer's panel was opened, so the next like may replace the set. */
  markSeen: () => void
  /** The set as a queue to play, or null when there is nothing to play. */
  start: () => Promise<Queue | null>
}

interface HeldSetOptions {
  profile: Profile | null // App's activeProfile
  setProfile: (profile: Profile) => void
  /** What is playing and queued now; a set is composed without those songs. */
  readQueue: () => { current: QueueItem | null; upcoming: QueueItem[] }
}

interface Hydration {
  key: string
  status: 'loading' | 'ready' | 'empty' | 'error'
  tracks: Track[]
}

/**
 * What a like may do to the set on the server: write a new one, replace the waiting one this page
 * showed, hold off because the listener has not seen what is waiting, or look that set up again first.
 */
type Guard = 'write' | 'replace' | 'hold' | 'retry'

const NOTHING_HELD_BACK: readonly string[] = []
/** The server takes at most this many `exclude_ids`. */
const MAX_EXCLUDE = 200

function keyOf(profileId: string, madeAt: string): string {
  return `${profileId}:${madeAt}`
}

/** The ids of what is playing and queued now. */
function queuedIds({ current, upcoming }: { current: QueueItem | null; upcoming: QueueItem[] }): string[] {
  return [current, ...upcoming].flatMap((entry) => (entry ? [entry.track.id] : []))
}

/** The key of the set the server says is waiting for this profile; null when nothing is. */
function waitingKeyOf(profile: Profile | null): string | null {
  const held = profile?.held
  if (!profile || !held?.waiting || !held.made_at || held.track_ids.length === 0) return null
  return keyOf(profile.id, held.made_at)
}

/**
 * The set put aside after a like, and the offer to play it on a later visit.
 *
 * The server decides whether a set is waiting; this hook only decides whether a like may write over
 * it, and a waiting set the listener has not been shown on this page is never replaced from it.
 * Everything is keyed by profile and `made_at`, so a result for another listener or another set is
 * simply not used, and nothing has to be reset when the profile changes.
 */
export function useHeldSet({ profile, setProfile, readQueue }: HeldSetOptions): HeldSetControls {
  const [hydration, setHydration] = useState<Hydration | null>(null)
  const [played, setPlayed] = useState<string | null>(null)
  const [retryTick, setRetryTick] = useState(0)
  const [starting, setStarting] = useState(false)
  // The tick only grows, across profiles too: Player compares it with the last one it saw.
  const [kept, setKept] = useState({ tick: 0, count: 0 })

  const hydrationRef = useRef<Hydration | null>(null)
  const playedRef = useRef<string | null>(null)
  const startingRef = useRef(false)
  // Offers whose panel was opened on this page, and profiles that have put a set aside from it.
  const seenRef = useRef(new Set<string>())
  const firstWriteRef = useRef(new Set<string>())
  // One compose and write at a time, plus the newest like waiting behind it.
  const runningRef = useRef(false)
  const pendingRef = useRef<{ profileId: string; item: QueueItem } | null>(null)
  const profileRef = useRef(profile)
  const profileIdRef = useRef<string | null>(profile?.id ?? null)
  const offerRef = useRef<HeldOffer | null>(null)

  const hydrate = useCallback((next: Hydration) => {
    hydrationRef.current = next
    setHydration(next)
  }, [])

  const held = profile?.held ?? null
  const profileId = profile?.id ?? null
  const waitingKey = waitingKeyOf(profile)
  // The waiting set's ids as one value, so a fresh profile carrying the same set does not look it up again.
  const trackIdsKey = waitingKey && held ? JSON.stringify(held.track_ids) : ''

  let offer: HeldOffer | null = null
  if (
    profile &&
    held?.made_at &&
    waitingKey &&
    played !== waitingKey &&
    hydration?.key === waitingKey &&
    hydration.status === 'ready' &&
    hydration.tracks.length > 0
  ) {
    offer = {
      key: waitingKey,
      madeAt: held.made_at,
      note: held.note,
      tracks: hydration.tracks,
      // active_at, not last_seen_at: a sign-in answer stamps the first and leaves the second days old
      when: describeHeldAt(held.made_at, profile.stats.active_at),
    }
  }

  const heldKey = profileId && held?.made_at ? keyOf(profileId, held.made_at) : null
  const playedHere = heldKey !== null && played === heldKey
  const holdBack = useMemo(
    () => (held && !held.played_at && !playedHere ? held.track_ids : NOTHING_HELD_BACK),
    [held, playedHere],
  )
  const keeping =
    held && !held.waiting && !held.played_at && held.made_at && held.track_ids.length > 0
      ? { count: held.track_ids.length, time: heldTime(held.made_at) }
      : null

  useEffect(() => {
    profileRef.current = profile
    profileIdRef.current = profile?.id ?? null
    offerRef.current = offer
  })

  const quietRefresh = useCallback(
    (pid: string) => {
      // No toast: nobody asked for this read, so a failure has nothing to tell anyone.
      api
        .getProfile(pid)
        .then((fresh) => {
          if (profileIdRef.current === fresh.id) setProfile(fresh)
        })
        .catch(() => undefined)
    },
    [setProfile],
  )

  // Look up the waiting set's songs; the offer only appears once they are known.
  useEffect(() => {
    if (!waitingKey || !trackIdsKey || playedRef.current === waitingKey) return
    const key = waitingKey
    const ids = JSON.parse(trackIdsKey) as string[]
    const controller = new AbortController()
    hydrate({ key, status: 'loading', tracks: [] })
    api.getTracks(ids, controller.signal).then(
      (tracks) => {
        if (!controller.signal.aborted) hydrate({ key, status: tracks.length > 0 ? 'ready' : 'empty', tracks })
      },
      (err: unknown) => {
        if (!controller.signal.aborted && !isAbort(err)) hydrate({ key, status: 'error', tracks: [] })
      },
    )
    return () => controller.abort()
  }, [waitingKey, trackIdsKey, retryTick, hydrate])

  // Any fresh profile that still carries a set whose lookup failed tries the lookup again.
  useEffect(() => {
    const lookup = hydrationRef.current
    if (lookup?.status === 'error' && lookup.key === waitingKeyOf(profile)) setRetryTick((n) => n + 1)
  }, [profile])

  // Back to a tab hidden for as long as a visit's gap: ask the server whether a set is waiting now.
  useEffect(() => {
    let hiddenAt: number | null = null
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') {
        hiddenAt = Date.now()
        return
      }
      const away = hiddenAt === null ? 0 : Date.now() - hiddenAt
      hiddenAt = null
      const pid = profileIdRef.current
      if (pid && away >= VISIT_GAP_MS) quietRefresh(pid)
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => document.removeEventListener('visibilitychange', onVisibility)
  }, [quietRefresh])

  const guardFor = useCallback((current: Profile | null): Guard => {
    const key = waitingKeyOf(current)
    if (!key || playedRef.current === key) return 'write'
    const lookup = hydrationRef.current?.key === key ? hydrationRef.current : null
    if (lookup?.status === 'empty') return 'write' // none of it can play, and the server lets it go too
    if (lookup?.status === 'error') return 'retry'
    if (seenRef.current.has(key)) return 'replace'
    return 'hold'
  }, [])

  const drain = useCallback(async () => {
    runningRef.current = true
    try {
      while (pendingRef.current) {
        const { profileId: pid, item } = pendingRef.current
        pendingRef.current = null
        if (profileIdRef.current !== pid) continue
        try {
          const compose = await api.fetchQueue(pid, {
            size: HELD_SIZE,
            exclude_ids: unique(queuedIds(readQueue())).slice(0, MAX_EXCLUDE),
            for_later: true,
          })
          if (profileIdRef.current !== pid) continue
          // A refill may have queued some of the same songs meanwhile; those play tonight, so they stay out.
          const queuedNow = new Set(queuedIds(readQueue()))
          const items = compose.items.filter((entry) => !queuedNow.has(entry.track.id))
          const ids = unique(items.map((entry) => entry.track.id)).slice(0, HELD_MAX)
          if (ids.length === 0) continue
          // An offer may have arrived while the set was being composed.
          const guard = guardFor(profileRef.current)
          if (guard === 'hold' || guard === 'retry') continue
          const replaces = guard === 'replace' ? (profileRef.current?.held?.made_at ?? null) : null
          const saved = await api.putHeld(pid, {
            track_ids: ids,
            note: noteAfterLike(item.track),
            context: contextFor(item, { ...compose, items }),
            replaces,
          })
          if (profileIdRef.current === pid && saved.id === pid) setProfile(saved)
          if (!firstWriteRef.current.has(pid) || replaces !== null) {
            setKept((prev) => ({ tick: prev.tick + 1, count: ids.length }))
          }
          firstWriteRef.current.add(pid)
        } catch (err) {
          // A 409 means a set is waiting that this page has not heard of. Anything else stays quiet:
          // the set already on the server is still true.
          if (isConflict(err) && profileIdRef.current === pid) quietRefresh(pid)
        }
      }
    } finally {
      runningRef.current = false
    }
  }, [readQueue, guardFor, setProfile, quietRefresh])

  const keepAfterLike = useCallback(
    (item: QueueItem) => {
      const pid = profileIdRef.current
      if (!pid) return
      const guard = guardFor(profileRef.current)
      if (guard === 'hold') return
      if (guard === 'retry') {
        setRetryTick((n) => n + 1)
        return
      }
      pendingRef.current = { profileId: pid, item }
      if (!runningRef.current) void drain()
    },
    [guardFor, drain],
  )

  const markSeen = useCallback(() => {
    const shown = offerRef.current
    if (shown) seenRef.current.add(shown.key)
  }, [])

  const start = useCallback(async (): Promise<Queue | null> => {
    const shown = offerRef.current
    const pid = profileIdRef.current
    if (!shown || !pid || startingRef.current) return null
    startingRef.current = true
    setStarting(true)
    try {
      const queue = await api.playHeld(pid, shown.madeAt)
      if (profileIdRef.current !== pid) return null
      playedRef.current = shown.key
      setPlayed(shown.key)
      if (queue.items.length === 0) {
        toast.info('None of the songs put aside can play now.')
        return null
      }
      return { ...queue, label: heldQueueLabel(shown.when) }
    } catch (err) {
      if (isConflict(err)) {
        toast.info('That set has changed since it was shown.')
        quietRefresh(pid)
      } else {
        toast.error(describeError(err))
      }
      return null
    } finally {
      startingRef.current = false
      setStarting(false)
    }
  }, [quietRefresh])

  return { offer, starting, holdBack, keeping, kept, keepAfterLike, markSeen, start }
}
