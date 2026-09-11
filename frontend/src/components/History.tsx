import { useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { formatRelative } from '../lib/format'
import type { HistoryEntry, ProfileStats } from '../types'
import { CloseIcon, HeartIcon, HistoryIcon, RefreshIcon, ThumbsDownIcon } from './Icons'

interface HistoryProps {
  profileId: string
  stats: ProfileStats
  onClose: () => void
}

function FeedbackMark({ feedback }: { feedback: HistoryEntry['feedback'] }) {
  switch (feedback) {
    case 'like':
      return (
        <span className="history-feedback history-feedback--like">
          <HeartIcon size={13} filled />
          <span>Liked</span>
        </span>
      )
    case 'dislike':
      return (
        <span className="history-feedback">
          <ThumbsDownIcon size={13} />
          <span>Less like this</span>
        </span>
      )
    case 'skip':
      return <span className="history-feedback">Skipped</span>
    case 'complete':
      return <span className="history-feedback">Played</span>
    default:
      return <span className="history-feedback">Listened</span>
  }
}

/** The native dialog keeps background controls inert and restores focus on close. */
export function History({ profileId, stats, onClose }: HistoryProps) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const [result, setResult] = useState<{
    profileId: string
    attempt: number
    entries: HistoryEntry[] | null
    error: string | null
  } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [filter, setFilter] = useState<'all' | 'liked'>('all')

  useEffect(() => {
    let cancelled = false
    api
      .getHistory(profileId, 50)
      .then((entries) => {
        if (!cancelled) setResult({ profileId, attempt, entries, error: null })
      })
      .catch((err: unknown) => {
        if (!cancelled) setResult({ profileId, attempt, entries: null, error: describeError(err) })
      })
    return () => {
      cancelled = true
    }
  }, [profileId, attempt])

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    const trigger = document.activeElement
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    dialog.showModal()
    return () => {
      dialog.close()
      document.body.style.overflow = previousOverflow
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus()
    }
  }, [])

  const current = result?.profileId === profileId && result.attempt === attempt ? result : null
  const entries = current?.entries ?? null
  const error = current?.error ?? null
  const loading = entries === null && error === null
  const visibleEntries = entries?.filter((entry) => filter === 'all' || entry.feedback === 'like') ?? []

  return (
    <dialog
      ref={dialogRef}
      className="listening-dialog listening-dialog--history"
      aria-labelledby="history-title"
      aria-describedby="history-description"
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
      onKeyDown={(event) => event.stopPropagation()}
    >
      <div className="listening-dialog__surface">
        <div className="listening-dialog__head">
          <div>
            <span className="navigation-eyebrow">The collection</span>
            <h2 id="history-title">Listening history</h2>
          </div>
          <button
            type="button"
            className="navigation-icon"
            onClick={onClose}
            aria-label="Close history"
            autoFocus
          >
            <CloseIcon size={20} />
          </button>
        </div>
        <p id="history-description" className="listening-dialog__description">
          Every track, in the order you found it.
        </p>
        <div className="history-stats" aria-label="All-time listening statistics">
          <div>
            <strong>{stats.plays.toLocaleString()}</strong>
            <span>Plays</span>
          </div>
          <div>
            <strong>{stats.likes.toLocaleString()}</strong>
            <span>Likes</span>
          </div>
          <div>
            <strong>{stats.dislikes.toLocaleString()}</strong>
            <span>Dislikes</span>
          </div>
        </div>
        <div className="history-toolbar">
          <div className="history-filters" role="group" aria-label="Filter recent history">
            <button type="button" aria-pressed={filter === 'all'} onClick={() => setFilter('all')}>
              All tracks
            </button>
            <button type="button" aria-pressed={filter === 'liked'} onClick={() => setFilter('liked')}>
              <HeartIcon size={12} />
              Liked
            </button>
          </div>
          <span className="history-toolbar__caption">Last 50 plays</span>
        </div>
        <div className="history-content" aria-busy={loading}>
          {loading ? (
            <div className="history-loading" role="status" aria-label="Loading listening history">
              {[0, 1, 2, 3].map((item) => (
                <div key={item} className="history-loading__row" aria-hidden="true">
                  <span />
                  <div>
                    <span />
                    <span />
                  </div>
                  <span />
                </div>
              ))}
              <span className="navigation-sr-only">Loading your listening history…</span>
            </div>
          ) : error ? (
            <div className="history-empty" role="alert">
              <HistoryIcon size={30} />
              <h3>Your history couldn’t be loaded.</h3>
              <p>{error}</p>
              <button
                type="button"
                className="navigation-button navigation-button--outlined"
                onClick={() => setAttempt((value) => value + 1)}
              >
                <RefreshIcon size={14} />
                Try again
              </button>
            </div>
          ) : visibleEntries.length ? (
            <ol className="listening-history">
              {visibleEntries.map((entry, index) => (
                <li key={`${entry.track.id}-${entry.played_at}-${index}`} className="listening-history__row">
                  <span className="listening-history__number" aria-hidden="true">
                    {String(index + 1).padStart(2, '0')}
                  </span>
                  <span className="listening-history__body">
                    <span className="listening-history__name">{entry.track.name}</span>
                    <span className="listening-history__artist">
                      {entry.track.primary_artist}
                      {entry.track.year > 0 ? ` · ${entry.track.year}` : ''}
                    </span>
                  </span>
                  <FeedbackMark feedback={entry.feedback} />
                  <time
                    className="listening-history__time"
                    dateTime={entry.played_at}
                    title={new Date(entry.played_at).toLocaleString()}
                  >
                    {formatRelative(entry.played_at)}
                  </time>
                </li>
              ))}
            </ol>
          ) : (
            <div className="history-empty" role="status">
              {filter === 'liked' ? <HeartIcon size={30} /> : <HistoryIcon size={30} />}
              <h3>{filter === 'liked' ? 'Save the good ones.' : 'Ready for the first track?'}</h3>
              <p>
                {filter === 'liked'
                  ? 'Tap the heart on a track to like it. Favorites from your last 50 plays will appear here.'
                  : 'Press play to start your listening history.'}
              </p>
              {filter === 'liked' ? (
                <button
                  type="button"
                  className="navigation-button navigation-button--outlined"
                  onClick={() => setFilter('all')}
                >
                  Show all tracks
                </button>
              ) : (
                <button
                  type="button"
                  className="navigation-button navigation-button--outlined"
                  onClick={onClose}
                >
                  Back to listening
                </button>
              )}
            </div>
          )}
        </div>
        <div className="history-footnote">
          <span className="history-footnote__dot" aria-hidden="true" />
          Your likes help shape what plays next.
        </div>
      </div>
    </dialog>
  )
}
