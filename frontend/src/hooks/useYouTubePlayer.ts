import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import type { PlayerControls } from '../lib/playback'
import { volumeStore } from '../lib/volume'
import { EMBED_HOSTS, loadYouTubeApi, toPlayerState, UNPLAYABLE_ERROR_CODES, type PlayerState, type YTPlayer } from '../youtube'
import { useVolume } from './useVolume'

export interface YouTubePlayerOptions {
  /** Create the player only once the container is mounted. */
  enabled: boolean
  onEnded?: () => void
  onError?: (code: number) => void
  /** Playback made no progress for STALL_MS while it should have been playing. */
  onStalled?: () => void
}

export interface YouTubePlayerControls extends PlayerControls {
  containerRef: RefObject<HTMLDivElement | null>
  ready: boolean
  loadError: string | null
  volume: number
  muted: boolean
  /** The embed was silenced so it could start on its own; one gesture brings the sound back. */
  autoMuted: boolean
  loadVideo: (videoId: string) => void
}

const POLL_INTERVAL_MS = 500
/** After a load, no playback within this window means the browser refused a noisy start. */
const AUTOPLAY_GRACE_MS = 3500
/** How long the silent retry gets before we give up and ask for a press. */
const MUTED_GRACE_MS = 4000
/** Buffering or "playing" without the clock moving for this long = stuck. */
const STALL_MS = 30000

const PLAYER_VARS = {
  autoplay: 1,
  playsinline: 1,
  rel: 0,
  modestbranding: 1,
} as const

// Browsers only let a page make noise on its own once the listener has touched it. Chrome
// says so directly; elsewhere the first gesture of the visit is remembered here.
let touched = false
if (typeof window !== 'undefined') {
  const remember = () => {
    touched = true
  }
  window.addEventListener('pointerdown', remember, { once: true, capture: true })
  window.addEventListener('keydown', remember, { once: true, capture: true })
}

function mayMakeNoise(): boolean {
  return navigator.userActivation?.hasBeenActive ?? touched
}

