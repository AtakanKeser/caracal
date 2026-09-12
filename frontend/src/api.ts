import type {
  AuthConfig,
  AppleDeveloperToken,
  CommandResponse,
  CreateProfileRequest,
  Family,
  FeedbackKind,
  FeedbackRequest,
  FeedbackResponse,
  FeedbackSource,
  Health,
  HeldRequest,
  HistoryEntry,
  MusicConfig,
  OnboardingRequest,
  PlayResponse,
  PlayUpdateRequest,
  Preview,
  Profile,
  Queue,
  QueueRequest,
  SessionResponse,
  Track,
  Video,
} from './types'

const DEV_BASE_URL = 'http://localhost:8010'
const API_OVERRIDE_KEY = 'caracal.apiUrl'

/**
 * Where the backend lives, in priority order: a `?api=` query parameter (remembered), a value
 * saved earlier, the build-time `VITE_API_URL`, then localhost in development or a same-origin
 * `/api` prefix in production (for a reverse proxy in front of the backend).
 */
function resolveBaseUrl(): string {
  try {
    const fromQuery = new URLSearchParams(window.location.search).get('api')
    if (fromQuery !== null) {
      if (fromQuery === '' || fromQuery === 'reset') window.localStorage.removeItem(API_OVERRIDE_KEY)
      else window.localStorage.setItem(API_OVERRIDE_KEY, fromQuery)
    }
    const saved = window.localStorage.getItem(API_OVERRIDE_KEY)
    if (saved) return saved
  } catch {
    // storage unavailable
  }
  const configured = import.meta.env.VITE_API_URL as string | undefined
  if (configured) return configured
  return import.meta.env.DEV ? DEV_BASE_URL : '/api'
}

export const API_BASE_URL: string = resolveBaseUrl().replace(/\/+$/, '')

/** Thrown for every non-2xx response, and with status 0 when the backend is unreachable. */
export class ApiError extends Error {
  readonly status: number
  readonly detail: unknown

