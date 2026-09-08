export const MOODS = [
  'happy',
  'sad',
  'energetic',
  'calm',
  'dark',
  'focus',
  'party',
  'romantic',
  'nostalgic',
  'angry',
] as const

export type Mood = (typeof MOODS)[number]

/** Decades are sent as their starting year (1980 → "1980s"). */
export const DECADES: readonly number[] = [1960, 1970, 1980, 1990, 2000, 2010, 2020]

export const MAX_SEED_TRACKS = 8

export const APP_NAME = 'Caracal'

export const PROFILE_STORAGE_KEY = 'caracal.profileId'
export const SESSION_STORAGE_KEY = 'caracal.session'
/** Key used before the rebrand; copied to PROFILE_STORAGE_KEY on boot so listeners keep their profile. */
export const LEGACY_PROFILE_STORAGE_KEY = 'fennec.profileId'
export const VOLUME_STORAGE_KEY = 'caracal.volume'
export const MODE_STORAGE_KEY = 'caracal.mode'
