import { useEffect, useId, useRef, useState, type CSSProperties } from 'react'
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

const HEAD =
  'M120 76 C152 76 184 92 190 120 C197 152 180 186 154 199 C141 205 130 208 120 208 C110 208 99 205 86 199 C60 186 43 152 50 120 C56 92 88 76 120 76Z'
const EAR_BACK = 'M60 110 C54 84 47 52 52 22 C74 36 94 60 108 88 Z'
const EAR_INNER = 'M68 104 C62 84 58 60 61 38 C76 51 90 68 100 90 Z'
const EAR_TUFT = 'M45 34 C44 24 40 15 32 6 C42 12 51 20 56 30 C57 20 61 11 67 4 C64 14 62 24 61 34 Z'
const EYE_LEFT = 'M76 134 C82 119 106 119 112 134 C106 149 82 149 76 134Z'
const EYE_RIGHT = 'M128 134 C134 119 158 119 164 134 C158 149 134 149 128 134Z'

/**
 * The Caracal mascot: a stylised caracal head, front view, 240×240 user units. Every pose is a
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
        <linearGradient id={id('fur')} gradientUnits="userSpaceOnUse" x1="120" y1="20" x2="120" y2="240">
          <stop offset="0" stopColor="#f2a955" />
          <stop offset="0.55" stopColor="#e2953f" />
          <stop offset="1" stopColor="#c4742a" />
        </linearGradient>
        <linearGradient id={id('ear')} gradientUnits="userSpaceOnUse" x1="0" y1="20" x2="0" y2="110">
          <stop offset="0" stopColor="#6e3a14" />
          <stop offset="1" stopColor="#c77f33" />
        </linearGradient>
        <linearGradient id={id('inner')} gradientUnits="userSpaceOnUse" x1="0" y1="30" x2="0" y2="100">
          <stop offset="0" stopColor="#e2a57e" />
          <stop offset="1" stopColor="#f3d9b6" />
        </linearGradient>
        <linearGradient id={id('sand')} gradientUnits="userSpaceOnUse" x1="120" y1="140" x2="120" y2="240">
          <stop offset="0" stopColor="#f6e2bd" />
          <stop offset="1" stopColor="#dcb273" />
        </linearGradient>
        <radialGradient id={id('shine')} gradientUnits="userSpaceOnUse" cx="96" cy="96" r="84">
          <stop offset="0" stopColor="#fff5e0" stopOpacity="0.22" />
          <stop offset="1" stopColor="#fff5e0" stopOpacity="0" />
        </radialGradient>
        <clipPath id={id('eye-l')}>
          <path d={EYE_LEFT} />
        </clipPath>
        <clipPath id={id('eye-r')}>
          <path d={EYE_RIGHT} />
        </clipPath>
      </defs>

      <g className="mascot__body">
        {/* cream chest */}
        <path
          d="M82 192 C96 210 144 210 158 192 C164 214 146 230 120 230 C94 230 76 214 82 192Z"
          fill={url('sand')}
        />

        <g className="mascot__head">
          {/* ears: tall, black-tufted — the caracal's signature */}
          <g className="mascot__ear mascot__ear--l">
            <path d={EAR_BACK} fill={url('ear')} />
            <path d={EAR_INNER} fill={url('inner')} />
            <path d={EAR_TUFT} fill="#17130f" />
          </g>
          <g transform="matrix(-1 0 0 1 240 0)">
            <g className="mascot__ear mascot__ear--r">
              <path d={EAR_BACK} fill={url('ear')} />
              <path d={EAR_INNER} fill={url('inner')} />
              <path d={EAR_TUFT} fill="#17130f" />
            </g>
          </g>

          {/* head */}
          <path d={HEAD} fill={url('fur')} />
          <path d={HEAD} fill={url('shine')} />
          {/* slightly darker nose bridge */}
          <path
            d="M111 116 C116 126 116 140 113 152 L127 152 C124 140 124 126 129 116 C124 112 116 112 111 116Z"
            fill="#8a4a1a"
            opacity="0.14"
          />
          {/* cream muzzle */}
          <path
            d="M88 156 C92 146 108 143 120 149 C132 143 148 146 152 156 C156 172 146 190 120 194 C94 190 84 172 88 156Z"
            fill={url('sand')}
          />
          {/* brow marks and tear lines */}
          <g stroke="#3a2418" strokeLinecap="round" fill="none">
            <path d="M82 116 C87 111 94 109 101 111" strokeWidth="2.2" opacity="0.42" />
            <path d="M158 116 C153 111 146 109 139 111" strokeWidth="2.2" opacity="0.42" />
            <path d="M105 141 C109 147 112 152 114 157" strokeWidth="2.4" opacity="0.26" />
            <path d="M135 141 C131 147 128 152 126 157" strokeWidth="2.4" opacity="0.26" />
          </g>

          {/* left eye */}
          <g className="mascot__eye">
            <g className="mascot__open">
              <path d={EYE_LEFT} fill="#f4e6c6" />
              <g clipPath={url('eye-l')}>
                <g className="mascot__pupil">
                  <ellipse cx="95" cy="134.5" rx="7.5" ry="9" fill="#17130f" />
                  <circle cx="91" cy="130" r="2.6" fill="#fff" opacity="0.92" />
                  <circle cx="98.5" cy="138.5" r="1.2" fill="#fff" opacity="0.5" />
                </g>
                <rect className="mascot__lid" x="72" y="94" width="44" height="27" fill={url('fur')} />
              </g>
              <path d={EYE_LEFT} fill="none" stroke="#2a1a10" strokeWidth="1.6" />
              <path d="M76 134 C72 132 69 131 65 129.5" stroke="#2a1a10" strokeWidth="2" strokeLinecap="round" fill="none" />
            </g>
            <path
              className="mascot__squint"
              d="M78 138 C84 125 104 125 110 138"
              fill="none"
              stroke="#2a1a10"
              strokeWidth="3.4"
              strokeLinecap="round"
            />
          </g>

          {/* right eye */}
          <g className="mascot__eye">
            <g className="mascot__open">
              <path d={EYE_RIGHT} fill="#f4e6c6" />
              <g clipPath={url('eye-r')}>
                <g className="mascot__pupil">
                  <ellipse cx="145" cy="134.5" rx="7.5" ry="9" fill="#17130f" />
                  <circle cx="141" cy="130" r="2.6" fill="#fff" opacity="0.92" />
                  <circle cx="148.5" cy="138.5" r="1.2" fill="#fff" opacity="0.5" />
                </g>
                <rect className="mascot__lid" x="124" y="94" width="44" height="27" fill={url('fur')} />
              </g>
              <path d={EYE_RIGHT} fill="none" stroke="#2a1a10" strokeWidth="1.6" />
              <path d="M164 134 C168 132 171 131 175 129.5" stroke="#2a1a10" strokeWidth="2" strokeLinecap="round" fill="none" />
            </g>
            <path
              className="mascot__squint"
              d="M130 138 C136 125 156 125 162 138"
              fill="none"
              stroke="#2a1a10"
              strokeWidth="3.4"
              strokeLinecap="round"
            />
          </g>

          {/* nose and mouth */}
          <path
            d="M112 157 C115 153.5 125 153.5 128 157 C126.5 163 123 167 120 168.5 C117 167 113.5 163 112 157Z"
            fill="#3a2418"
          />
          <path
            d="M115.5 156.5 C117 155.5 119 155.5 120.5 156"
            stroke="#fff"
            strokeWidth="1.4"
            strokeLinecap="round"
            opacity="0.35"
            fill="none"
          />
          <path
            d="M120 168.5 L120 173 M120 173 C116 179 109 179 105 175 M120 173 C124 179 131 179 135 175"
            stroke="#3a2418"
            strokeWidth="2"
            strokeLinecap="round"
            fill="none"
            opacity="0.85"
          />

          {/* whiskers */}
          <g stroke="#fff4dd" strokeWidth="1.5" strokeLinecap="round" fill="none" opacity="0.5">
            <path d="M94 166 C82 163 70 161 58 162" />
            <path d="M94 172 C82 173 70 176 60 181" />
            <path d="M96 178 C86 183 78 188 70 195" />
            <path d="M146 166 C158 163 170 161 182 162" />
            <path d="M146 172 C158 173 170 176 180 181" />
            <path d="M144 178 C154 183 162 188 170 195" />
          </g>
        </g>
      </g>
    </svg>
  )
}
