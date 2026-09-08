/**
 * Shared timing helpers for the tempo-synced motion (mascot head bob, equaliser, artwork glow).
 */

const MIN_TEMPO = 40
const MAX_TEMPO = 240
/** A comfortable default when the track has no usable tempo: 120 BPM. */
const DEFAULT_BEAT_SECONDS = 0.5

/** Seconds per beat for a tempo in BPM (`60 / tempo`), guarded against missing or absurd values. */
export function beatSeconds(tempo: number | null | undefined): number {
  if (typeof tempo !== 'number' || !Number.isFinite(tempo) || tempo < MIN_TEMPO || tempo > MAX_TEMPO) {
    return DEFAULT_BEAT_SECONDS
  }
  return 60 / tempo
}

export function clamp01(value: number | null | undefined): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 0.6
  return Math.max(0, Math.min(1, value))
}
