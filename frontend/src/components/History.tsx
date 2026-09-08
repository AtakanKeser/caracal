import { useEffect, useState, type CSSProperties } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { formatRelative } from '../lib/format'
import { toast } from '../lib/toast'
import type { HistoryEntry, ProfileStats } from '../types'
import { TailSpinner } from './Decor'
import { CloseIcon, HeartIcon, ThumbsDownIcon } from './Icons'

interface HistoryProps {
  profileId: string
  stats: ProfileStats
  onClose: () => void
}

function FeedbackMark({ feedback }: { feedback: HistoryEntry['feedback'] }) {
  switch (feedback) {
    case 'like':
      return (
        <span className="mark mark--like" title="Liked">
          <HeartIcon size={16} filled />
        </span>
      )
    case 'dislike':
      return (
        <span className="mark mark--dislike" title="Disliked">
          <ThumbsDownIcon size={16} />
        </span>
      )
    case 'skip':
      return <span className="mark mark--muted">skipped</span>
    case 'complete':
      return <span className="mark mark--muted">played</span>
    default:
      return null
  }
}

/** Mounted only while open; fetches on mount. */
export function History({ profileId, stats, onClose }: HistoryProps) {
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let cancelled = false
    api
      .getHistory(profileId, 50)
      .then((list) => {
        if (!cancelled) setEntries(list)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setFailed(true)
        toast.error(describeError(err))
      })
    return () => {
      cancelled = true
    }
  }, [profileId])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const loading = entries === null && !failed

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="history-title"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="modal__head">
          <div>
            <h2 id="history-title" className="section-title">
              History
            </h2>
            <p className="muted small">
              {stats.plays} plays · {stats.likes} likes · {stats.dislikes} dislikes
            </p>
          </div>
          <button type="button" className="btn btn--icon btn--ghost" onClick={onClose} aria-label="Close history">
            <CloseIcon />
          </button>
        </div>

        {loading ? (
          <p className="muted loading-line">
            <TailSpinner size={16} />
            Loading…
          </p>
        ) : failed ? (
          <p className="muted">Could not load your history.</p>
        ) : entries && entries.length > 0 ? (
          <ol className="history">
            {entries.map((entry, index) => (
              <li
                key={`${entry.track.id}-${entry.played_at}-${index}`}
                className="history__row"
                style={{ '--i': Math.min(index, 12) } as CSSProperties}
              >
                <span className="history__body">
                  <span className="history__name">{entry.track.name}</span>
                  <span className="history__artist">
                    {entry.track.primary_artist}
                    {entry.track.year > 0 ? ` · ${entry.track.year}` : ''}
                  </span>
                </span>
                <FeedbackMark feedback={entry.feedback} />
                <span className="history__time">{formatRelative(entry.played_at)}</span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted">Nothing played yet.</p>
        )}
      </div>
    </div>
  )
}