  constructor(status: number, message: string, detail?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

export function isNotFound(err: unknown): boolean {
  return err instanceof ApiError && err.status === 404
}

/** The server refused because what it holds has changed since this page last read it. */
export function isConflict(err: unknown): boolean {
  return err instanceof ApiError && err.status === 409
}

export function isUnauthorized(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 401 || err.status === 403)
}

function readSessionToken(): string | null {
  try {
    return window.localStorage.getItem('caracal.session')
  } catch {
    return null
  }
}

export function isUnavailable(err: unknown): boolean {
  return err instanceof ApiError && err.status === 503
}

export function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

/** Human-readable message for toasts. */
export function describeError(err: unknown): string {
  if (err instanceof Error) return err.message
  return 'Something went wrong'
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

interface RequestOptions {
  method?: Method
  body?: unknown
  signal?: AbortSignal
  /** Let the request outlive the page that started it (for a report sent while the tab is closing). */
  keepalive?: boolean
}

function messageFor(status: number, data: unknown): string {
  if (data && typeof data === 'object' && 'detail' in data) {
    const detail = (data as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      const parts = detail
        .map((entry: unknown) => {
          if (entry && typeof entry === 'object' && 'msg' in entry) {
            const msg = (entry as { msg: unknown }).msg
            return typeof msg === 'string' ? msg : null
          }
          return null
        })
        .filter((m): m is string => m !== null)
      if (parts.length > 0) return parts.join('; ')
    }
  }
  if (status === 404) return 'Not found'
  if (status >= 500) return `The backend hit an error (${status})`
  return `Request failed (${status})`
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, signal, keepalive } = options
  const headers: Record<string, string> = { Accept: 'application/json' }
  const session = readSessionToken()
  if (session) headers.Authorization = `Bearer ${session}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
      keepalive,
    })
  } catch (err) {
    if (isAbort(err)) throw err
    throw new ApiError(0, 'Cannot reach the Caracal backend', err)
  }

  const text = await response.text()
  let data: unknown = null
  if (text.length > 0) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }

  if (!response.ok) {
    throw new ApiError(response.status, messageFor(response.status, data), data)
  }
  return data as T
}

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) search.set(key, String(value))
  }
  const s = search.toString()
  return s ? `?${s}` : ''
}

const enc = encodeURIComponent

/* ---- Health ---- */

export function getHealth(signal?: AbortSignal): Promise<Health> {
  return request<Health>('/health', { signal })
}

/* ---- Profiles ---- */

export function createProfile(name?: string, locale?: string): Promise<Profile> {
  const body: CreateProfileRequest = {}
  if (name) body.name = name
  if (locale) body.locale = locale.slice(0, 16)
  return request<Profile>('/profiles', { method: 'POST', body })
}

export function getProfile(id: string): Promise<Profile> {
  return request<Profile>(`/profiles/${enc(id)}`)
}

export function updateProfile(id: string, body: { name?: string; locale?: string }): Promise<Profile> {
  return request<Profile>(`/profiles/${enc(id)}`, { method: 'PATCH', body })
}

export function saveOnboarding(id: string, body: OnboardingRequest): Promise<Profile> {
  return request<Profile>(`/profiles/${enc(id)}/onboarding`, { method: 'PUT', body })
}

export function fetchQueue(id: string, body: QueueRequest = {}): Promise<Queue> {
  return request<Queue>(`/profiles/${enc(id)}/queue`, { method: 'POST', body })
}

/** Put a set aside for the next visit. 409 while a set is waiting and `replaces` does not name it. */
export function putHeld(id: string, body: HeldRequest): Promise<Profile> {
  return request<Profile>(`/profiles/${enc(id)}/held`, { method: 'PUT', body })
}

/** Start the set put aside, as a queue. 409 when the stored set is no longer the one made at `madeAt`. */
export function playHeld(id: string, madeAt: string): Promise<Queue> {
  return request<Queue>(`/profiles/${enc(id)}/held/play`, { method: 'POST', body: { made_at: madeAt } })
}

export interface FeedbackOptions {
  /** Which sound source the listener heard (a preview completion is a weaker signal than a full play). */
  source?: FeedbackSource
  /** How far into the track the signal happened (0..1); the backend weighs skips by it. */
  progress?: number
  /**
   * The impression being answered, from the queue item the listener acted on. Without it the server
   * has to guess the slot from (profile, track, day), and on the rows collected so far that guess is
   * unambiguous only 12% of the time.
   */
  recommendationId?: number | null
}

export function sendFeedback(
  id: string,
  trackId: string,
  kind: FeedbackKind,
  options: FeedbackOptions = {},
): Promise<FeedbackResponse> {
  const { source, progress, recommendationId } = options
  const body: FeedbackRequest = { track_id: trackId, kind }
  if (source) body.source = source
  if (progress !== undefined && Number.isFinite(progress)) body.progress = Math.max(0, Math.min(1, progress))
  if (typeof recommendationId === 'number') body.recommendation_id = recommendationId
  return request<FeedbackResponse>(`/profiles/${enc(id)}/feedback`, { method: 'POST', body })
}

/** Call when playback starts. The reply identifies the play, so its end can be reported against it. */
export function logPlay(
  id: string,
  trackId: string,
  videoId?: string,
  source?: FeedbackSource,
): Promise<PlayResponse> {
  const body: { track_id: string; video_id?: string; source?: FeedbackSource } = { track_id: trackId }
  if (videoId) body.video_id = videoId
  if (source) body.source = source
  return request<PlayResponse>(`/profiles/${enc(id)}/plays`, { method: 'POST', body })
}

/**
 * Report how much of a play was actually heard. `leaving` is the tab closing — the one moment the
 * report matters most, since the last song of a visit always ends that way — so it goes with
 * keepalive. The server keeps the largest report it has seen, so sending twice costs nothing.
 */
export function reportListened(
  id: string,
  playId: number,
  body: PlayUpdateRequest,
  leaving = false,
): Promise<PlayResponse> {
  return request<PlayResponse>(`/profiles/${enc(id)}/plays/${playId}`, {
    method: 'PATCH',
    body,
    keepalive: leaving,
  })
}

export function getHistory(id: string, limit = 50): Promise<HistoryEntry[]> {
  return request<HistoryEntry[]>(`/profiles/${enc(id)}/history${query({ limit })}`)
}

export function clearFilters(id: string): Promise<Profile> {
  return request<Profile>(`/profiles/${enc(id)}/filters`, { method: 'DELETE' })
}

/** Forget everything this listener taught the DJ, and keep the listener. */
export function resetTaste(id: string): Promise<Profile> {
  return request<Profile>(`/profiles/${enc(id)}/taste`, { method: 'DELETE' })
}

export function sendCommand(id: string, message: string): Promise<CommandResponse> {
  return request<CommandResponse>(`/profiles/${enc(id)}/command`, { method: 'POST', body: { message } })
}

/* ---- Auth ---- */

export function getAuthConfig(): Promise<AuthConfig> {
  return request<AuthConfig>('/auth/config')
}

export function googleSignIn(credential: string, profileId?: string): Promise<SessionResponse> {
  const body: { credential: string; profile_id?: string } = { credential }
  if (profileId) body.profile_id = profileId
  return request<SessionResponse>('/auth/google', { method: 'POST', body })
}

export function me(): Promise<Profile> {
  return request<Profile>('/auth/me')
}

/* ---- Catalog ---- */

export function getFamilies(): Promise<Family[]> {
  return request<Family[]>('/catalog/families')
}

export function searchTracks(q: string, limit = 10, signal?: AbortSignal): Promise<Track[]> {
  return request<Track[]>(`/catalog/search${query({ q, limit })}`, { signal })
}

export function getTrack(id: string): Promise<Track> {
  return request<Track>(`/catalog/tracks/${enc(id)}`)
}

/** Several tracks in the order asked, each once; ids the catalog no longer has are left out. At most 50. */
export function getTracks(ids: readonly string[], signal?: AbortSignal): Promise<Track[]> {
  if (ids.length === 0) return Promise.resolve([])
  // one `ids` parameter per id, which query() cannot build
  const params = new URLSearchParams()
  for (const id of ids.slice(0, 50)) params.append('ids', id)
  return request<Track[]>(`/catalog/tracks?${params.toString()}`, { signal })
}

export function getVideo(trackId: string, signal?: AbortSignal): Promise<Video> {
  return request<Video>(`/catalog/tracks/${enc(trackId)}/video`, { signal })
}

export function reportUnplayable(trackId: string, videoId: string): Promise<Video> {
  return request<Video>(`/catalog/tracks/${enc(trackId)}/video/unplayable`, {
    method: 'POST',
    body: { video_id: videoId },
  })
}

/** 30-second clip + artwork for the storefront `country` (ISO 3166-1 alpha-2, lower case). 404 when nothing matches. */
export function getPreview(trackId: string, country: string, signal?: AbortSignal): Promise<Preview> {
  return request<Preview>(`/catalog/tracks/${enc(trackId)}/preview${query({ country })}`, { signal })
}

/* ---- Music (sound sources) ---- */

export function getMusicConfig(signal?: AbortSignal): Promise<MusicConfig> {
  return request<MusicConfig>('/music/config', { signal })
}

/** 503 when the server has no Apple Music keys. */
export function getAppleDeveloperToken(signal?: AbortSignal): Promise<AppleDeveloperToken> {
  return request<AppleDeveloperToken>('/music/apple/developer-token', { signal })
}
