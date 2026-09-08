import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'
import { loadYouTubeApi, toPlayerState, type PlayerState, type YTPlayer } from '../youtube'

export interface YouTubePlayerOptions {
  /** Create the player only once the container is mounted. */
  enabled: boolean
  onEnded?: () => void
  onError?: (code: number) => void
}

export interface YouTubePlayerControls {
  containerRef: RefObject<HTMLDivElement | null>
  ready: boolean
  loadError: string | null
  state: PlayerState
  currentTime: number
  duration: number
  volume: number
  muted: boolean
  loadVideo: (videoId: string) => void
  play: () => void
  pause: () => void
  toggle: () => void
  stop: () => void
  seekTo: (seconds: number) => void
  setVolume: (volume: number) => void
  adjustVolume: (delta: number) => void
  mute: () => void
  unmute: () => void
  toggleMute: () => void
}

const POLL_INTERVAL_MS = 500
const DEFAULT_VOLUME = 80

const PLAYER_VARS = {
  autoplay: 1,
  playsinline: 1,
  rel: 0,
  modestbranding: 1,
} as const

function clampVolume(value: number): number {
  return Math.max(0, Math.min(100, Math.round(value)))
}

export function useYouTubePlayer(options: YouTubePlayerOptions): YouTubePlayerControls {
  const { enabled } = options
  const containerRef = useRef<HTMLDivElement | null>(null)
  const playerRef = useRef<YTPlayer | null>(null)
  const optionsRef = useRef(options)
  const pendingVideoRef = useRef<string | null>(null)
  const volumeRef = useRef(DEFAULT_VOLUME)

  const [ready, setReady] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [state, setState] = useState<PlayerState>('unstarted')
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)
  const [volume, setVolumeState] = useState(DEFAULT_VOLUME)
  const [muted, setMuted] = useState(false)

  useEffect(() => {
    optionsRef.current = options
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
              event.target.setVolume(volumeRef.current)
              setReady(true)
              const pending = pendingVideoRef.current
              if (pending) {
                pendingVideoRef.current = null
                event.target.loadVideoById(pending)
              }
            },
            onStateChange: (event) => {
              if (cancelled) return
              const next = toPlayerState(event.data)
              setState(next)
              if (next === 'ended') optionsRef.current.onEnded?.()
            },
            onError: (event) => {
              if (cancelled) return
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
      try {
        player?.destroy()
      } catch {
        // The iframe may already be gone.
      }
      host.remove()
    }
  }, [enabled])

  // Poll position/duration/mute while the player is live.
  useEffect(() => {
    if (!ready) return
    const id = window.setInterval(() => {
      const player = playerRef.current
      if (!player) return
      try {
        const time = player.getCurrentTime()
        const total = player.getDuration()
        setCurrentTime(Number.isFinite(time) ? time : 0)
        setDuration(Number.isFinite(total) ? total : 0)
        setMuted(player.isMuted())
      } catch {
        // Player torn down between ticks.
      }
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [ready])

  const loadVideo = useCallback((videoId: string) => {
    setCurrentTime(0)
    setDuration(0)
    const player = playerRef.current
    if (player) {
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

  const setVolume = useCallback((value: number) => {
    const next = clampVolume(value)
    volumeRef.current = next
    setVolumeState(next)
    const player = playerRef.current
    if (!player) return
    player.setVolume(next)
    if (next > 0 && player.isMuted()) {
      player.unMute()
      setMuted(false)
    }
  }, [])

  const adjustVolume = useCallback(
    (delta: number) => {
      setVolume(volumeRef.current + delta)
    },
    [setVolume],
  )

  const mute = useCallback(() => {
    playerRef.current?.mute()
    setMuted(true)
  }, [])

  const unmute = useCallback(() => {
    playerRef.current?.unMute()
    setMuted(false)
  }, [])

  const toggleMute = useCallback(() => {
    const player = playerRef.current
    if (!player) return
    if (player.isMuted()) {
      player.unMute()
      setMuted(false)
    } else {
      player.mute()
      setMuted(true)
    }
  }, [])

  return {
    containerRef,
    ready,
    loadError,
    state,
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
