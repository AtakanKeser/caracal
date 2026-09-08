import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import type { PlayerControls } from '../lib/playback'
import { volumeStore } from '../lib/volume'
import { loadYouTubeApi, toPlayerState, type PlayerState, type YTPlayer } from '../youtube'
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
  loadVideo: (videoId: string) => void
}

const POLL_INTERVAL_MS = 500
/** After a load, no playback within this window means autoplay was blocked. */
const AUTOPLAY_GRACE_MS = 4000
/** Buffering or "playing" without the clock moving for this long = stuck. */
const STALL_MS = 30000

const PLAYER_VARS = {
  autoplay: 1,
  playsinline: 1,
  rel: 0,
  modestbranding: 1,
} as const

export function useYouTubePlayer(options: YouTubePlayerOptions): YouTubePlayerControls {
  const { enabled } = options
  const containerRef = useRef<HTMLDivElement | null>(null)
  const playerRef = useRef<YTPlayer | null>(null)
  const optionsRef = useRef(options)
  const pendingVideoRef = useRef<string | null>(null)
  const { volume, muted } = useVolume()
  const levelRef = useRef({ volume, muted })
  const stateRef = useRef<PlayerState>('unstarted')
  // Watchdog bookkeeping: when the current video was loaded, and when the clock last advanced.
  const loadedAtRef = useRef<number | null>(null)
  const lastProgressRef = useRef<{ time: number; at: number } | null>(null)
  const stallReportedRef = useRef(false)

  const [ready, setReady] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [state, setState] = useState<PlayerState>('unstarted')
  const [blocked, setBlocked] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)

  useEffect(() => {
    optionsRef.current = options
    levelRef.current = { volume, muted }
  })

  // Create the player once the container exists; tear it down on unmount.
  useEffect(() => {
    if (!enabled) return
    const container = containerRef.current
    if (!container) return

    let cancelled = false
    let player: YTPlayer | null = null

    // The API replaces the target element with an iframe, so give it a
    // throwaway host instead of the React-managed container.
    const host = document.createElement('div')
    host.className = 'yt-host'
    container.appendChild(host)

    loadYouTubeApi()
      .then((YT) => {
        if (cancelled) return
        player = new YT.Player(host, {
          width: '100%',
          height: '100%',
          playerVars: { ...PLAYER_VARS, origin: window.location.origin },
          events: {
            onReady: (event) => {
              if (cancelled) return
              playerRef.current = event.target
              event.target.setVolume(levelRef.current.volume)
              if (levelRef.current.muted) event.target.mute()
              else event.target.unMute()
              setReady(true)
              const pending = pendingVideoRef.current
              if (pending) {
                pendingVideoRef.current = null
                loadedAtRef.current = Date.now()
                event.target.loadVideoById(pending)
              }
            },
            onStateChange: (event) => {
              if (cancelled) return
              const next = toPlayerState(event.data)
              stateRef.current = next
              setState(next)
              if (next === 'playing') {
                loadedAtRef.current = null
                setBlocked(false)
              }
              if (next === 'ended') optionsRef.current.onEnded?.()
            },
            onError: (event) => {
              if (cancelled) return
              loadedAtRef.current = null
              setBlocked(false)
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
      try {
        player?.destroy()
      } catch {
        // The iframe may already be gone.
      }
      host.remove()
    }
  }, [enabled])

  // Apply the shared volume/mute level whenever it changes.
  useEffect(() => {
    if (!ready) return
    const player = playerRef.current
    if (!player) return
    try {
      player.setVolume(volume)
      if (muted) player.mute()
      else player.unMute()
    } catch {
      // Player torn down between renders.
    }
  }, [ready, volume, muted])

  // Poll position/duration while the player is live, and run the two watchdogs.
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

      // Autoplay blocked: loaded a while ago and still not playing, buffering, paused or ended.
      const loadedAt = loadedAtRef.current
      if (loadedAt !== null && now - loadedAt > AUTOPLAY_GRACE_MS && current === 'unstarted') {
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
      player.loadVideoById(videoId)
    } else {
      pendingVideoRef.current = videoId
    }
  }, [])

  const play = useCallback(() => {
    playerRef.current?.playVideo()
  }, [])

  const pause = useCallback(() => {
    playerRef.current?.pauseVideo()
  }, [])

  const toggle = useCallback(() => {
    const player = playerRef.current
    if (!player) return
    const code = player.getPlayerState()
    if (code === 1 || code === 3) player.pauseVideo()
    else player.playVideo()
  }, [])

  const stop = useCallback(() => {
    pendingVideoRef.current = null
    loadedAtRef.current = null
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
