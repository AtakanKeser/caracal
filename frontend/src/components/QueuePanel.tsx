import { useId } from 'react'
import { formatTime, pluralize } from '../lib/format'
import type { QueueItem } from '../types'
import { PlayIcon } from './Icons'

interface QueuePanelProps {
  items: QueueItem[]
  loading: boolean
  coldStart: boolean
  /** A set put aside in this visit: how many songs, and the time it was put aside. */
  keeping?: { count: number; time: string } | null
  onJump: (index: number) => void
}

export function QueuePanel({ items, loading, coldStart, keeping = null, onJump }: QueuePanelProps) {
  const headingId = useId()
  return (
    <section className="queue next-panel" aria-labelledby={headingId}>
      <h2 className="listening-panel-sr-only" id={headingId}>
        Upcoming tracks
      </h2>
      <div className="next-panel__intro">
        <span>{pluralize(items.length, 'track')}</span>
        {loading && items.length > 0 ? (
          <span className="next-panel__refreshing" role="status">
            <span className="listening-panel-spinner" aria-hidden="true" />
            Updating
          </span>
        ) : (
          <span>Play any track next</span>
        )}
      </div>

      {items.length === 0 ? (
        <div className="next-panel__empty">
          {loading ? (
            <>
              <p role="status">Finding your next selections…</p>
              <div className="next-panel__skeletons" aria-hidden="true">
                {[0, 1, 2, 3].map((index) => (
                  <div key={index} className="next-panel__skeleton">
                    <span />{' '}
                    <div>
                      <i />
                      <i />
                    </div>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <>
              <h3>Your next track starts with a request.</h3>
              <p>Open Requests to choose a song, artist, or direction.</p>
            </>
          )}
        </div>
      ) : (
        <ol className="next-panel__list">
          {items.map((item, index) => (
            <li key={item.track.id} className="next-track-row">
              <button
                type="button"
                className="next-track"
                onClick={() => onJump(index)}
                aria-label={`Play ${item.track.name} by ${item.track.primary_artist} now${item.explore ? (item.explore_kind === 'wildcard' ? ', a wildcard' : ', a discovery pick') : ''}`}
                title={`Play now: ${item.track.name} — ${item.track.primary_artist}`}
              >
                <span className="next-track__position" aria-hidden="true">
                  {String(index + 1).padStart(2, '0')}
                </span>
                <span className="next-track__body">
                  <span className="next-track__name">{item.track.name}</span>
                  <span className="next-track__artist">{item.track.primary_artist}</span>
                  <span className="next-track__meta">
                    {item.track.duration_ms > 0 && <span>{formatTime(item.track.duration_ms / 1000)}</span>}
                    {item.explore && (
                      <span className="next-track__discovery">
                        {item.explore_kind === 'wildcard' ? 'Wildcard' : 'New territory'}
                      </span>
                    )}
                  </span>
                </span>
                <span className="next-track__play" aria-hidden="true">
                  <PlayIcon size={17} />
                </span>
              </button>
              <details className="next-track__details">
                <summary
                  onKeyDown={(event) => {
                    if (event.key === ' ' || event.key === 'Enter') event.stopPropagation()
                  }}
                >
                  {item.reason || item.explore ? 'Why this?' : 'Track details'}
                  <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
                    <path d="m3 4.5 3 3 3-3" stroke="currentColor" strokeWidth="1.4" />
                  </svg>
                </summary>
                <div className="next-track__detail-body">
                  {item.reason && <p className="next-track__reason">{item.reason}</p>}
                  {item.explore && (
                    <p className="next-track__exploration">
                      {item.explore_kind === 'wildcard'
                        ? 'Keeping it or skipping it tells the DJ something it could not have guessed.'
                        : 'A discovery outside your usual genres.'}
                    </p>
                  )}
                  <p className="next-track__detail-name">{item.track.name}</p>
                  <p>
                    {item.track.artists.length ? item.track.artists.join(', ') : item.track.primary_artist}
                  </p>
                  <dl>
                    {item.track.year > 0 && (
                      <div>
                        <dt>Released</dt>
                        <dd>{item.track.year}</dd>
                      </div>
                    )}
                    {item.track.duration_ms > 0 && (
                      <div>
                        <dt>Length</dt>
                        <dd>{formatTime(item.track.duration_ms / 1000)}</dd>
                      </div>
                    )}
                  </dl>
                  {item.track.genres.length > 0 && (
                    <p className="next-track__genres">{item.track.genres.slice(0, 3).join(' · ')}</p>
                  )}
                </div>
              </details>
            </li>
          ))}
        </ol>
      )}
      {coldStart && items.length > 0 && (
        <p className="next-panel__foot">
          These are your first selections. Likes and skips help shape the next ones.
        </p>
      )}
      {keeping && (
        <p className="next-panel__foot">
          {pluralize(keeping.count, 'song')} put aside for next time{keeping.time ? ` · ${keeping.time}` : ''}
        </p>
      )}
    </section>
  )
}
