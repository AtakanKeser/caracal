import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { describeError, isNotFound } from '../api'
import { toast } from '../lib/toast'
import type { FeedbackKind, Filter, Queue, QueueItem, Video } from '../types'

export interface QueueMeta {
  label: string
  filters: Filter[]
  relaxed: boolean
  pool_size: number
  cold_start: boolean
}

interface QueueState {
  current: QueueItem | null
  upcoming: QueueItem[]
  meta: QueueMeta | null
  /** Resolved video for `current`; null while resolving or when nothing is queued. */
  video: Video | null
  loaded: boolean
  loading: boolean
  likedCurrent: boolean
}

export interface QueueControls {
  current: QueueItem | null
  upcoming: QueueItem[]
  meta: QueueMeta | null
  video: Video | null
  loaded: boolean
  loading: boolean
  likedCurrent: boolean
  /** Manual skip: records `skip` feedback (with how far the listener got, 0..1) and advances. */
  next: (progress?: number) => void
  /** Natural end of playback: records `complete` and advances. */
  onEnded: () => void
  like: () => void
  /** Records `dislike` and advances. */
  dislike: () => void
  /** Jump to an upcoming item (index into `upcoming`); the current track counts as skipped. */
  jumpTo: (index: number, progress?: number) => void
  /** Replace the whole queue (after a chat command). */
  replaceQueue: (queue: Queue) => void
  /** Fetch a brand-new queue from the backend. */
  reload: () => Promise<void>
  /** The embed refused the current video: ask for an alternative or advance. */
  reportUnplayable: () => Promise<void>
  /** Call when the player actually starts playing; logs the play once per video. */
  onPlaybackStarted: () => void
}

const QUEUE_SIZE = 8
const REFILL_THRESHOLD = 2
const MAX_UNPLAYABLE_ATTEMPTS = 3

const EMPTY: QueueState = {
  current: null,
  upcoming: [],
  meta: null,
  video: null,
  loaded: false,
  loading: false,
  likedCurrent: false,
}

function metaOf(queue: Queue): QueueMeta {
  return {
    label: queue.label,
    filters: queue.filters,
    relaxed: queue.relaxed,
    pool_size: queue.pool_size,
    cold_start: queue.cold_start,
  }
}

function noVideoMessage(item: QueueItem): string {
  return `No playable video for ${item.track.name}, skipping`
}

