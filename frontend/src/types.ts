/**
 * Types mirroring docs/api.md (Caracal HTTP API v1).
 */

/**
 * Null where the datasets never carried a value. A song released after the feature dumps — anything
 * currently in the charts — has none of these, and those songs are deliberately queued, so every
 * reader has to handle the gap rather than assume a number.
 */
export interface TrackFeatures {
  danceability: number | null
  energy: number | null
  valence: number | null
  acousticness: number | null
  instrumentalness: number | null
  speechiness: number | null
  liveness: number | null
  loudness: number | null
  tempo: number | null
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
  /** Musical key as a pitch class (0 = C … 11 = B) and mode (1 major, 0 minor). */
  key?: number | null
  mode?: number | null
}

export interface Video {
  track_id: string
  video_id: string
  title: string | null
  source: string | null
  duration_s: number | null
}

/** A 30-second clip plus artwork and Apple Music ids from the iTunes Search API for one storefront. */
export interface Preview {
  track_id: string
  country: string
  apple_track_id: number | null
  preview_url: string
  artwork_url: string | null
  apple_url: string | null
  title: string | null
  /** Length of the full song, not of the clip. */
  duration_s: number | null
}

/** Which sound sources the server offers. */
export interface MusicConfig {
  previews: 'itunes'
  youtube: boolean
  apple_music: boolean
  affiliate_token: string | null
}

export interface AppleDeveloperToken {
  token: string
  expires_at: string
}

export interface Plan {
  name: 'free' | 'pro'
  /** null = unlimited. */
  llm_limit_per_day: number | null
  /** null = unlimited / no LLM. */
  llm_remaining_today: number | null
}

export interface QueueItem {
  track: Track
  reason: string
  /** The queue's detour slot; `explore_kind` says which kind. */
  explore?: boolean
  /**
   * `discovery`: the scorer's best song outside the listener's usual genres. `wildcard`: drawn at
   * random from songs close to their taste, so it may sit inside those genres. Absent from older backends.
   */
  explore_kind?: 'discovery' | 'wildcard' | null
  /**
   * The impression this slot was logged as. Sent back with whatever the listener does to it, so the
   * outcome lands on the slot that earned it rather than on the newest impression of the same song.
   * Absent when the queue was never logged (a set built to be put aside) or from an older backend.
   */
  recommendation_id?: number | null
}

export type FilterOp = '<' | '<=' | '>' | '>=' | '=' | 'between'

export interface Filter {
  feature: string
  op: FilterOp
  value: number | string | boolean | number[] | null
}

export interface Queue {
  items: QueueItem[]
  /** The impression record this queue was logged under. */
  queue_id?: string | null
  label: string
  filters: Filter[]
  relaxed: boolean
  /** What had to give to fill the queue: soft rule names, or "recent" when replays were allowed. */
  dropped: string[]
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
  last_seen_at?: string | null
  previous_seen_at?: string | null
  away_seconds?: number | null
  plays_since?: number
  likes_since?: number
  new_artists_since?: number
  /** The last sign the listener was here. Every answer that marks the visit stamps it, so it is the server's now. */
  active_at?: string | null
}

/** One set put aside for the next visit. Only the server decides `waiting`. */
export interface HeldSet {
  track_ids: string[]
  note: string | null
  /** Written by clients; this app never reads it back. */
  context: Record<string, unknown> | null
  made_at: string | null
  played_at: string | null
  waiting: boolean
}

export interface HeldContext {
  v: 1
  cause: 'like'
  liked_id: string
  label: string
  reasons?: Record<string, string>
  explore: string[]
}

export interface Profile {
  id: string
  name: string
  created_at: string
  locale?: string | null
  onboarding: Onboarding | null
  active_filters: Filter[] | null
  active_label: string | null
  /** Optional, so a backend without sets put aside leaves the feature inert. */
  held?: HeldSet | null
  stats: ProfileStats
  plan: Plan
  signed_in?: boolean
  email?: string | null
  avatar_url?: string | null
}

export interface AuthConfig {
  google_client_id: string | null
}

export interface SessionResponse {
  token: string
  profile: Profile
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
  /** Free-plan budget after this command; null = unlimited / no LLM involved. */
  llm_remaining_today: number | null
}

export interface CommandResponse {
  intent: Intent
  queue: Queue | null
}

export type FeedbackKind = 'like' | 'dislike' | 'skip' | 'complete'

/** Which sound source the listener heard when the signal was recorded. */
export type FeedbackSource = 'preview' | 'youtube' | 'apple'

export interface FeedbackResponse {
  ok: boolean
  kind: FeedbackKind
}

export interface PlayResponse {
  ok: boolean
  /** Identifies this play, so how much of it was heard can be reported against it and no other. */
  play_id?: number
}

/** What became of a play, sent when the song ends or the queue moves on. */
export interface PlayUpdateRequest {
  /** Wall-clock time the listener actually heard, pauses excluded — not a position in the track. */
  listened_ms: number
  /** Length of what was playing: the 30-second clip for a preview, the whole track otherwise. */
  duration_ms?: number | null
  source?: FeedbackSource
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
  previews?: string
  apple_music?: boolean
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
  /** Built to be put aside, not shown now: the server does not log it as impressions. */
  for_later?: boolean
}

export interface HeldRequest {
  track_ids: string[]
  note: string | null
  context: HeldContext | null
  /** made_at of the waiting set this page showed; a waiting set is only replaced by naming it. */
  replaces: string | null
}

export interface FeedbackRequest {
  track_id: string
  kind: FeedbackKind
  source?: FeedbackSource
  progress?: number
  /** The impression being answered, from the queue item the listener acted on. */
  recommendation_id?: number
}
