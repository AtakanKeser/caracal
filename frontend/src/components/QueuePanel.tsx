import type { CSSProperties } from 'react'
import { pluralize } from '../lib/format'
import type { QueueItem } from '../types'
import { TailSpinner } from './Decor'

interface QueuePanelProps {
  items: QueueItem[]
  loading: boolean
  coldStart: boolean
  onJump: (index: number) => void
}

export function QueuePanel({ items, loading, coldStart, onJump }: QueuePanelProps) {
  return (
    <aside className="card queue" aria-label="Up next">
      <div className="queue__head">
        <h2 className="section-title">Up next</h2>
        <span className="muted small">{pluralize(items.length, 'track')}</span>
      </div>

      {coldStart && <p className="queue__hint">Cold start: picks sharpen as you like, skip and chat.</p>}

      {items.length === 0 ? (
        <p className="muted queue__empty loading-line">
          {loading && <TailSpinner size={16} />}
          {loading ? 'Loading picks…' : 'Nothing queued yet.'}
        </p>
      ) : (
        <ol className="queue__list">
          {items.map((item, index) => (
            <li key={`${item.track.id}-${index}`} style={{ '--i': index } as CSSProperties}>
              <button
                type="button"
                className="queue__item"
                onClick={() => onJump(index)}
                title="Play this now"
              >
                <span className="queue__idx" aria-hidden="true">
                  {index + 1}
                </span>
                <span className="queue__body">
                  <span className="queue__name">
                    {item.track.name}
                    {item.explore && (
                      <span className="pill pill--explore" title="A deliberate detour outside your usual genres">
                        detour
                      </span>
                    )}
                  </span>
                  <span className="queue__artist">
                    {item.track.primary_artist}
                    {item.track.year > 0 ? ` · ${item.track.year}` : ''}
                  </span>
                  {item.reason && <span className="queue__reason">{item.reason}</span>}
                </span>
              </button>
            </li>
          ))}
        </ol>
      )}
    </aside>
  )
}