export function useYouTubePlayer(options: YouTubePlayerOptions): YouTubePlayerControls {
  const { enabled } = options
  const containerRef = useRef<HTMLDivElement | null>(null)
  const playerRef = useRef<YTPlayer | null>(null)
  const optionsRef = useRef(options)
  const pendingVideoRef = useRef<string | null>(null)
  const playingVideoRef = useRef<string | null>(null)
  // The video a host switch is being made for. Its own ref because the teardown that the switch
  // triggers clears the queued-video slot, which would otherwise take it with it.
  const restartAtRef = useRef<string | null>(null)
  const hostRef = useRef(0)
  const { volume, muted } = useVolume()
  const levelRef = useRef({ volume, muted })
  const stateRef = useRef<PlayerState>('unstarted')
  // Watchdog bookkeeping: when the current video was loaded, and when the clock last advanced.
  const loadedAtRef = useRef<number | null>(null)
  const mutedAtRef = useRef<number | null>(null)
  const autoMutedRef = useRef(false)
  const lastProgressRef = useRef<{ time: number; at: number } | null>(null)
  const stallReportedRef = useRef(false)

  const [ready, setReady] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [state, setState] = useState<PlayerState>('unstarted')
  const [blocked, setBlocked] = useState(false)
  const [autoMuted, setAutoMuted] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  // The first video of this session: the iframe is born pointing at it. An iframe created
  // without one loads youtube.com/embed/, which paints "this video is unavailable" behind
  // everything until a video arrives — so the player waits for a video instead.
  const [seed, setSeed] = useState<string | null>(null)
  // Which of EMBED_HOSTS serves the embed. A refusal moves to the next one once and stays there.
  const [hostIndex, setHostIndex] = useState(0)

  useEffect(() => {
    optionsRef.current = options
    levelRef.current = { volume, muted }
  })

  // Leaving video mode retires the seed, so the next visit is born with its own first video.
  const [seenEnabled, setSeenEnabled] = useState(enabled)
  if (seenEnabled !== enabled) {
    setSeenEnabled(enabled)
    if (!enabled) setSeed(null)
  }

  // Create the player around the first video; tear it down on unmount.
  useEffect(() => {
    if (!enabled || !seed) return
    const container = containerRef.current
    if (!container) return
    // After a host switch the player is rebuilt around whatever was playing, not the first song.
    const startAt = restartAtRef.current ?? pendingVideoRef.current ?? seed
    restartAtRef.current = null

    let cancelled = false
    let player: YTPlayer | null = null

    // The API replaces the target element with an iframe, so give it a
    // throwaway host instead of the React-managed container.
    const host = document.createElement('div')
    host.className = 'yt-host'
    container.appendChild(host)
    loadedAtRef.current = Date.now()

    loadYouTubeApi()
      .then((YT) => {
        if (cancelled) return
        player = new YT.Player(host, {
          width: '100%',
          height: '100%',
          videoId: startAt,
          host: EMBED_HOSTS[hostIndex],
          playerVars: { ...PLAYER_VARS, origin: window.location.origin },
          events: {
            onReady: (event) => {
              if (cancelled) return
              playerRef.current = event.target
              event.target.setVolume(levelRef.current.volume)
              if (levelRef.current.muted || autoMutedRef.current) event.target.mute()
              else event.target.unMute()
              setReady(true)
              // A video queued while the API was still loading replaces the seed.
              const pending = pendingVideoRef.current
              pendingVideoRef.current = null
              playingVideoRef.current = startAt
              loadedAtRef.current = Date.now()
              if (pending && pending !== startAt) {
                playingVideoRef.current = pending
                event.target.loadVideoById(pending)
              } else event.target.playVideo()
            },
            onStateChange: (event) => {
              if (cancelled) return
              const next = toPlayerState(event.data)
              stateRef.current = next
              setState(next)
              if (next === 'playing') {
                loadedAtRef.current = null
                mutedAtRef.current = null
                setBlocked(false)
              }
              if (next === 'ended') optionsRef.current.onEnded?.()
            },
            onError: (event) => {
              if (cancelled) return
              loadedAtRef.current = null
              mutedAtRef.current = null
              setBlocked(false)
              // Before believing the video is at fault, serve the same one from the other domain.
              const again = playingVideoRef.current
              if (UNPLAYABLE_ERROR_CODES.has(event.data) && hostRef.current === 0 && again) {
                hostRef.current = 1
                restartAtRef.current = again
                setHostIndex(1)
                return
              }
              optionsRef.current.onError?.(event.data)
            },
          },
        })
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setLoadError(err instanceof Error ? err.message : 'Could not load the YouTube player')
      })

    return () => {
      cancelled = true
      playerRef.current = null
      setReady(false)
      setState('unstarted')
      setBlocked(false)
      stateRef.current = 'unstarted'
      pendingVideoRef.current = null
      loadedAtRef.current = null
      mutedAtRef.current = null
      try {
        player?.destroy()
      } catch {
        // The iframe may already be gone.
      }
      host.remove()
    }
  }, [enabled, seed, hostIndex])

  /** Give the sound back at the first touch of the page, then keep playing. */
  const unsilence = useCallback(() => {
    if (!autoMutedRef.current) return
    autoMutedRef.current = false
    mutedAtRef.current = null
    setAutoMuted(false)
    const player = playerRef.current
    if (!player) return
    try {
      if (!levelRef.current.muted) player.unMute()
      player.playVideo()
    } catch {
      // Player torn down between renders.
    }
  }, [])

  // Any gesture on the page counts as permission for sound.
  useEffect(() => {
    if (!autoMuted) return
    const handler = () => unsilence()
    window.addEventListener('pointerdown', handler)
    window.addEventListener('keydown', handler)
    return () => {
      window.removeEventListener('pointerdown', handler)
      window.removeEventListener('keydown', handler)
    }
  }, [autoMuted, unsilence])

  // Apply the shared volume/mute level whenever it changes.
  useEffect(() => {
    if (!ready) return
    const player = playerRef.current
    if (!player) return
    try {
      player.setVolume(volume)
      if (muted || autoMutedRef.current) player.mute()
      else player.unMute()
    } catch {
      // Player torn down between renders.
    }
  }, [ready, volume, muted])

  // Poll position/duration while the player is live, and run the three watchdogs.
  useEffect(() => {
    if (!ready) return
    const id = window.setInterval(() => {
      const player = playerRef.current
      if (!player) return
      let time = 0
      let total = 0
      try {
        time = player.getCurrentTime()
        total = player.getDuration()
        setCurrentTime(Number.isFinite(time) ? time : 0)
        setDuration(Number.isFinite(total) ? total : 0)
      } catch {
        // Player torn down between ticks.
        return
      }
      const now = Date.now()
      const current = stateRef.current

      // Loaded a while ago and still silent. If the page was never touched, the browser
      // refused a noisy start: try again without sound — that is always allowed — and let
      // the next gesture turn it back up. If it was touched, sound is not what stopped it.
      const loadedAt = loadedAtRef.current
      if (loadedAt !== null && now - loadedAt > AUTOPLAY_GRACE_MS && current === 'unstarted') {
        loadedAtRef.current = null
        if (mayMakeNoise() || autoMutedRef.current) {
          setBlocked(true)
        } else {
          mutedAtRef.current = now
          autoMutedRef.current = true
          setAutoMuted(true)
          try {
            player.mute()
            player.playVideo()
          } catch {
            // Player torn down between ticks.
          }
        }
      }

      // Even silence did not start it: nothing left but to ask for a press.
      const mutedAt = mutedAtRef.current
      if (mutedAt !== null && now - mutedAt > MUTED_GRACE_MS && current === 'unstarted') {
        mutedAtRef.current = null
        setBlocked(true)
      }

      // Stall: the clock has not moved for a long time while we should be hearing music.
      if (current === 'playing' || current === 'buffering') {
        const last = lastProgressRef.current
        if (!last || Math.abs(time - last.time) > 0.25) {
          lastProgressRef.current = { time, at: now }
          stallReportedRef.current = false
        } else if (now - last.at > STALL_MS && !stallReportedRef.current) {
          stallReportedRef.current = true
          optionsRef.current.onStalled?.()
        }
      } else {
        lastProgressRef.current = null
      }
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [ready])

  const loadVideo = useCallback((videoId: string) => {
    setCurrentTime(0)
    setDuration(0)
    setBlocked(false)
    lastProgressRef.current = null
    stallReportedRef.current = false
    const player = playerRef.current
    if (player) {
      loadedAtRef.current = Date.now()
      mutedAtRef.current = null
      playingVideoRef.current = videoId
      player.loadVideoById(videoId)
      return
    }
    // No player yet: this video becomes the one the iframe is born with.
    pendingVideoRef.current = videoId
    setSeed((prev) => prev ?? videoId)
  }, [])

  const play = useCallback(() => {
    unsilence()
    playerRef.current?.playVideo()
  }, [unsilence])

  const pause = useCallback(() => {
    playerRef.current?.pauseVideo()
  }, [])

  const toggle = useCallback(() => {
    const player = playerRef.current
    if (!player) return
    const code = player.getPlayerState()
    if (code === 1 || code === 3) player.pauseVideo()
    else {
      unsilence()
      player.playVideo()
    }
  }, [unsilence])

  const stop = useCallback(() => {
    pendingVideoRef.current = null
    loadedAtRef.current = null
    mutedAtRef.current = null
    setBlocked(false)
    playerRef.current?.stopVideo()
    setCurrentTime(0)
    setDuration(0)
  }, [])

  const seekTo = useCallback((seconds: number) => {
    const player = playerRef.current
    if (!player) return
    player.seekTo(Math.max(0, seconds), true)
    setCurrentTime(Math.max(0, seconds))
  }, [])

  const setVolume = useCallback((value: number) => volumeStore.set(value), [])
  const adjustVolume = useCallback((delta: number) => volumeStore.adjust(delta), [])
  const mute = useCallback(() => volumeStore.mute(), [])
  const unmute = useCallback(() => volumeStore.unmute(), [])
  const toggleMute = useCallback(() => volumeStore.toggleMute(), [])

  return {
    containerRef,
    ready,
    loadError,
    state,
    blocked,
    autoMuted,
    currentTime,
    duration,
    volume,
    muted,
    loadVideo,
    play,
    pause,
    toggle,
    stop,
    seekTo,
    setVolume,
    adjustVolume,
    mute,
    unmute,
    toggleMute,
  }
}
