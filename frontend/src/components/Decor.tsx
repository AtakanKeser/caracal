import type { CSSProperties } from 'react'
import { beatSeconds, clamp01 } from '../lib/motion'
import { HeartIcon } from './Icons'

interface DecorProps {
  size?: number
  className?: string
}

/** A caracal paw print: one big pad and four toes. Fills with `currentColor`. */
export function PawPrint({ size = 14, className }: DecorProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      <path d="M12 11.2c3.2 0 6.4 3 6.4 6.1 0 1.9-1.3 3.2-3 3.2-1.2 0-2.3-.6-3.4-.6s-2.2.6-3.4.6c-1.7 0-3-1.3-3-3.2 0-3.1 3.2-6.1 6.4-6.1z" />
      <ellipse cx="5" cy="10.4" rx="2.1" ry="2.8" transform="rotate(-22 5 10.4)" />
      <ellipse cx="9.3" cy="6.3" rx="2.2" ry="3" transform="rotate(-8 9.3 6.3)" />
      <ellipse cx="14.7" cy="6.3" rx="2.2" ry="3" transform="rotate(8 14.7 6.3)" />
      <ellipse cx="19" cy="10.4" rx="2.1" ry="2.8" transform="rotate(22 19 10.4)" />
    </svg>
  )
}

/** A curled caracal tail (tawny with a dark tip) that spins: the loading indicator. */
export function TailSpinner({ size = 22, className }: DecorProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 40 40"
      fill="none"
      aria-hidden="true"
      focusable="false"
      className={className ? `tail-spinner ${className}` : 'tail-spinner'}
    >
      <path
        d="M6 34 C4 20 14 6 26 8 C36 10 38 24 28 30 C22 34 14 28 18 22 C20 19 24 20 24 23"
        stroke="var(--accent)"
        strokeWidth="5"
        strokeLinecap="round"
      />
      <path d="M19.5 21 C21 19 24 19.5 24 23" stroke="var(--tuft)" strokeWidth="5" strokeLinecap="round" />
    </svg>
  )
}

/** Three little paw pads that bounce in turn: the "DJ is thinking" indicator. */
export function PawDots() {
  return (
    <span className="paw-dots" aria-hidden="true">
      <PawPrint size={11} />
      <PawPrint size={11} />
      <PawPrint size={11} />
    </span>
  )
}

const EQ_BARS: readonly { k: number; d: number }[] = [
  { k: 1, d: 0 },
  { k: 0.75, d: 0.3 },
  { k: 1.5, d: 0.6 },
  { k: 1.25, d: 0.15 },
  { k: 0.5, d: 0.45 },
  { k: 1, d: 0.8 },
]

interface EqualiserProps {
  tempo: number | null | undefined
  energy: number | null | undefined
  /** Bars move while true and freeze in place otherwise. */
  live: boolean
}

/**
 * Six bars that dance to the track's tempo and energy features (pure CSS animation; no Web
 * Audio, which could silence cross-origin clips).
 */
export function Equaliser({ tempo, energy, live }: EqualiserProps) {
  const style = { '--beat': `${beatSeconds(tempo).toFixed(3)}s`, '--energy': clamp01(energy).toFixed(2) } as CSSProperties
  return (
    <span className={live ? 'eq is-live' : 'eq'} style={style} aria-hidden="true">
      {EQ_BARS.map((bar, index) => (
        <i key={index} style={{ '--k': bar.k, '--d': bar.d } as CSSProperties} />
      ))}
    </span>
  )
}

const BURST_COUNT = 8

/** Eight small hearts that fly out from the like button. Mount it with a fresh `key` per burst. */
export function HeartBurst() {
  return (
    <span className="burst" aria-hidden="true">
      {Array.from({ length: BURST_COUNT }, (_, index) => (
        <span key={index} className="burst__p" style={{ '--a': `${index * (360 / BURST_COUNT)}deg` } as CSSProperties}>
          <HeartIcon size={10} filled />
        </span>
      ))}
    </span>
  )
}

/** A sitting caracal seen from the side, ears up, tail curled: the page watermark. */
export function CaracalSilhouette({ className }: { className?: string }) {
  return (
    <svg viewBox="0 -8 220 248" aria-hidden="true" focusable="false" className={className}>
      <path
        fill="currentColor"
        d="M24 78 C18 70 20 56 32 48 C36 42 40 36 44 30 C42 20 40 10 40 2 C50 10 60 20 66 30 C70 29 74 29 78 29 C82 20 88 10 94 2 C98 12 102 24 104 36 C116 44 124 56 126 66 C150 78 174 108 182 146 C190 172 188 202 180 228 L66 228 C60 228 56 224 58 218 C60 194 58 160 54 132 C50 116 44 104 36 96 C28 90 24 84 24 78Z"
      />
      <path
        fill="none"
        stroke="currentColor"
        strokeWidth="11"
        strokeLinecap="round"
        d="M176 216 C192 232 168 244 136 240 C112 237 98 228 104 214 C108 206 118 208 116 216"
      />
      <path fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" d="M40 2 L36 -6 M94 2 L97 -6" />
    </svg>
  )
}
