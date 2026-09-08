import { useCallback, useEffect, useRef, useState } from 'react'
import type { PlayerControls, PlayerState } from '../lib/playback'
import { volumeStore } from '../lib/volume'
import { useVolume } from './useVolume'

export interface AudioPlayerOptions {
  /** Create the element only while there is something to play for. */
  enabled: boolean
  onEnded?: () => void
  /** The element could not play the clip (network, decode, unsupported format). */
  onError?: (message: string) => void
  /** Playback made no progress for STALL_MS while it should have been playing. */
  onStalled?: () => void
}

export interface AudioPlayerControls extends PlayerControls {
  volume: number
  muted: boolean
  /** Load a clip URL and start playing it from the beginning. */
  load: (url: string) => void
}

const POLL_INTERVAL_MS = 500
/** No clock movement for this long while "playing" = stuck. */
const STALL_MS = 20000

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value))
}

function describeMediaError(audio: HTMLAudioElement): string {
  const error = audio.error
  if (!error) return 'The preview could not be played'
  switch (error.code) {
    case MediaError.MEDIA_ERR_NETWORK:
      return 'The preview could not be downloaded'
    case MediaError.MEDIA_ERR_DECODE:
      return 'The preview could not be decoded'
    case MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED:
      return 'This browser cannot play the preview format'
    default:
      return 'The preview could not be played'
  }
}

/**
 * A single <audio> element (never in the DOM tree) for the 30-second preview clips.
 * Mirrors the control surface of the YouTube hook so App can swap them by mode.
 */
