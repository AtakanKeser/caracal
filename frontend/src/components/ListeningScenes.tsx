import { useId } from 'react'
import { SendIcon } from './Icons'

const SCENES = [
  {
    id: 'after-hours',
    title: 'After hours',
    note: 'Slow grooves. Lights low.',
    tag: 'VOL. 01',
    prompt: 'Play a mellow late-night mix of jazz and soul',
  },
  {
    id: 'headspace',
    title: 'Headspace',
    note: 'Less noise. More focus.',
    tag: 'VOL. 02',
    prompt: 'Play calm instrumental music for deep focus, no vocals',
  },
  {
    id: 'off-duty',
    title: 'Off duty',
    note: 'A little rhythm goes a long way.',
    tag: 'VOL. 03',
    prompt: 'Play upbeat funk and disco with warm bass and a good groove',
  },
] as const

/** Original sleeve illustrations for actual, one-touch listening directions. */
export function ListeningScenes({ busy, onSelect }: { busy: boolean; onSelect: (prompt: string) => void }) {
  const headingId = useId()
  return (
    <section className="listening-scenes" aria-labelledby={headingId}>
      <div className="section-heading">
        <h2 id={headingId}>Take a different turn.</h2>
        <span>THREE WAYS IN</span>
      </div>
      <div className="scene-grid">
        {SCENES.map((scene) => (
          <button
            type="button"
            className={`scene scene--${scene.id}`}
            key={scene.id}
            onClick={() => onSelect(scene.prompt)}
            disabled={busy}
            aria-label={`Listen to ${scene.title}: ${scene.note}`}
          >
            <div className="scene__art" aria-hidden="true">
              <span className="scene__edition">
                CARACAL SELECTS <span>{scene.tag}</span>
              </span>
              {scene.id === 'after-hours' ? (
                <div className="scene__orbits">
                  <i />
                  <i />
                  <i />
                  <i />
                  <SleepingCaracal />
                </div>
              ) : scene.id === 'headspace' ? (
                <div className="scene__windows">
                  <i />
                  <i />
                  <i />
                  <i />
                  <PerchedCaracal />
                </div>
              ) : (
                <div className="scene__sun">
                  <i />
                  <i />
                  <i />
                  <i />
                  <i />
                  <StrollingCaracal />
                </div>
              )}
              <span className="scene__title">{scene.title}</span>
              <span className="scene__play">
                <SendIcon size={21} />
              </span>
            </div>
            <span className="scene__note">
              {scene.note}
              <span aria-hidden="true">↗</span>
            </span>
          </button>
        ))}
      </div>
    </section>
  )
}

/** Asleep on the top record, ears still up. Drawn in the filled disc's own box. */
function SleepingCaracal() {
  return (
    <svg className="scene__caracal" viewBox="0 0 120 64" aria-hidden="true" focusable="false">
      <g transform="translate(-2 1)" fill="currentColor">
        <path d="M34 47C25 47 23 36 30 30C38 23 58 22 70 26C78 29 82 36 82 47Z" />
        <ellipse cx="85" cy="35" rx="9" ry="8" />
        <ellipse cx="92.5" cy="38.5" rx="4.2" ry="3.4" />
        <path
          d="M76.5 31 77.5 16.5 84 27.5ZM84.5 27 91 15.5 93.5 31.5Z"
          stroke="currentColor"
          strokeWidth="1.2"
          strokeLinejoin="round"
        />
        <rect x="80" y="42.5" width="21" height="4.8" rx="2.4" />
        <g fill="none" stroke="currentColor" strokeLinecap="round">
          <path d="M77.5 16.5 76.6 10M91 15.5 92.4 9.5" strokeWidth="1.5" />
          <path d="M30 44.5C27 51 39 52 50 50" strokeWidth="4.4" />
        </g>
        <path className="scene__cut" d="M29 45C27 37 33 30 44 31M84.5 34.5Q87.5 36.5 90.5 34.5" strokeWidth="1.1" strokeLinecap="round" />
      </g>
    </svg>
  )
}

const PERCH = 'M12 98C3 98 2 84 8 74C12 66 17 58 21 48C23 42 25 38 27 34C24 31 23.5 26 25 22L24.5 6L30.5 17L34.5 5.5L37.5 19C40 20.5 42.5 23 44 26.5C44.5 28 43.5 30 41.5 30.5C40.5 32.5 39.5 33.5 38 34C40 40 41 46 41 52L42 94C45 94.5 46.5 96 46 98Z'
const PERCH_TUFTS = 'M24.5 6 23.5 -1M34.5 5.5 35 -1.5'
const PERCH_TAIL = 'M12 97.5C5 98.5 0 95 1 89'

/** Sitting still on the top of an arch, cut out of the lines that pass behind it. */
function PerchedCaracal() {
  return (
    <svg
      className="scene__caracal"
      viewBox="-2 -4 52 102.5"
      preserveAspectRatio="xMidYMax meet"
      aria-hidden="true"
      focusable="false"
    >
      <g className="scene__cut" strokeLinecap="round" strokeLinejoin="round">
        <path d={PERCH} strokeWidth="3.2" />
        <path d={PERCH_TUFTS} strokeWidth="4.4" />
        <path d={PERCH_TAIL} strokeWidth="7" />
      </g>
      <g fill="none" stroke="currentColor" strokeLinecap="round">
        <path d={PERCH_TUFTS} strokeWidth="1.4" />
        <path d={PERCH_TAIL} strokeWidth="4" />
      </g>
      <path d={PERCH} fill="currentColor" />
    </svg>
  )
}

/** Clocked out and strolling across the sun: tufted ears up, short tail down. */
function StrollingCaracal() {
  return (
    <svg
      className="scene__caracal"
      viewBox="0 -12 100 76"
      preserveAspectRatio="xMidYMax meet"
      aria-hidden="true"
      focusable="false"
    >
      <g fill="currentColor">
        <path d="M22 29C21 21 29 18.5 38 19.5C50 21 62 21.5 71 21.5C79 21.5 83 28 82 34C81 39 76 41 70 40C58 39 44 41 34 40C26 39 22.5 35 22 29Z" />
        <path d="M70 23C76 20 81 19 85 19L88 31C84 33 79 36 75 38Z" />
        <ellipse cx="86" cy="25" rx="8" ry="7" />
        <ellipse cx="93" cy="27.5" rx="4" ry="3.4" />
        <path
          d="M79.5 21 79 9 85.5 18.5ZM84.5 18.5 88 8 91.5 21Z"
          stroke="currentColor"
          strokeWidth="1.2"
          strokeLinejoin="round"
        />
        <path d="M23.5 24C17 25.5 14 32 14.3 41C14.4 43.5 18 43.5 18.1 41C18.3 34 20.5 30.5 25.5 30Z" />
      </g>
      <g fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round">
        <path d="M79 9 78 3.5M88 8 88 2.5" strokeWidth="1.3" />
        <path d="M73 34 76.5 47 79 57.5" strokeWidth="4.6" />
        <path d="M66 35 64.5 47 61.5 57.5" strokeWidth="4" />
        <path d="M30 29 33.5 42" strokeWidth="9" />
        <path d="M33.5 42 26.5 49 24 57.5" strokeWidth="4.2" />
        <path d="M38 33 41 45 42 57.5" strokeWidth="4" />
      </g>
    </svg>
  )
}
