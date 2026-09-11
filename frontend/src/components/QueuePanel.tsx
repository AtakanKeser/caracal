import { useId, type CSSProperties } from 'react'
import { formatTime, pluralize } from '../lib/format'
import type { QueueItem } from '../types'
import { PlayIcon } from './Icons'

interface QueuePanelProps {
  items: QueueItem[]
  loading: boolean
  coldStart: boolean
  onJump: (index: number) => void
}

const SLEEVE_PALETTES = [
  ['#d5d5b5', '#47533d'],
  ['#d5dcec', '#3659a0'],
  ['#e5c5b3', '#904f37'],
  ['#d6cadb', '#68516e'],
  ['#e6dba9', '#8a7236'],
  ['#c4d4cf', '#3b665a'],
] as const

/** Small, consistent sleeve designs without another image request for every track. */
function TrackSleeve({ trackId }: { trackId: string }) {
  let hash = 0
  for (let index = 0; index < trackId.length; index += 1) hash = (hash * 31 + trackId.charCodeAt(index)) >>> 0
  const palette = SLEEVE_PALETTES[hash % SLEEVE_PALETTES.length]!
  const pattern = Math.floor(hash / SLEEVE_PALETTES.length) % 3
  return (
    <span className="next-sleeve" style={{ '--sleeve-paper': palette[0], '--sleeve-ink': palette[1] } as CSSProperties} aria-hidden="true">
      <svg viewBox="0 0 44 44" fill="none">
        {pattern === 0 ? (
          <><circle cx="29" cy="27" r="23" fill="currentColor" /><circle cx="29" cy="27" r="12" stroke="var(--sleeve-paper)" strokeWidth="1" /><circle cx="29" cy="27" r="3" fill="var(--sleeve-paper)" /><path d="M5 7h16M5 10h10" stroke="currentColor" strokeWidth="1.5" /></>
        ) : pattern === 1 ? (
          <><path d="M-8 31 22 1l30 30M-8 41 22 11l30 30M-8 51l30-30 30 30" stroke="currentColor" strokeWidth="5" /><circle cx="35" cy="8" r="3" fill="currentColor" /></>
        ) : (
          <><circle cx="17" cy="20" r="12" fill="currentColor" /><circle cx="28" cy="25" r="12" stroke="currentColor" strokeWidth="2" /><path d="M6 38h19M6 40h12" stroke="currentColor" /></>
        )}
      </svg>
    </span>
  )
}

export function QueuePanel({ items, loading, coldStart, onJump }: QueuePanelProps) {
  const headingId = useId()
  return (
    <aside className="queue next-panel" aria-labelledby={headingId}>
      <div className="next-panel__head">
        <h2 id={headingId}>Up next<span aria-hidden="true">↗</span></h2>
        <span className="next-panel__count">{pluralize(items.length, 'track')}</span>
      </div>

      <p className="next-panel__intro">{coldStart ? 'A first selection. Your taste takes it from here.' : 'A few familiar favorites. A few new finds.'}</p>

      {items.length === 0 ? (
        <div className="next-panel__empty">
          {loading ? (
            <>
              <p role="status">Putting together your next selections…</p>
              <div className="next-panel__skeletons" aria-hidden="true">
                {[0, 1, 2, 3].map((index) => <div key={index} className="next-panel__skeleton"><span /><div><i /><i /></div></div>)}
              </div>
            </>
          ) : (
            <><span className="next-panel__empty-record" aria-hidden="true">◎</span><h3>A little room for discovery.</h3><p>Make a request or refresh your picks to find what comes next.</p></>
          )}
        </div>
      ) : (
        <ol className="next-panel__list">
          {items.map((item, index) => (
            <li key={`${item.track.id}-${index}`}>
              <button
                type="button"
                className="next-track"
                onClick={() => onJump(index)}
                aria-label={`Play ${item.track.name} by ${item.track.primary_artist}${item.explore ? ', a discovery pick' : ''}`}
                title={`${item.track.name} — ${item.track.primary_artist}${item.reason ? ` · ${item.reason}` : ''}`}
              >
                <span className="next-track__position" aria-hidden="true">
                  <span>{String(index + 1).padStart(2, '0')}</span>
                  <PlayIcon size={15} />
                </span>
                <TrackSleeve trackId={item.track.id} />
                <span className="next-track__body">
                  <span className="next-track__name">{item.track.name}</span>
                  <span className="next-track__artist">
                    {item.track.primary_artist}
                    {item.track.year > 0 ? ` · ${item.track.year}` : ''}
                  </span>
                  {item.explore ? (
                    <span className="next-track__discovery"><span aria-hidden="true">◇</span> Discovery{item.reason && <span className="next-track__reason"> · {item.reason}</span>}</span>
                  ) : item.reason ? <span className="next-track__reason">{item.reason}</span> : null}
                </span>
                <span className="next-track__duration">{item.track.duration_ms > 0 ? formatTime(item.track.duration_ms / 1000) : '—'}</span>
              </button>
            </li>
          ))}
        </ol>
      )}
      <div className="next-panel__foot">
        {loading && items.length > 0 ? (
          <span className="next-panel__refreshing" role="status"><span className="request-panel__spinner" aria-hidden="true" />Refreshing the rotation…</span>
        ) : (
          <p><span aria-hidden="true">◇</span> A discovery steps outside your usual sound.</p>
        )}
      </div>
    </aside>
  )
}
