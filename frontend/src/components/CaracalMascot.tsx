import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { useReducedMotion } from '../hooks/useReducedMotion'
import { beatSeconds } from '../lib/motion'

/**
 * - `idle`: slow breathing, blinks every 4–7 s.
 * - `listening`: ears perked, head bobs once per beat of the current track.
 * - `thinking`: eyes up-left, ears angled back (the DJ chat is busy).
 * - `happy`: ears wiggle, eyes squint into arcs (right after a like).
 * - `sleepy`: half-closed eyes (playback paused).
 */
export type MascotMood = 'idle' | 'listening' | 'thinking' | 'happy' | 'sleepy'

interface CaracalMascotProps {
  mood?: MascotMood
  /** Track tempo in BPM; the listening head bob takes `60 / tempo` seconds per cycle. */
  tempo?: number | null
  /** Rendered width and height in CSS pixels. */
  size?: number
  className?: string
  /** Accessible name. Omit when the mascot is purely decorative. */
  title?: string
}

const BLINK_MIN_MS = 4000
const BLINK_MAX_MS = 7000
const BLINK_HOLD_MS = 140
/** How far the pupils may travel toward the cursor, in CSS pixels on screen. */
const PUPIL_RANGE_PX = 3
/** Cursor distance (px) at which the pupils reach their full travel. */
const PUPIL_REACH_PX = 260

const VIEWBOX = 240

/* ------------------------------------------------------------------------------------------------
 * Geometry. Everything is drawn for the left side of the face (viewer's left) and mirrored across
 * the centre line, so the two halves can never drift apart. Only absolute M/L/C/Q/Z commands are
 * used, which is what `mirror` understands.
 * ---------------------------------------------------------------------------------------------- */

/** Mirror an absolute M/L/C/Q/Z path across the vertical centre line of the viewBox. */
function mirror(d: string): string {
  let n = 0
  return d.replace(/-?\d*\.?\d+/g, (token) => {
    const value = Number(token)
    const isX = n % 2 === 0
    n += 1
    return isX ? String(Math.round((VIEWBOX - value) * 100) / 100) : token
  })
}

// Head: broad flat forehead, cheeks at their widest level with the eyes, then a straight-sided
// wedge down to a small rounded chin.
const HEAD =
  'M120 80 C144 80 164 85 174 96 C184 108 191 128 192 148 C192.5 160 189 172 182 182 C170 197 148 210 122 212 L118 212 C92 210 70 197 58 182 C51 172 47.5 160 48 148 C49 128 56 108 66 96 C76 85 96 80 120 80 Z'
// Cheek ruff: the side whiskers of fur that flare out past the jaw line.
const RUFF_L =
  'M60 112 C56 120 51 126 48 132 C47 136 52 139 52 144 C47 150 42 156 40 162 C39 166 49 167 50 172 C46 178 43 184 43 188 C43 191 54 189 60 190 C58 196 57 202 59 207 C60 210 70 204 80 204 C74 170 66 140 60 112 Z'
const RUFF_R = mirror(RUFF_L)
const CHEST = 'M54 236 C58 212 84 200 120 199 C156 200 182 212 186 236 C172 241 68 241 54 236 Z'
const THROAT = 'M100 204 C106 216 134 216 140 204 C148 218 144 236 120 238 C96 236 92 218 100 204 Z'

// Ears: tall narrow triangles set high and close together; the back is solid black and wraps
// around as a rim, the inside is pale, and a tuft of long black hairs rises from the tip.
const EAR_BACK = 'M76 24 C67 52 63 80 62 108 L114 100 C99 74 87 49 76 24 Z'
const EAR_INNER = 'M80 50 C74 68 71 88 71 106 L105 99 C95 83 88 66 80 50 Z'
const EAR_OUTER_EDGE = 'M76 24 C67 52 63 80 62 108'
const TUFT = [
  'M69 34 C66 26 62 16 54 6 C62 12 70 20 80 30 Z',
  'M75 30 C77 22 80 14 86 8 C82 16 80 23 80 30 Z',
]
const TUFT_HAIRS = 'M70 30 C66 22 62 14 56 7 M74 30 C73 22 74 14 76 8 M77 29 C79 22 83 15 88 9 M67 32 C62 27 57 24 51 22'
const EAR_HAIRS_LIGHT =
  'M86 98 C80 88 75 78 72 64 M90 96 C84 84 79 72 77 58 M94 95 C90 82 85 70 82 56 M98 94 C96 82 93 70 90 60 M102 96 C101 86 99 78 97 70 M80 102 C76 94 73 86 71 76 M76 104 C73 98 71 92 70 86'
