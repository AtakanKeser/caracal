import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { describeError, isNotFound } from '../api'
import { unique } from '../lib/held'
import type { Media, MediaKind } from '../lib/playback'
import { toast } from '../lib/toast'
import type { FeedbackKind, FeedbackSource, Filter, Preview, Queue, QueueItem, Video } from '../types'

export interface QueueMeta {
  label: string
  filters: Filter[]
  relaxed: boolean
  dropped: string[]
  pool_size: number
  cold_start: boolean
}

export interface QueueOptions {
  /** Which media to resolve for the current item (follows the playback mode). */
  mediaKind: MediaKind
  /** iTunes storefront for previews (ISO 3166-1 alpha-2, lower case). */
  country: string
  /** Which sound source carries the current item; reported as feedback `source`. */
  sourceFor: (media: Media | null) => FeedbackSource
  /** Ids kept for another visit: never queued in this one. */
  holdBack?: readonly string[]
  /** Called once the server has accepted a like. */
  onLiked?: (item: QueueItem) => void
  /**
   * How much of the current song has actually been heard, and how long the thing playing is. Read
   * when a play ends, because a play row on its own only ever said that something started.
   */
  readPlayback: () => { listenedMs: number; durationMs: number | null }
  /** Begin the count again, for the play about to start. */
  resetPlayback: () => void
}

interface QueueState {
  current: QueueItem | null
  upcoming: QueueItem[]
  meta: QueueMeta | null
  /** Resolved media for `current`; null while resolving or when nothing is queued. */
  media: Media | null
  loaded: boolean
  loading: boolean
  likedCurrent: boolean
}

export interface QueueControls {
  current: QueueItem | null
  upcoming: QueueItem[]
  meta: QueueMeta | null
  /** Media for the current item in the requested kind; null while it resolves. */
  media: Media | null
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
  /** The embed refused the current video: ask for an alternative, or advance. */
  reportUnplayable: () => Promise<void>
  /** The current item cannot be played (clip failed, song missing): toast and advance without feedback. */
  skipUnplayable: (reason?: string) => void
  /** Call when the player actually starts playing; logs the play once per media. */
  onPlaybackStarted: () => void
}

const QUEUE_SIZE = 8
const REFILL_THRESHOLD = 2
const MAX_UNPLAYABLE_ATTEMPTS = 3
/**
 * Songs in a row whose clip will not play before the queue stops walking forward. One dead clip is
 * worth skipping past; a run of them means something is wrong with the source rather than with the
 * songs, and marching through the whole queue announcing each one is worse than stopping to say so.
 */
const MAX_SKIPS_IN_A_ROW = 3
/** The server takes at most this many `exclude_ids`. */
const MAX_EXCLUDE = 200

const EMPTY: QueueState = {
  current: null,
  upcoming: [],
  meta: null,
  media: null,
  loaded: false,
  loading: false,
  likedCurrent: false,
}

function metaOf(queue: Queue): QueueMeta {
  return {
    label: queue.label,
    filters: queue.filters,
    relaxed: queue.relaxed,
    dropped: queue.dropped ?? [],
    pool_size: queue.pool_size,
    cold_start: queue.cold_start,
  }
}

function noMediaMessage(item: QueueItem, kind: MediaKind): string {
  return kind === 'video'
    ? `No playable video for ${item.track.name}, skipping`
    : `No preview for ${item.track.name}, skipping`
}

function previewKey(trackId: string, country: string): string {
  return `${trackId}:${country}`
}