export function useQueue(profileId: string | null): QueueControls {
  const [qs, setQs] = useState<QueueState>(EMPTY)
  const qsRef = useRef<QueueState>(EMPTY)

  // Track id → resolved video (null when the backend has none). Rejections are not cached.
  const videoCache = useRef(new Map<string, Promise<Video | null>>())
  // Bumped whenever the queue is replaced so stale async results are ignored.
  const generation = useRef(0)
  const refilling = useRef(false)
  const exhausted = useRef(false)
  const unplayableAttempts = useRef(0)
  const lastLoggedPlay = useRef<string | null>(null)

  const update = useCallback((fn: (prev: QueueState) => QueueState) => {
    const next = fn(qsRef.current)
    qsRef.current = next
    setQs(next)
  }, [])

  const resolveVideo = useCallback((trackId: string): Promise<Video | null> => {
    const cache = videoCache.current
    const cached = cache.get(trackId)
    if (cached) return cached
    const promise = api.getVideo(trackId).then(
      (video) => video,
      (err: unknown) => {
        if (isNotFound(err)) return null
        cache.delete(trackId)
        throw err
      },
    )
    cache.set(trackId, promise)
    return promise
  }, [])

  const recordFeedback = useCallback(
    (item: QueueItem, kind: FeedbackKind, progress?: number) => {
      if (!profileId) return
      api.sendFeedback(profileId, item.track.id, kind, progress).catch((err: unknown) => {
        toast.error(describeError(err))
      })
    },
    [profileId],
  )

  const applyQueue = useCallback(
    (queue: Queue) => {
      generation.current += 1
      exhausted.current = queue.items.length === 0
      update((prev) => ({
        ...prev,
        current: queue.items[0] ?? null,
        upcoming: queue.items.slice(1),
        meta: metaOf(queue),
        video: null,
        loaded: true,
        loading: false,
        likedCurrent: false,
      }))
    },
    [update],
  )

  const advance = useCallback(
    (feedback: FeedbackKind | null, progress?: number) => {
      const state = qsRef.current
      if (state.current && feedback) recordFeedback(state.current, feedback, progress)
      const next: QueueItem | undefined = state.upcoming[0]
      update((prev) => ({
        ...prev,
        current: next ?? null,
        upcoming: prev.upcoming.slice(1),
        video: null,
        likedCurrent: false,
      }))
    },
    [recordFeedback, update],
  )

  const reload = useCallback(async () => {
    if (!profileId) return
    const gen = (generation.current += 1)
    update((prev) => ({ ...prev, loading: true }))
    try {
      const queue = await api.fetchQueue(profileId, { size: QUEUE_SIZE })
      if (gen !== generation.current) return
      applyQueue(queue)
    } catch (err) {
      if (gen !== generation.current) return
      toast.error(describeError(err))
      update((prev) => ({ ...prev, loading: false, loaded: true }))
    }
  }, [profileId, applyQueue, update])

  const refill = useCallback(async () => {
    if (!profileId || refilling.current || exhausted.current) return
    refilling.current = true
    const gen = generation.current
    const state = qsRef.current
    const excludeIds = [state.current, ...state.upcoming].flatMap((item) => (item ? [item.track.id] : []))
    try {
      const queue = await api.fetchQueue(profileId, { size: QUEUE_SIZE, exclude_ids: excludeIds })
      if (gen !== generation.current) return
      update((prev) => {
        const known = new Set<string>(prev.upcoming.map((item) => item.track.id))
        if (prev.current) known.add(prev.current.track.id)
        const fresh = queue.items.filter((item) => !known.has(item.track.id))
        if (fresh.length === 0) {
          exhausted.current = true
          return { ...prev, meta: metaOf(queue) }
        }
        if (!prev.current) {
          return {
            ...prev,
            current: fresh[0] ?? null,
            upcoming: [...prev.upcoming, ...fresh.slice(1)],
            meta: metaOf(queue),
            video: null,
            likedCurrent: false,
          }
        }
        return { ...prev, upcoming: [...prev.upcoming, ...fresh], meta: metaOf(queue) }
      })
    } catch (err) {
      if (gen === generation.current) toast.error(describeError(err))
    } finally {
      refilling.current = false
    }
  }, [profileId, update])

  // Initial load; any in-flight work is invalidated when the profile changes.
  useEffect(() => {
    if (!profileId) return
    void reload()
    return () => {
      generation.current += 1
    }
  }, [profileId, reload])

  // Resolve the video for the current item; skip items with no playable video.
  const currentItem = qs.current
  useEffect(() => {
    if (!currentItem) return
    let cancelled = false
    lastLoggedPlay.current = null
    unplayableAttempts.current = 0

    resolveVideo(currentItem.track.id)
      .then((video) => {
        if (cancelled) return
        if (video) {
          update((prev) => ({ ...prev, video }))
        } else {
          toast.info(noVideoMessage(currentItem))
          advance(null)
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return
        toast.error(describeError(err))
        advance(null)
      })

    return () => {
      cancelled = true
    }
  }, [currentItem, resolveVideo, update, advance])

  // Prefetch the next item's video so transitions are instant.
  const nextTrackId = qs.upcoming[0]?.track.id
  useEffect(() => {
    if (!nextTrackId) return
    resolveVideo(nextTrackId).catch(() => undefined)
  }, [nextTrackId, resolveVideo])

  // Refill when the local queue is running low.
  const upcomingCount = qs.upcoming.length
  useEffect(() => {
    if (!qs.loaded || !profileId) return
    if (upcomingCount <= REFILL_THRESHOLD) void refill()
  }, [qs.loaded, upcomingCount, profileId, refill])

  const next = useCallback((progress?: number) => advance('skip', progress), [advance])
  const onEnded = useCallback(() => advance('complete'), [advance])

  const like = useCallback(() => {
    const item = qsRef.current.current
    if (!item || !profileId) return
    update((prev) => ({ ...prev, likedCurrent: true }))
    api.sendFeedback(profileId, item.track.id, 'like').catch((err: unknown) => {
      toast.error(describeError(err))
      update((prev) => (prev.current === item ? { ...prev, likedCurrent: false } : prev))
    })
  }, [profileId, update])

  const dislike = useCallback(() => {
    if (!qsRef.current.current) return
    advance('dislike')
  }, [advance])

  const jumpTo = useCallback(
    (index: number, progress?: number) => {
      const state = qsRef.current
      const target = state.upcoming[index]
      if (!target) return
      if (state.current) recordFeedback(state.current, 'skip', progress)
      update((prev) => ({
        ...prev,
        current: target,
        upcoming: prev.upcoming.slice(index + 1),
        video: null,
        likedCurrent: false,
      }))
    },
    [recordFeedback, update],
  )

  const replaceQueue = useCallback(
    (queue: Queue) => {
      applyQueue(queue)
    },
    [applyQueue],
  )

  const reportUnplayable = useCallback(async () => {
    const state = qsRef.current
    const item = state.current
    const video = state.video
    if (!item || !video) return

    if (unplayableAttempts.current >= MAX_UNPLAYABLE_ATTEMPTS) {
      toast.info(noVideoMessage(item))
      advance(null)
      return
    }
    unplayableAttempts.current += 1

    try {
      const alternative = await api.reportUnplayable(item.track.id, video.video_id)
      if (qsRef.current.current !== item) return
      videoCache.current.set(item.track.id, Promise.resolve(alternative))
      lastLoggedPlay.current = null
      update((prev) => ({ ...prev, video: alternative }))
    } catch (err) {
      if (qsRef.current.current !== item) return
      if (isNotFound(err)) toast.info(noVideoMessage(item))
      else toast.error(describeError(err))
      advance(null)
    }
  }, [advance, update])

  const onPlaybackStarted = useCallback(() => {
    const state = qsRef.current
    const item = state.current
    const video = state.video
    if (!item || !video || !profileId) return
    const key = `${item.track.id}:${video.video_id}`
    if (lastLoggedPlay.current === key) return
    lastLoggedPlay.current = key
    api.logPlay(profileId, item.track.id, video.video_id).catch((err: unknown) => {
      toast.error(describeError(err))
    })
  }, [profileId])

  // Without a profile there is nothing to show, whatever the last state was.
  const visible = profileId ? qs : EMPTY

  return {
    current: visible.current,
    upcoming: visible.upcoming,
    meta: visible.meta,
    video: visible.video,
    loaded: visible.loaded,
    loading: visible.loading,
    likedCurrent: visible.likedCurrent,
    next,
    onEnded,
    like,
    dislike,
    jumpTo,
    replaceQueue,
    reload,
    reportUnplayable,
    onPlaybackStarted,
  }
}