const EAR_HAIRS_DARK = 'M92 98 C86 88 81 78 78 66 M99 97 C96 86 93 76 89 66 M84 100 C79 92 75 84 72 74'

// Eyes: almond shaped, the outer corner lifted. The lid is a fur-coloured plate that the mood CSS
// slides down over the eye (15px sleepy, 28px blink), so the eye must stay ~23 units tall.
const EYE_L = 'M76 129 C81 118 100 119 108 136.5 C101.5 147.5 83 146 76 129 Z'
const EYE_R = mirror(EYE_L)
const EYE_RIM_L = 'M73 128.5 C79 115.5 102.5 116.5 111 137 C103.5 150 79.5 148.5 73 128.5 Z'
const EYE_RIM_R = mirror(EYE_RIM_L)
const EYE_GLOW_L = 'M67 127 C75 108 108 110 117 138 C106 158 73 156 67 127 Z'
const EYE_GLOW_R = mirror(EYE_GLOW_L)
const LINER_L = 'M76 129.5 C70 127 64 125.6 56 125.6 C63 128.6 69 131.4 77.5 132.6 Z'
const LINER_R = mirror(LINER_L)
const SQUINT_L = 'M78 138 C83 126 100 126 108 138.5'
const SQUINT_R = mirror(SQUINT_L)
const BROW_L = 'M88 111.5 C92 109 98 109 101 111.5 C98.5 114 92 114.5 88 113 Z'
const BROW_R = mirror(BROW_L)
const BROW_LINE_L = 'M106 130 C104 124 102 118 100 112'
const BROW_LINE_R = mirror(BROW_LINE_L)
const TEAR_L = 'M107 139 C106.5 146.5 108 153 111.5 159'
const TEAR_R = mirror(TEAR_L)
const EYE_CX = 91
const EYE_CY = 133

// Muzzle: narrow, with cream whisker pads, a small dark nose and a slight smile.
const PAD_L = 'M94 161 C96 153 110 152 118 160 C120 171 117 186 105 189 C92 187 89 173 94 161 Z'
const PAD_R = mirror(PAD_L)
const CHIN = 'M104 193 C110 189 130 189 136 193 C136 203 128 210 120 210 C112 210 104 203 104 193 Z'
const BRIDGE = 'M114 122 C118 134 118 146 115 157 L125 157 C122 146 122 134 126 122 C122 118.5 118 118.5 114 122 Z'
const NOSE = 'M111.5 158 C115.5 154.5 124.5 154.5 128.5 158 C128 165 124 169.5 120 171 C116 169.5 112 165 111.5 158 Z'
const NOSE_SHINE = 'M115 158 C118 156.3 122 156.3 125 158 C123 159.8 117 159.8 115 158 Z'
const NOSTRIL_L = 'M114.5 161.5 C115.5 163.5 117.3 164.2 118.7 163.6'
const NOSTRIL_R = mirror(NOSTRIL_L)
const MOUTH_L = 'M120 176.5 C116 182 109 182 105 177'
const MOUTH_R = mirror(MOUTH_L)
const WHISKERS_L =
  'M100 168 C86 161 70 157 50 156 M99 172 C84 168 66 167 44 169 M98 176 C84 175 66 178 46 183 M99 180 C86 182 70 189 54 199 M101 184 C90 189 78 198 66 211 M103 188 C95 195 88 205 82 219 M84 110 C78 102 72 96 64 90 M88 109 C84 100 80 94 74 86'
const WHISKERS_R = mirror(WHISKERS_L)
const WHISKER_SPOTS: ReadonlyArray<readonly [number, number]> = [
  [100, 170],
  [97, 176],
  [99, 182],
  [104, 186],
]

/* ------------------------------------------------------------------------------------------------
 * Fur. Short semi-transparent hair strokes scattered over the coat, generated once at module load
 * from a fixed seed so every render (and every instance on the page) gets the same coat.
 * ---------------------------------------------------------------------------------------------- */

