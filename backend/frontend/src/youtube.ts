/**
 * Minimal typings and a one-time loader for the YouTube IFrame Player API.
 * Only the surface this app uses is declared; no @types package.
 */

export interface YTPlayerVars {
  autoplay?: 0 | 1
  playsinline?: 0 | 1
  rel?: 0 | 1
  modestbranding?: 0 | 1
  controls?: 0 | 1
  origin?: string
}

export interface YTPlayerEvent {
  target: YTPlayer
}

export interface YTStateChangeEvent extends YTPlayerEvent {
  data: number
}

export interface YTErrorEvent extends YTPlayerEvent {
  data: number
}

export interface YTPlayerEvents {
  onReady?: (event: YTPlayerEvent) => void
  onStateChange?: (event: YTStateChangeEvent) => void
  onError?: (event: YTErrorEvent) => void
}

export interface YTPlayerOptions {
  width?: string | number
  height?: string | number
  videoId?: string
  playerVars?: YTPlayerVars
  events?: YTPlayerEvents
}

export interface YTPlayer {
  loadVideoById(videoId: string): void
  cueVideoById(videoId: string): void
  playVideo(): void
  pauseVideo(): void
  stopVideo(): void
  seekTo(seconds: number, allowSeekAhead: boolean): void
  setVolume(volume: number): void
  getVolume(): number
  mute(): void
  unMute(): void
  isMuted(): boolean
  getCurrentTime(): number
  getDuration(): number
  getPlayerState(): number
  getIframe(): HTMLIFrameElement
  destroy(): void
}

export interface YTNamespace {
  Player: new (element: HTMLElement | string, options: YTPlayerOptions) => YTPlayer
  PlayerState: {
    UNSTARTED: -1
    ENDED: 0
    PLAYING: 1
    PAUSED: 2
    BUFFERING: 3
    CUED: 5
  }
}

declare global {
  interface Window {
    YT?: YTNamespace
    onYouTubeIframeAPIReady?: () => void
  }
}

export type PlayerState = 'unstarted' | 'playing' | 'paused' | 'buffering' | 'ended'

/** Maps the numeric YT.PlayerState to our string union. CUED (5) is reported as `unstarted`. */
export function toPlayerState(code: number): PlayerState {
  switch (code) {
    case 0:
      return 'ended'
    case 1:
      return 'playing'
    case 2:
      return 'paused'
    case 3:
      return 'buffering'
    default:
      return 'unstarted'
  }
}

/** Error codes for which the embed refused the video; the client should ask for an alternative. */
export const UNPLAYABLE_ERROR_CODES: ReadonlySet<number> = new Set([2, 5, 100, 101, 150])

const API_SRC = 'https://www.youtube.com/iframe_api'

let apiPromise: Promise<YTNamespace> | null = null

/** Loads the IFrame API script once and resolves with the `YT` namespace. */
export function loadYouTubeApi(): Promise<YTNamespace> {
  if (apiPromise) return apiPromise

  apiPromise = new Promise<YTNamespace>((resolve, reject) => {
    if (window.YT?.Player) {
      resolve(window.YT)
      return
    }

    const previous = window.onYouTubeIframeAPIReady
    window.onYouTubeIframeAPIReady = () => {
      previous?.()
      if (window.YT?.Player) resolve(window.YT)
      else reject(new Error('YouTube player API loaded without a Player'))
    }

    const alreadyInjected = Array.from(document.scripts).some((s) => s.src === API_SRC)
    if (alreadyInjected) return

    const script = document.createElement('script')
    script.src = API_SRC
    script.async = true
    script.onerror = () => {
      apiPromise = null
      reject(new Error('Could not load the YouTube player'))
    }
    document.head.appendChild(script)
  })

  return apiPromise
}
