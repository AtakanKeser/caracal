/**
 * Types mirroring docs/api.md (Fennec AI DJ HTTP API v1).
 */

export interface TrackFeatures {
  danceability: number
  energy: number
  valence: number
  acousticness: number
  instrumentalness: number
  speechiness: number
  liveness: number
  loudness: number
  tempo: number
}

export interface Track {
  id: string
  name: string
  artists: string[]
  primary_artist: string
  year: number
  popularity: number
  duration_ms: number
  explicit: boolean
  genres: string[]
  families: string[]
  features: TrackFeatures
  /** Language / region tag derived from the artist's genres; null for the global mainstream. */
  region?: string | null
}

export interface Video {
  track_id: string
  video_id: string
  title: string | null
  source: string | null
  duration_s: number | null
}

export interface QueueItem {
  track: Track
  reason: string
  /** The queue's discovery slot: deliberately outside the listener's usual genres. */
  explore?: boolean
}

export type FilterOp = '<' | '<=' | '>' | '>=' | '=' | 'between'

export interface Filter {
  feature: string
  op: FilterOp
  value: number | string | boolean | number[] | null
}

export interface Queue {
  items: QueueItem[]
  label: string
  filters: Filter[]
  relaxed: boolean
  pool_size: number
  cold_start: boolean
}

export interface Onboarding {
  families: string[]
  decades: number[]
  moods: string[]
  seed_track_ids: string[]
}

export interface ProfileStats {
  likes: number
  dislikes: number
  plays: number
}

export interface Profile {
  id: string
  name: string
  created_at: string
  locale?: string | null
  onboarding: Onboarding | null
  active_filters: Filter[] | null
  active_label: string | null
  stats: ProfileStats
}

export type IntentKind = 'recommend' | 'play' | 'control' | 'reset' | 'chat'

export type ControlAction =
  | 'pause'
  | 'resume'
  | 'skip'
  | 'volume_up'
  | 'volume_down'
  | 'like'
  | 'dislike'
  | 'mute'
  | 'unmute'

export interface Intent {
  kind: IntentKind
  action: ControlAction | null
  reply: string
  filters: Filter[]
  query: string | null
  provider: string
}

export interface CommandResponse {
  intent: Intent
  queue: Queue | null
}

export type FeedbackKind = 'like' | 'dislike' | 'skip' | 'complete'

export interface FeedbackResponse {
  ok: boolean
  kind: FeedbackKind
}

export interface PlayResponse {
  ok: boolean
}

/** `feedback` is not typed in the contract; assumed to be the feedback kind or null. */
export interface HistoryEntry {
  track: Track
  played_at: string
  feedback: FeedbackKind | null
}

export interface Health {
  status: string
  catalog_size: number
  interpreter: string
  youtube: string | boolean
}

export interface Family {
  name: string
  count: number
}

/* Request bodies */

export interface CreateProfileRequest {
  name?: string
  /** navigator.language, e.g. "tr-TR"; seeds the language preference. */
  locale?: string
}

export interface OnboardingRequest extends Onboarding {
  name?: string
  locale?: string
}

export interface QueueRequest {
  size?: number
  exclude_ids?: string[]
}