export function useAudioPlayer(options: AudioPlayerOptions): AudioPlayerControls {
  const { enabled } = options
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const optionsRef = useRef(options)
  const pendingUrlRef = useRef<string | null>(null)
  const activeUrlRef = useRef<string | null>(null)
  const stateRef = useRef<PlayerState>('unstarted')
  const lastProgressRef = useRef<{ time: number; at: number } | null>(null)
  const stallReportedRef = useRef(false)
  const { volume, muted } = useVolume()

  const [state, setState] = useState<PlayerState>('unstarted')
  const [blocked, setBlocked] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)

  useEffect(() => {
    optionsRef.current = options
  })

  const changeState = useCallback((next: PlayerState) => {
    stateRef.current = next
    setState(next)
  }, [])

  /** Rejections from play(): autoplay policy → blocked; interruptions → ignore; the rest → error. */
  const handlePlayRejection = useCallback(
    (err: unknown) => {
      const name = err instanceof DOMException ? err.name : ''
      if (name === 'AbortError') return
      if (name === 'NotAllowedError') {
        setBlocked(true)
        changeState('paused')
        return
      }
      optionsRef.current.onError?.(err instanceof Error && err.message ? err.message : 'The preview could not be played')
    },
    [changeState],
  )

  const startPlayback = useCallback(
    (audio: HTMLAudioElement) => {
      const attempt = audio.play()
      // Older engines return undefined instead of a promise.
      if (attempt && typeof attempt.catch === 'function') attempt.catch(handlePlayRejection)
    },
    [handlePlayRejection],
  )

  // Create the element once and keep it wired while enabled.
  useEffect(() => {
    if (!enabled) return

    const audio = audioRef.current ?? new Audio()
    audioRef.current = audio
    audio.preload = 'auto'
    audio.setAttribute('playsinline', '')

    const onPlay = () => {
      if (stateRef.current !== 'playing') changeState('buffering')
    }
    const onPlaying = () => {
      setBlocked(false)
      changeState('playing')
    }
    const onWaiting = () => changeState('buffering')
    const onPause = () => {
      if (!audio.ended) changeState('paused')
    }
    const onEnded = () => {
      changeState('ended')
      optionsRef.current.onEnded?.()
    }
    const onTimeUpdate = () => setCurrentTime(audio.currentTime)
    const onDuration = () => setDuration(Number.isFinite(audio.duration) ? audio.duration : 0)
    const onError = () => {
      // Clearing the source also fires an error in some engines; only real clips count.
      if (!activeUrlRef.current) return
      activeUrlRef.current = null
      changeState('unstarted')
      optionsRef.current.onError?.(describeMediaError(audio))
    }

    audio.addEventListener('play', onPlay)
    audio.addEventListener('playing', onPlaying)
    audio.addEventListener('waiting', onWaiting)
    audio.addEventListener('pause', onPause)
    audio.addEventListener('ended', onEnded)
    audio.addEventListener('timeupdate', onTimeUpdate)
    audio.addEventListener('durationchange', onDuration)
    audio.addEventListener('loadedmetadata', onDuration)
    audio.addEventListener('error', onError)

    const pending = pendingUrlRef.current
    if (pending) {
      pendingUrlRef.current = null
      activeUrlRef.current = pending
      audio.src = pending
      audio.load()
      startPlayback(audio)
    }

    return () => {
      audio.removeEventListener('play', onPlay)
      audio.removeEventListener('playing', onPlaying)
      audio.removeEventListener('waiting', onWaiting)
      audio.removeEventListener('pause', onPause)
      audio.removeEventListener('ended', onEnded)
      audio.removeEventListener('timeupdate', onTimeUpdate)
      audio.removeEventListener('durationchange', onDuration)
      audio.removeEventListener('loadedmetadata', onDuration)
      audio.removeEventListener('error', onError)
      audio.pause()
      activeUrlRef.current = null
      audio.removeAttribute('src')
      audio.load()
      stateRef.current = 'unstarted'
      setState('unstarted')
      setBlocked(false)
      setCurrentTime(0)
      setDuration(0)
    }
  }, [enabled, changeState, startPlayback])

  // Apply the shared volume/mute level.
  useEffect(() => {
    const audio = audioRef.current
    if (!audio) return
    audio.volume = clamp(volume / 100, 0, 1)
    audio.muted = muted
  }, [enabled, volume, muted])

  // Stall watchdog: the clock must move while we claim to be playing.
  const watching = state === 'playing' || state === 'buffering'
  useEffect(() => {
    if (!watching) {
      lastProgressRef.current = null
      return
    }
    const id = window.setInterval(() => {
      const audio = audioRef.current
      if (!audio) return
      const now = Date.now()
      const time = audio.currentTime
      const last = lastProgressRef.current
      if (!last || Math.abs(time - last.time) > 0.25) {
        lastProgressRef.current = { time, at: now }
        stallReportedRef.current = false
      } else if (now - last.at > STALL_MS && !stallReportedRef.current) {
        stallReportedRef.current = true
        optionsRef.current.onStalled?.()
      }
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [watching])

  const load = useCallback(
    (url: string) => {
      setCurrentTime(0)
      setDuration(0)
      setBlocked(false)
      lastProgressRef.current = null
      stallReportedRef.current = false
      const audio = audioRef.current
      if (!audio) {
        pendingUrlRef.current = url
        return
      }
      changeState('unstarted')
      activeUrlRef.current = url
      audio.src = url
      audio.load()
      startPlayback(audio)
    },
    [changeState, startPlayback],
  )

  const play = useCallback(() => {
    const audio = audioRef.current
    if (!audio || !activeUrlRef.current) return
    if (audio.ended) audio.currentTime = 0
    startPlayback(audio)
  }, [startPlayback])

  const pause = useCallback(() => {
    audioRef.current?.pause()
  }, [])

  const toggle = useCallback(() => {
    const audio = audioRef.current
    if (!audio || !activeUrlRef.current) return
    if (audio.paused || audio.ended) play()
    else audio.pause()
  }, [play])

  const stop = useCallback(() => {
    pendingUrlRef.current = null
    const audio = audioRef.current
    if (audio) {
      audio.pause()
      if (activeUrlRef.current) {
        activeUrlRef.current = null
        audio.removeAttribute('src')
        audio.load()
      }
    }
    changeState('unstarted')
    setBlocked(false)
    setCurrentTime(0)
    setDuration(0)
  }, [changeState])

  const seekTo = useCallback((seconds: number) => {
    const audio = audioRef.current
    if (!audio || !activeUrlRef.current) return
    const max = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : Number.POSITIVE_INFINITY
    const target = clamp(seconds, 0, max)
    audio.currentTime = target
    setCurrentTime(target)
  }, [])

  const setVolume = useCallback((value: number) => volumeStore.set(value), [])
  const adjustVolume = useCallback((delta: number) => volumeStore.adjust(delta), [])
  const mute = useCallback(() => volumeStore.mute(), [])
  const unmute = useCallback(() => volumeStore.unmute(), [])
  const toggleMute = useCallback(() => volumeStore.toggleMute(), [])

  return {
    state,
    blocked,
    currentTime,
    duration,
    volume,
    muted,
    load,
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
