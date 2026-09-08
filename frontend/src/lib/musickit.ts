/**
 * Minimal typings and a one-time loader for MusicKit JS v3.
 * Only the surface this app uses is declared; no @types package. Everything here is
 * defensive: the script may be blocked, the server may have no keys, the listener may
 * decline — every failure surfaces as a rejected promise, never a crash.
 */

import { APP_NAME } from './constants'

/** MusicKit.PlaybackStates (numeric enum on the global). */
export const MusicKitPlaybackState = {
  none: 0,
  loading: 1,
  playing: 2,
  paused: 3,
  stopped: 4,
  ended: 5,
  seeking: 6,
  waiting: 8,
  stalled: 9,
  completed: 10,
} as const

export interface MusicKitPlaybackStateEvent {
  oldState?: number
  state: number
}

export interface MusicKitPlaybackTimeEvent {
  currentPlaybackTime: number
  currentPlaybackDuration: number
  currentPlaybackTimeRemaining?: number
}

export interface MusicKitErrorEvent {
  message?: string
  errorCode?: string
}

export interface MusicKitEventMap {
  playbackStateDidChange: MusicKitPlaybackStateEvent
  playbackTimeDidChange: MusicKitPlaybackTimeEvent
  mediaPlaybackError: MusicKitErrorEvent
  authorizationStatusDidChange: { authorizationStatus: number }
}

export interface MusicKitQueueOptions {
  song?: string
  songs?: string[]
  startPlaying?: boolean
}

export interface MusicKitInstance {
  readonly isAuthorized: boolean
  readonly playbackState: number
  readonly currentPlaybackTime: number
  readonly currentPlaybackDuration: number
  volume: number
  authorize(): Promise<string>
  unauthorize(): Promise<void>
  setQueue(options: MusicKitQueueOptions): Promise<unknown>
  play(): Promise<void>
  pause(): void | Promise<void>
  stop(): void | Promise<void>
  seekToTime(seconds: number): Promise<void>
  addEventListener<K extends keyof MusicKitEventMap>(name: K, handler: (event: MusicKitEventMap[K]) => void): void
  removeEventListener<K extends keyof MusicKitEventMap>(name: K, handler: (event: MusicKitEventMap[K]) => void): void
}

export interface MusicKitConfigureOptions {
  developerToken: string
  app: { name: string; build: string }
}

export interface MusicKitNamespace {
  configure(options: MusicKitConfigureOptions): Promise<MusicKitInstance> | MusicKitInstance
  getInstance(): MusicKitInstance | undefined
}

declare global {
  interface Window {
    MusicKit?: MusicKitNamespace
  }
}

const SCRIPT_SRC = 'https://js-cdn.music.apple.com/musickit/v3/musickit.js'
const LOAD_TIMEOUT_MS = 15000

let scriptPromise: Promise<MusicKitNamespace> | null = null
let instancePromise: Promise<MusicKitInstance> | null = null
let configuredToken: string | null = null

/** Injects musickit.js once and resolves with the global namespace after `musickitloaded`. */
export function loadMusicKit(): Promise<MusicKitNamespace> {
  if (scriptPromise) return scriptPromise

  scriptPromise = new Promise<MusicKitNamespace>((resolve, reject) => {
    if (window.MusicKit) {
      resolve(window.MusicKit)
      return
    }

    let settled = false
    const finish = (fn: () => void) => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      document.removeEventListener('musickitloaded', onLoaded)
      fn()
    }
    const fail = (message: string) => {
      finish(() => {
        scriptPromise = null
        reject(new Error(message))
      })
    }
    const onLoaded = () => {
      if (window.MusicKit) finish(() => resolve(window.MusicKit as MusicKitNamespace))
      else fail('MusicKit loaded without a global')
    }
    const timer = window.setTimeout(() => fail('MusicKit took too long to load'), LOAD_TIMEOUT_MS)

    document.addEventListener('musickitloaded', onLoaded)

    const alreadyInjected = Array.from(document.scripts).some((s) => s.src === SCRIPT_SRC)
    if (alreadyInjected) return

    const script = document.createElement('script')
    script.src = SCRIPT_SRC
    script.async = true
    script.onerror = () => fail('Could not load MusicKit (blocked or offline)')
    document.head.appendChild(script)
  })

  return scriptPromise
}

/**
 * Loads the script (once) and configures MusicKit with the developer token. A second call with
 * the same token returns the existing instance; a new token re-configures.
 */
export function configureMusicKit(developerToken: string): Promise<MusicKitInstance> {
  if (instancePromise && configuredToken === developerToken) return instancePromise

  configuredToken = developerToken
  instancePromise = loadMusicKit()
    .then((MusicKit) => MusicKit.configure({ developerToken, app: { name: APP_NAME, build: '1.0' } }))
    .then((instance) => {
      if (!instance) throw new Error('MusicKit did not return an instance')
      return instance
    })
    .catch((err: unknown) => {
      instancePromise = null
      configuredToken = null
      throw err instanceof Error ? err : new Error('Could not configure MusicKit')
    })

  return instancePromise
}

/** Asks the listener for permission to use their subscription (opens Apple's sign-in when needed). */
export async function authorizeMusicKit(instance: MusicKitInstance): Promise<void> {
  if (instance.isAuthorized) return
  const token = await instance.authorize()
  if (!token) throw new Error('Apple Music did not authorize this browser')
}

export function describeMusicKitError(err: unknown): string {
  if (err instanceof Error && err.message) return err.message
  if (err && typeof err === 'object' && 'message' in err) {
    const message = (err as { message: unknown }).message
    if (typeof message === 'string' && message) return message
  }
  return 'Apple Music is unavailable right now'
}
