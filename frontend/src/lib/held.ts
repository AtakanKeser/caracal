/**
 * The set put aside after a like: what is written with it, and how its time is said.
 * Pure functions; whether a set is waiting is only ever the server's answer.
 */
import type { HeldContext, Queue, QueueItem, Track } from '../types'
import { pluralize } from './format'

/** Songs put aside after one like. */
export const HELD_SIZE = 8
/** The most a set can hold, on the server and in one lookup. */
export const HELD_MAX = 50
/** Stays clear of the server's 4096-byte limit on a set's context. */
export const CONTEXT_BUDGET_BYTES = 3800
/** Mirrors VISIT_GAP in backend/caracal/routers/profiles.py; only decides when to ask the server again. */
export const VISIT_GAP_MS = 45 * 60_000

export interface HeldWhen {
  /** Starts a sentence: "Yesterday, 11:14 PM". */
  sentence: string
  /** Sits inside one: "yesterday, 11:14 PM". */
  inline: string
}

/** Ids in first-seen order, each once. */
export function unique(ids: readonly string[]): string[] {
  return [...new Set(ids)]
}

/** At most `max` characters: cut at the last space and end with an ellipsis, or cut hard when there is no space. */
export function clip(text: string, max: number): string {
  if (text.length <= max) return text
  const cut = text.slice(0, max - 1)
  const space = cut.lastIndexOf(' ')
  return `${(space > 0 ? cut.slice(0, space) : cut).trimEnd()}…`
}

/** The note stored with a set. Only stored track fields and the like the server accepted. */
export function noteAfterLike(track: Track): string {
  const name = clip(track.name, 120)
  const artist = track.primary_artist.trim()
  return artist ? `After you liked “${name}” by ${clip(artist, 80)}.` : `After you liked “${name}”.`
}

/** Where the set came from, for the server to read back when it is played. */
export function contextFor(liked: QueueItem, compose: Queue): HeldContext {
  const reasons: Record<string, string> = {}
  for (const item of compose.items) {
    const reason = item.reason.trim()
    if (reason) reasons[item.track.id] = clip(reason, 120)
  }
  const context: HeldContext = {
    v: 1,
    cause: 'like',
    liked_id: liked.track.id,
    label: compose.label,
    reasons,
    explore: compose.items.filter((item) => item.explore).map((item) => item.track.id),
  }
  // the reasons are the only part that can grow; without them the set still plays
  if (new TextEncoder().encode(JSON.stringify(context)).length > CONTEXT_BUDGET_BYTES) delete context.reasons
  return context
}

function validDate(iso: string | null | undefined): Date | null {
  if (!iso) return null
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? null : date
}

function startOfLocalDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

function timeOf(date: Date): string {
  return date.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
}

/**
 * When a set was put aside, in words. The day is counted from `reference` (the server's
 * `stats.active_at`, stamped by the same answer that says the set is waiting), so a device clock
 * that is off does not turn yesterday into today.
 */
export function describeHeldAt(madeAt: string, reference: string | null | undefined): HeldWhen | null {
  const made = validDate(madeAt)
  if (!made) return null
  const given = validDate(reference)
  const ref = given && given > made ? given : made
  // rounded, because the days around a clock change last 23 or 25 hours
  const days = Math.round((startOfLocalDay(ref) - startOfLocalDay(made)) / 86_400_000)
  const time = timeOf(made)
  if (days <= 0) return { sentence: `Earlier today, ${time}`, inline: `earlier today, ${time}` }
  if (days === 1) return { sentence: `Yesterday, ${time}`, inline: `yesterday, ${time}` }
  if (days < 7) {
    const weekday = `${made.toLocaleDateString('en-US', { weekday: 'long' })}, ${time}`
    return { sentence: weekday, inline: weekday }
  }
  const date = made.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
  const dated = made.getFullYear() === ref.getFullYear() ? date : `${date}, ${made.getFullYear()}`
  return { sentence: dated, inline: dated }
}

/** The time of day a set was put aside, or '' when the stamp is not a date. */
export function heldTime(madeAt: string): string {
  const made = validDate(madeAt)
  return made ? timeOf(made) : ''
}

export function offerSummary(count: number, when: HeldWhen | null): string {
  return `Waiting for you: ${pluralize(count, 'song')} put aside${when ? ` ${when.inline}` : ''}`
}

export function heldQueueLabel(when: HeldWhen | null): string {
  return when ? `Put aside ${when.inline}` : 'Put aside for you'
}