interface FurField {
  count: number
  /** Box the hair roots are scattered in (left side of the face when `mirrored`). */
  x: number
  y: number
  w: number
  h: number
  /** Direction of growth at a root, in radians with y pointing down. */
  dir: (x: number, y: number) => number
  /** Hair length range. */
  min: number
  max: number
  /** Also grow an independent set on the right-hand side of the face. */
  mirrored?: boolean
}

/** Small deterministic PRNG (mulberry32). */
function rng(seed: number): () => number {
  let state = seed >>> 0
  return () => {
    state = (state + 0x6d2b79f5) >>> 0
    let t = state
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const num = (n: number) => n.toFixed(1)

function hair(x: number, y: number, angle: number, length: number, bend: number): string {
  const dx = Math.cos(angle)
  const dy = Math.sin(angle)
  const cx = x + dx * length * 0.5 - dy * length * bend
  const cy = y + dy * length * 0.5 + dx * length * bend
  return `M${num(x)} ${num(y)}Q${num(cx)} ${num(cy)} ${num(x + dx * length)} ${num(y + dy * length)}`
}

/** Two multi-subpath `d` strings (light and dark hairs, interleaved) covering the given fields. */
function growFur(fields: FurField[], seed: number): { light: string; dark: string } {
  const next = rng(seed)
  let light = ''
  let dark = ''
  let i = 0
  for (const field of fields) {
    for (const side of field.mirrored ? [1, -1] : [1]) {
      for (let n = 0; n < field.count; n += 1) {
        const x = field.x + next() * field.w
        const y = field.y + next() * field.h
        const angle = field.dir(x, y) + (next() - 0.5) * 0.5
        const length = field.min + next() * (field.max - field.min)
        const bend = (next() - 0.5) * 0.6
        const stroke =
          side === 1 ? hair(x, y, angle, length, bend) : hair(VIEWBOX - x, y, Math.PI - angle, length, -bend)
        if (i % 2 === 0) light += stroke
        else dark += stroke
        i += 1
      }
    }
  }
  return { light, dark }
}

const HEAD_FUR = growFur(
  [
    // forehead: grows upward, splaying away from the centre line
    { count: 70, x: 72, y: 82, w: 96, h: 36, dir: (x) => -Math.PI / 2 + ((x - 120) / 50) * 0.55, min: 5, max: 10 },
    // temples and cheeks: grows outward, sweeping down toward the jaw
    { count: 80, x: 44, y: 100, w: 48, h: 100, dir: (_x, y) => Math.PI + 0.35 - ((y - 100) / 100) * 1.25, min: 6, max: 12, mirrored: true },
    // nose bridge: short hairs growing down toward the muzzle
    { count: 16, x: 100, y: 120, w: 40, h: 30, dir: (x) => Math.PI / 2 + ((x - 120) / 24) * 0.5, min: 4, max: 7 },
  ],
  7,
)
const CHEST_FUR = growFur(
  [{ count: 70, x: 56, y: 200, w: 128, h: 40, dir: (x) => Math.PI / 2 + ((x - 120) / 64) * 0.45, min: 6, max: 12 }],
  11,
)

/* ------------------------------------------------------------------------------------------------
 * Component.
 * ---------------------------------------------------------------------------------------------- */

/**
 * The Caracal mascot: a caracal head and chest, front view, 240×240 user units. Every pose is a
 * CSS transform on a named group (see `.mascot` in styles.css); no per-frame React work.
 */
export function CaracalMascot({ mood = 'idle', tempo = null, size = 120, className, title }: CaracalMascotProps) {
  const reducedMotion = useReducedMotion()
  const svgRef = useRef<SVGSVGElement | null>(null)
  const [blinking, setBlinking] = useState(false)
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
  const id = (name: string) => `caracal-${uid}-${name}`
  const url = (name: string) => `url(#${id(name)})`

  // Blink at a random interval; happy eyes are already arcs, so they do not blink.
  useEffect(() => {
    if (reducedMotion || mood === 'happy') return
    let closeTimer = 0
    let openTimer = 0
    const schedule = () => {
      const wait = BLINK_MIN_MS + Math.random() * (BLINK_MAX_MS - BLINK_MIN_MS)
      closeTimer = window.setTimeout(() => {
        setBlinking(true)
        openTimer = window.setTimeout(() => {
          setBlinking(false)
          schedule()
        }, BLINK_HOLD_MS)
      }, wait)
    }
    schedule()
    return () => {
      window.clearTimeout(closeTimer)
      window.clearTimeout(openTimer)
      setBlinking(false)
    }
  }, [reducedMotion, mood])

  // Pupils follow the cursor by a few pixels on pointer devices (never on touch screens).
  useEffect(() => {
    if (reducedMotion) return
    if (typeof window.matchMedia !== 'function' || !window.matchMedia('(pointer: fine)').matches) return
    const svg = svgRef.current
    if (!svg) return
    let frame = 0
    let pointer: { x: number; y: number } | null = null

    const apply = () => {
      frame = 0
      if (!pointer) return
      const rect = svg.getBoundingClientRect()
      if (rect.width === 0) return
      const centerX = rect.left + rect.width / 2
      const centerY = rect.top + rect.height * 0.56
      const dx = pointer.x - centerX
      const dy = pointer.y - centerY
      const distance = Math.hypot(dx, dy)
      if (distance === 0) return
      const reach = Math.min(1, distance / PUPIL_REACH_PX)
      // Convert the on-screen travel to SVG user units so the cap holds at any rendered size.
      const range = (PUPIL_RANGE_PX * VIEWBOX) / rect.width
      const px = (dx / distance) * range * reach
      const py = (dy / distance) * range * reach
      svg.style.setProperty('--px', `${px.toFixed(2)}px`)
      svg.style.setProperty('--py', `${py.toFixed(2)}px`)
    }
    const onMove = (event: PointerEvent) => {
      pointer = { x: event.clientX, y: event.clientY }
      if (!frame) frame = window.requestAnimationFrame(apply)
    }
    window.addEventListener('pointermove', onMove, { passive: true })
    return () => {
      window.removeEventListener('pointermove', onMove)
      if (frame) window.cancelAnimationFrame(frame)
      svg.style.removeProperty('--px')
      svg.style.removeProperty('--py')
    }
  }, [reducedMotion])

  const classes = ['mascot', `mascot--${mood}`]
  if (blinking) classes.push('is-blinking')
  if (className) classes.push(className)
  const style = { '--beat': `${beatSeconds(tempo).toFixed(3)}s` } as CSSProperties

  /** One ear (drawn as the left ear; the right ear is this in a mirrored group). */
  const ear = (shaded: boolean): ReactNode => (
    <>
      <path d={EAR_BACK} fill={url('ear-back')} />
      <path d={EAR_OUTER_EDGE} fill="none" stroke="#7a6a5a" strokeWidth="1.4" opacity={shaded ? 0.2 : 0.45} />
      <path d={EAR_INNER} fill={url('ear-inner')} />
      <path d={EAR_INNER} fill={url('ear-deep')} />
      <ellipse cx="88" cy="100" rx="19" ry="9" fill="#2a1508" opacity="0.5" filter={url('soft')} />
      <path d={EAR_HAIRS_DARK} fill="none" stroke="#b58a5e" strokeWidth="1.3" strokeLinecap="round" opacity="0.5" />
      <path d={EAR_HAIRS_LIGHT} fill="none" stroke="#fff8ea" strokeWidth="1.2" strokeLinecap="round" opacity="0.8" />
      {shaded ? <path d={EAR_INNER} fill="#3a1c08" opacity="0.22" /> : null}
      <g fill="#100c0a">
        {TUFT.map((d) => (
          <path key={d} d={d} />
        ))}
      </g>
      <path d={TUFT_HAIRS} fill="none" stroke="#100c0a" strokeWidth="1.7" strokeLinecap="round" />
    </>
  )

  /** One open eye plus its squint arc; `eye`/`rim`/... are the left-eye paths or their mirrors. */
  const eye = (side: 'l' | 'r'): ReactNode => {
    const left = side === 'l'
    const cx = left ? EYE_CX : VIEWBOX - EYE_CX
    const eyePath = left ? EYE_L : EYE_R
    const lidX = left ? 64 : VIEWBOX - 64 - 54
    return (
      <g className="mascot__eye">
        <g className="mascot__open">
          <path d={eyePath} fill={url('sclera')} />
          <g clipPath={url(`eye-${side}`)}>
            <g className="mascot__pupil">
              <circle cx={cx} cy={EYE_CY} r="12" fill={url('iris')} />
              <circle cx={cx} cy={EYE_CY} r="12" fill="none" stroke="#6f4410" strokeWidth="1.2" opacity="0.7" />
              <circle cx={cx} cy={EYE_CY} r="5" fill="#120e0b" />
              <circle cx={cx - 3.8} cy={EYE_CY - 4} r="2.4" fill="#fff" opacity="0.95" />
              <circle cx={cx + 3.8} cy={EYE_CY + 4.2} r="1.1" fill="#fff" opacity="0.5" />
            </g>
            {/* shadow cast by the upper lid */}
            <rect x={lidX} y="113.5" width="54" height="16" fill={url('lid-shadow')} />
            <g className="mascot__lid">
              <rect x={lidX} y="89.5" width="54" height="32" fill={url('fur')} />
              <path d={`M${lidX} 121.1 L${lidX + 54} 121.1`} stroke="#1a120c" strokeWidth="1.8" />
            </g>
          </g>
          <path d={eyePath} fill="none" stroke="#1a120c" strokeWidth="1.8" strokeLinejoin="round" />
          <path d={left ? LINER_L : LINER_R} fill="#1a120c" />
        </g>
        <path
          className="mascot__squint"
          d={left ? SQUINT_L : SQUINT_R}
          fill="none"
          stroke="#1a120c"
          strokeWidth="3.2"
          strokeLinecap="round"
        />
      </g>
    )
  }

  return (
    <svg
      ref={svgRef}
      className={classes.join(' ')}
      style={style}
      width={size}
      height={size}
      viewBox={`0 0 ${VIEWBOX} ${VIEWBOX}`}
      role={title ? 'img' : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
      focusable="false"
    >
      <defs>
        {/* coat: sandy tawny with a reddish tint, lit from the top-left */}
        <radialGradient id={id('fur')} gradientUnits="userSpaceOnUse" cx="92" cy="112" r="150">
          <stop offset="0" stopColor="#efc385" />
          <stop offset="0.42" stopColor="#d9954a" />
          <stop offset="1" stopColor="#b8702e" />
        </radialGradient>
        <linearGradient id={id('sand')} gradientUnits="userSpaceOnUse" x1="0" y1="200" x2="0" y2="240">
          <stop offset="0" stopColor="#f8ecd6" />
          <stop offset="0.6" stopColor="#e8d2ad" />
          <stop offset="1" stopColor="#dcbf95" stopOpacity="0.1" />
        </linearGradient>
        <linearGradient id={id('cream')} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#fbf2e2" />
          <stop offset="1" stopColor="#eddcbe" />
        </linearGradient>
        {/* ears */}
        <linearGradient id={id('ear-back')} gradientUnits="userSpaceOnUse" x1="0" y1="24" x2="0" y2="108">
          <stop offset="0" stopColor="#2c2420" />
          <stop offset="0.5" stopColor="#161110" />
          <stop offset="1" stopColor="#0d0a09" />
        </linearGradient>
        <linearGradient id={id('ear-inner')} gradientUnits="userSpaceOnUse" x1="0" y1="40" x2="0" y2="106">
          <stop offset="0" stopColor="#f6e8cf" />
          <stop offset="0.55" stopColor="#ead1aa" />
          <stop offset="1" stopColor="#cda078" />
        </linearGradient>
        <radialGradient id={id('ear-deep')} gradientUnits="userSpaceOnUse" cx="90" cy="98" r="30">
          <stop offset="0" stopColor="#c48a6a" stopOpacity="0.6" />
          <stop offset="1" stopColor="#c48a6a" stopOpacity="0" />
        </radialGradient>
        {/* eyes */}
        <linearGradient id={id('sclera')} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#e9dcc2" />
          <stop offset="1" stopColor="#fbf6ea" />
        </linearGradient>
        <radialGradient id={id('iris')} cx="0.4" cy="0.36" r="0.66">
          <stop offset="0" stopColor="#f3c65e" />
          <stop offset="0.4" stopColor="#e8b24a" />
          <stop offset="0.85" stopColor="#b57a1c" />
          <stop offset="1" stopColor="#8d5c12" />
        </radialGradient>
        <linearGradient id={id('lid-shadow')} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0.5" stopColor="#2a1608" stopOpacity="0.45" />
          <stop offset="1" stopColor="#2a1608" stopOpacity="0" />
        </linearGradient>
        {/* nose */}
        <linearGradient id={id('nose')} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#c98a7b" />
          <stop offset="0.45" stopColor="#7b4a3a" />
          <stop offset="1" stopColor="#4a2a22" />
        </linearGradient>
        {/* lighting */}
        <radialGradient id={id('key')} gradientUnits="userSpaceOnUse" cx="88" cy="104" r="100">
          <stop offset="0" stopColor="#fff0d6" stopOpacity="0.32" />
          <stop offset="1" stopColor="#fff0d6" stopOpacity="0" />
        </radialGradient>
        <linearGradient id={id('shade')} gradientUnits="userSpaceOnUse" x1="112" y1="0" x2="192" y2="0">
          <stop offset="0" stopColor="#462008" stopOpacity="0" />
          <stop offset="1" stopColor="#462008" stopOpacity="0.34" />
        </linearGradient>
        <linearGradient id={id('lower')} gradientUnits="userSpaceOnUse" x1="0" y1="172" x2="0" y2="216">
          <stop offset="0" stopColor="#3c1905" stopOpacity="0" />
          <stop offset="1" stopColor="#3c1905" stopOpacity="0.28" />
        </linearGradient>
        <linearGradient id={id('rim')} gradientUnits="userSpaceOnUse" x1="172" y1="0" x2="194" y2="0">
          <stop offset="0" stopColor="#ffdeaa" stopOpacity="0" />
          <stop offset="1" stopColor="#ffdeaa" stopOpacity="0.5" />
        </linearGradient>
        <filter id={id('soft')} x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="2.4" />
        </filter>
        <filter id={id('softer')} x="-20%" y="-20%" width="140%" height="140%">
          <feGaussianBlur stdDeviation="1.1" />
        </filter>
        <clipPath id={id('eye-l')}>
          <path d={EYE_L} />
        </clipPath>
        <clipPath id={id('eye-r')}>
          <path d={EYE_R} />
        </clipPath>
        <clipPath id={id('coat')}>
          <path d={HEAD} />
          <path d={RUFF_L} />
          <path d={RUFF_R} />
        </clipPath>
        <clipPath id={id('chest')}>
          <path d={CHEST} />
        </clipPath>
      </defs>

      <g className="mascot__body">
        {/* chest and throat */}
        <path d={CHEST} fill={url('fur')} />
        <g clipPath={url('chest')} fill="none" strokeLinecap="round" strokeWidth="1.3">
          <path d={CHEST_FUR.light} stroke="#f5d9ae" opacity="0.36" />
          <path d={CHEST_FUR.dark} stroke="#8f4f1c" opacity="0.26" />
        </g>
        <path d={THROAT} fill={url('sand')} filter={url('softer')} />
        <path
          d="M108 214 C108 224 110 230 112 236 M120 216 C120 226 120 232 120 238 M132 214 C132 224 130 230 128 236"
          fill="none"
          stroke="#c9a677"
          strokeWidth="1.2"
          strokeLinecap="round"
          opacity="0.45"
        />
        <ellipse cx="120" cy="211" rx="38" ry="6.5" fill="#2b1406" opacity="0.6" filter={url('soft')} />

        <g className="mascot__head">
          {/* ears: tall, black-backed, black-tufted — the caracal's signature */}
          <g className="mascot__ear mascot__ear--l">{ear(false)}</g>
          <g transform="matrix(-1 0 0 1 240 0)">
            <g className="mascot__ear mascot__ear--r">{ear(true)}</g>
          </g>

          {/* coat: cheek ruffs, head, hair strokes */}
          <path d={RUFF_L} fill={url('fur')} />
          <path d={RUFF_R} fill={url('fur')} />
          <path d={HEAD} fill={url('fur')} />
          <g clipPath={url('coat')} fill="none" strokeLinecap="round" strokeWidth="1.3">
            <path d={HEAD_FUR.light} stroke="#f5d9ae" opacity="0.36" />
            <path d={HEAD_FUR.dark} stroke="#8f4f1c" opacity="0.26" />
          </g>

          {/* pale markings: cheeks, eye surrounds, muzzle, chin */}
          <g fill="#f4e6cc" filter={url('soft')}>
            <ellipse cx="72" cy="182" rx="17" ry="13" opacity="0.4" />
            <ellipse cx="168" cy="182" rx="17" ry="13" opacity="0.3" />
            <ellipse cx="84" cy="155" rx="20" ry="8" opacity="0.42" />
            <ellipse cx="156" cy="155" rx="20" ry="8" opacity="0.34" />
          </g>
          <g fill="#f6ead2" filter={url('softer')}>
            <path d={EYE_GLOW_L} opacity="0.55" />
            <path d={EYE_GLOW_R} opacity="0.5" />
          </g>
          <path d={BRIDGE} fill="#a85f22" opacity="0.26" />
          <path d="M116.5 124 C118.5 134 118.5 144 117.5 153" fill="none" stroke="#f3cd96" strokeWidth="3" strokeLinecap="round" opacity="0.32" />
          <path d={PAD_L} fill={url('cream')} />
          <path d={PAD_R} fill={url('cream')} />
          <path d={CHIN} fill={url('cream')} />
          <g fill="#7a4a22" filter={url('soft')}>
            <ellipse cx="104" cy="187" rx="13" ry="4" opacity="0.3" />
            <ellipse cx="136" cy="187" rx="13" ry="4" opacity="0.34" />
            <ellipse cx="120" cy="207" rx="14" ry="3.5" opacity="0.3" />
          </g>

          {/* forehead stripe */}
          <g fill="none" stroke="#3a2010" strokeLinecap="round">
            <path d="M120 84 C119.5 94 119.5 106 120 116" strokeWidth="2.6" opacity="0.22" />
            <path d="M112 88 C111 98 111.5 108 112.5 116" strokeWidth="1.8" opacity="0.1" />
            <path d="M128 88 C129 98 128.5 108 127.5 116" strokeWidth="1.8" opacity="0.1" />
          </g>

          {/* lighting: key light top-left, shadow on the right and under the cheeks, rim light */}
          <g clipPath={url('coat')}>
            <rect x="0" y="0" width={VIEWBOX} height={VIEWBOX} fill={url('key')} />
            <rect x="0" y="0" width={VIEWBOX} height={VIEWBOX} fill={url('shade')} />
            <rect x="0" y="0" width={VIEWBOX} height={VIEWBOX} fill={url('lower')} />
            <rect x="0" y="0" width={VIEWBOX} height={VIEWBOX} fill={url('rim')} />
          </g>

          {/* face markings: white eye rims, brow spots, tear lines */}
          <path d={EYE_RIM_L} fill="#f7ecd6" opacity="0.95" />
          <path d={EYE_RIM_R} fill="#f7ecd6" opacity="0.9" />
          <path d={BROW_L} fill="#1f1510" opacity="0.76" />
          <path d={BROW_R} fill="#1f1510" opacity="0.76" />
          <g fill="none" stroke="#1c1310" strokeLinecap="round">
            <path d={TEAR_L} strokeWidth="4.2" opacity="0.22" />
            <path d={TEAR_R} strokeWidth="4.2" opacity="0.22" />
            <path d={TEAR_L} strokeWidth="2.3" opacity="0.9" />
            <path d={TEAR_R} strokeWidth="2.3" opacity="0.9" />
            <path d={BROW_LINE_L} strokeWidth="1.6" opacity="0.45" />
            <path d={BROW_LINE_R} strokeWidth="1.6" opacity="0.45" />
          </g>

          {eye('l')}
          {eye('r')}

          {/* nose and mouth */}
          <path d={NOSE} fill={url('nose')} />
          <path d={NOSE_SHINE} fill="#e2ab9b" opacity="0.8" />
          <g fill="none" stroke="#3d1f18" strokeWidth="1.6" strokeLinecap="round">
            <path d={NOSTRIL_L} />
            <path d={NOSTRIL_R} />
          </g>
          <g fill="none" stroke="#3a2418" strokeLinecap="round" opacity="0.9">
            <path d="M120 171 L120 176.5" strokeWidth="1.5" />
            <path d={MOUTH_L} strokeWidth="1.6" />
            <path d={MOUTH_R} strokeWidth="1.6" />
          </g>
          <g fill="#6b4a2a" opacity="0.55">
            {WHISKER_SPOTS.map(([x, y]) => (
              <circle key={`${x}-${y}`} cx={x} cy={y} r="1.1" />
            ))}
            {WHISKER_SPOTS.map(([x, y]) => (
              <circle key={`${x}-${y}-r`} cx={VIEWBOX - x} cy={y} r="1.1" />
            ))}
          </g>

          {/* whiskers */}
          <g fill="none" stroke="#fff8ec" strokeWidth="1.2" strokeLinecap="round" opacity="0.72">
            <path d={WHISKERS_L} />
            <path d={WHISKERS_R} />
          </g>
        </g>
      </g>
    </svg>
  )
}