export function useQueue(profileId: string | null, options: QueueOptions): QueueControls {
  const { mediaKind, country } = options
  const [qs, setQs] = useState<QueueState>(EMPTY)
  const qsRef = useRef<QueueState>(EMPTY)
  const optionsRef = useRef(options)

  // Track id → resolved video (null when the backend has none). Rejections are not cached.
  const videoCache = useRef(new Map<string, Promise<Video | null>>())
  // Track id + storefront → resolved preview (null when nothing matched).
  const previewCache = useRef(new Map<string, Promise<Preview | null>>())
  // Bumped whenever the queue is replaced so stale async results are ignored.
  const generation = useRef(0)
  const refilling = useRef(false)
  const exhausted = useRef(false)
  const unplayableAttempts = useRef(0)
  const skipsInARow = useRef(0)
  const lastLoggedPlay = useRef<string | null>(null)
  // The play the listened time is being counted for. The row id is held as a promise because the
  // listener can skip before the server has answered, and the time heard is owed to that play even so.
  const playRef = useRef<{ row: Promise<number | null>; source: FeedbackSource } | null>(null)

  useEffect(() => {
    optionsRef.current = options
  })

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

  const resolvePreview = useCallback((trackId: string, storefront: string): Promise<Preview | null> => {
    const cache = previewCache.current
    const key = previewKey(trackId, storefront)
    const cached = cache.get(key)
    if (cached) return cached
    const promise = api.getPreview(trackId, storefront).then(
      (preview) => preview,
      (err: unknown) => {
        if (isNotFound(err)) return null
        cache.delete(key)
        throw err
      },
    )
    cache.set(key, promise)
    return promise
  }, [])

  const resolveMedia = useCallback(
    (trackId: string, kind: MediaKind, storefront: string): Promise<Media | null> => {
      if (kind === 'video') {
        return resolveVideo(trackId).then((video) => (video ? { kind: 'video', video } : null))
      }
      return resolvePreview(trackId, storefront).then((preview) => (preview ? { kind: 'preview', preview } : null))
    },
    [resolveVideo, resolvePreview],
  )

  const recordFeedback = useCallback(
    (item: QueueItem, kind: FeedbackKind, progress?: number) => {
      if (!profileId) return
      const source = optionsRef.current.sourceFor(qsRef.current.media)
      const options = { source, progress, recommendationId: item.recommendation_id }
      api.sendFeedback(profileId, item.track.id, kind, options).catch((err: unknown) => {
        toast.error(describeError(err))
      })
    },
    [profileId],
  )

  /**
   * Send how much of the current play was heard. `'done'` closes the count for that play; `'leaving'`
   * is the tab closing and leaves it running, because the page may still come back — the server keeps
   * the largest report, so the two never contradict each other.
   *
   * Failures stay quiet: nobody asked for this request, so a toast would be about our bookkeeping.
   */
  const reportListened = useCallback(
    (mode: 'done' | 'leaving') => {
      const pending = playRef.current
      const { listenedMs, durationMs } = optionsRef.current.readPlayback()
      if (mode === 'done') {
        playRef.current = null
        optionsRef.current.resetPlayback()
      }
      if (!profileId || !pending || listenedMs <= 0) return
      const body = { listened_ms: Math.round(listenedMs), duration_ms: durationMs, source: pending.source }
      void pending.row.then((playId) => {
        if (playId === null) return
        api.reportListened(profileId, playId, body, mode === 'leaving').catch(() => undefined)
      })
    },
    [profileId],
  )

  const applyQueue = useCallback(
    (queue: Queue) => {
      reportListened('done') // a request answered mid-song still leaves that song half heard
      generation.current += 1
      exhausted.current = queue.items.length === 0
      update((prev) => ({
        ...prev,
        current: queue.items[0] ?? null,
        upcoming: queue.items.slice(1),
        meta: metaOf(queue),
        media: null,
        loaded: true,
        loading: false,
        likedCurrent: false,
      }))
    },
    [reportListened, update],
  )

  const advance = useCallback(
    (feedback: FeedbackKind | null, progress?: number) => {
      const state = qsRef.current
      if (state.current && feedback) recordFeedback(state.current, feedback, progress)
      reportListened('done')
      const next: QueueItem | undefined = state.upcoming[0]
      update((prev) => ({
        ...prev,
        current: next ?? null,
        upcoming: prev.upcoming.slice(1),
        media: null,
        likedCurrent: false,
      }))
    },
    [recordFeedback, reportListened, update],
  )

  const reload = useCallback(async () => {
    if (!profileId) return
    const gen = (generation.current += 1)
    update((prev) => ({ ...prev, loading: true }))
    try {
      const held = unique(optionsRef.current.holdBack ?? []).slice(0, MAX_EXCLUDE)
      const queue = await api.fetchQueue(
        profileId,
        held.length ? { size: QUEUE_SIZE, exclude_ids: held } : { size: QUEUE_SIZE },
      )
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
      const queue = await api.fetchQueue(profileId, {
        size: QUEUE_SIZE,
        exclude_ids: unique([...excludeIds, ...(optionsRef.current.holdBack ?? [])]).slice(0, MAX_EXCLUDE),
      })
      if (gen !== generation.current) return
      update((prev) => {
        const known = new Set<string>(prev.upcoming.map((item) => item.track.id))
        if (prev.current) known.add(prev.current.track.id)
        const unseen = queue.items.filter((item) => !known.has(item.track.id))
        // A set put aside while this was on its way keeps its songs for the next visit, unless nothing else came.
        const heldBack = new Set(optionsRef.current.holdBack ?? [])
        const kept = unseen.filter((item) => !heldBack.has(item.track.id))
        const fresh = kept.length > 0 ? kept : unseen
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
            media: null,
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

  // Resolve the media for the current item in the requested kind; skip items that have none.
  // Switching kinds (mode) re-resolves the same item; the stale media is hidden meanwhile.
  const currentItem = qs.current
  useEffect(() => {
    if (!currentItem) return
    let cancelled = false
    lastLoggedPlay.current = null
    unplayableAttempts.current = 0

    resolveMedia(currentItem.track.id, mediaKind, country)
      .then((media) => {
        if (cancelled) return
        if (media) {
          update((prev) => ({ ...prev, media }))
        } else {
          toast.info(noMediaMessage(currentItem, mediaKind))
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
  }, [currentItem, mediaKind, country, resolveMedia, update, advance])

  // Prefetch the next item's media so transitions are instant.
  const nextTrackId = qs.upcoming[0]?.track.id
  useEffect(() => {
    if (!nextTrackId) return
    resolveMedia(nextTrackId, mediaKind, country).catch(() => undefined)
  }, [nextTrackId, mediaKind, country, resolveMedia])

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
    const source = optionsRef.current.sourceFor(qsRef.current.media)
    // Two callbacks rather than then + catch, so nothing onLiked does can take the heart back.
    api.sendFeedback(profileId, item.track.id, 'like', { source }).then(
      () => optionsRef.current.onLiked?.(item),
      (err: unknown) => {
        toast.error(describeError(err))
        update((prev) => (prev.current === item ? { ...prev, likedCurrent: false } : prev))
      },
    )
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
      reportListened('done')
      update((prev) => ({
        ...prev,
        current: target,
        upcoming: prev.upcoming.slice(index + 1),
        media: null,
        likedCurrent: false,
      }))
    },
    [recordFeedback, reportListened, update],
  )

  const replaceQueue = useCallback(
    (queue: Queue) => {
      applyQueue(queue)
    },
    [applyQueue],
  )

  const skipUnplayable = useCallback(
    (reason?: string) => {
      const state = qsRef.current
      const item = state.current
      if (!item) return
      const media = state.media
      // There is no alternative clip to ask for: forget it and move on.
      if (media?.kind === 'preview') previewCache.current.delete(previewKey(item.track.id, media.preview.country))
      skipsInARow.current += 1
      if (skipsInARow.current >= MAX_SKIPS_IN_A_ROW) {
        skipsInARow.current = 0
        toast.error('Nothing here will play right now. Press play to try again.')
        return
      }
      toast.info(reason ? `${reason} — skipping ${item.track.name}` : noMediaMessage(item, mediaKind))
      advance(null)
    },
    [advance, mediaKind],
  )

  const reportUnplayable = useCallback(async () => {
    const state = qsRef.current
    const item = state.current
    const media = state.media
    if (!item || !media) return

    if (media.kind === 'preview') {
      skipUnplayable()
      return
    }

    if (unplayableAttempts.current >= MAX_UNPLAYABLE_ATTEMPTS) {
      toast.info(noMediaMessage(item, 'video'))
      advance(null)
      return
    }
    unplayableAttempts.current += 1

    try {
      const alternative = await api.reportUnplayable(item.track.id, media.video.video_id)
      if (qsRef.current.current !== item) return
      videoCache.current.set(item.track.id, Promise.resolve(alternative))
      lastLoggedPlay.current = null
      update((prev) => ({ ...prev, media: { kind: 'video', video: alternative } }))
    } catch (err) {
      if (qsRef.current.current !== item) return
      if (isNotFound(err)) toast.info(noMediaMessage(item, 'video'))
      else toast.error(describeError(err))
      advance(null)
    }
  }, [advance, update, skipUnplayable])

  const onPlaybackStarted = useCallback(() => {
    const state = qsRef.current
    const item = state.current
    const media = state.media
    // Something played, so whatever went wrong before was about those songs, not about the source.
    skipsInARow.current = 0
    if (!item || !media || !profileId) return
    const videoId = media.kind === 'video' ? media.video.video_id : undefined
    const key = `${item.track.id}:${videoId ?? media.kind}`
    if (lastLoggedPlay.current === key) return
    // Changing source mid-song starts a second play; what was heard so far belongs to the first.
    reportListened('done')
    lastLoggedPlay.current = key
    const source = optionsRef.current.sourceFor(media)
    const row = api.logPlay(profileId, item.track.id, videoId, source).then(
      (response) => response.play_id ?? null,
      (err: unknown) => {
        toast.error(describeError(err))
        return null
      },
    )
    playRef.current = { row, source }
  }, [profileId, reportListened])

  // The last song of a visit ends because the listener leaves, so without this the one song they
  // were really listening to is the one song with no listened time.
  useEffect(() => {
    const onLeave = () => reportListened('leaving')
    window.addEventListener('pagehide', onLeave)
    return () => {
      window.removeEventListener('pagehide', onLeave)
      reportListened('done')
    }
  }, [reportListened])

  // Without a profile there is nothing to show, whatever the last state was.
  const visible = profileId ? qs : EMPTY
  // Media resolved for another kind (before a mode switch) is not the current item's media.
  const media = visible.media && visible.media.kind === mediaKind ? visible.media : null

  return {
    current: visible.current,
    upcoming: visible.upcoming,
    meta: visible.meta,
    media,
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
    skipUnplayable,
    onPlaybackStarted,
  }
}
