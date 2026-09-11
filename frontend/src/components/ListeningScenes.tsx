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
                </div>
              ) : scene.id === 'headspace' ? (
                <div className="scene__windows">
                  <i />
                  <i />
                  <i />
                  <i />
                </div>
              ) : (
                <div className="scene__sun">
                  <i />
                  <i />
                  <i />
                  <i />
                  <i />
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
