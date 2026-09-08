import { CaracalSilhouette } from './Decor'

/**
 * The fixed backdrop behind the page: three slow gradient blobs (accent, sand, plum), a faint
 * caracal watermark bottom-right and a film-grain overlay on top. Purely decorative.
 */
export function Ambience() {
  return (
    <>
      <div className="ambience" aria-hidden="true">
        <span className="ambience__blob ambience__blob--a" />
        <span className="ambience__blob ambience__blob--b" />
        <span className="ambience__blob ambience__blob--c" />
        <CaracalSilhouette className="ambience__watermark" />
      </div>
      <div className="grain" aria-hidden="true" />
    </>
  )
}
