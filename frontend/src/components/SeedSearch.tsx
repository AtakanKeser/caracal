import { useEffect, useState, type KeyboardEvent } from 'react'
import * as api from '../api'
import { describeError, isAbort } from '../api'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import { toast } from '../lib/toast'
import type { Track } from '../types'
import { TailSpinner } from './Decor'
import { CloseIcon, SearchIcon } from './Icons'

interface SeedSearchProps {
  seeds: Track[]
  max: number
  onAdd: (track: Track) => void
  onRemove: (trackId: string) => void
}

const MIN_QUERY_LENGTH = 2
const DEBOUNCE_MS = 300

interface SearchResult {
  query: string
  tracks: Track[]
}

export function SeedSearch({ seeds, max, onAdd, onRemove }: SeedSearchProps) {
  const [query, setQuery] = useState('')
  const [found, setFound] = useState<SearchResult>({ query: '', tracks: [] })
  const debounced = useDebouncedValue(query.trim(), DEBOUNCE_MS)
  const full = seeds.length >= max
  const active = !full && debounced.length >= MIN_QUERY_LENGTH

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    api
      .searchTracks(debounced, 10, controller.signal)
      .then((tracks) => {
        if (!controller.signal.aborted) setFound({ query: debounced, tracks })
      })
      .catch((err: unknown) => {
        if (isAbort(err)) return
        toast.error(describeError(err))
        setFound({ query: debounced, tracks: [] })
      })
    return () => controller.abort()
  }, [active, debounced])

  // Results are only meaningful for the query they were fetched for.
  const results = active && found.query === debounced ? found.tracks : []
  const searching = active && found.query !== debounced
  const settled = active && !searching && query.trim() === debounced
  const visible = results.filter((track) => !seeds.some((seed) => seed.id === track.id))

  const add = (track: Track) => {
    if (full) return
    onAdd(track)
    setQuery('')
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Enter') {
      // Enter picks the top result instead of submitting the onboarding form.
      event.preventDefault()
      const first = visible[0]
      if (first) add(first)
    }
  }

  return (
    <div className="seeds">
      {seeds.length > 0 && (
        <ul className="seeds__list" aria-label="Selected songs">
          {seeds.map((track) => (
            <li key={track.id} className="seed">
              <span className="seed__text">
                <span className="seed__name">{track.name}</span>
                <span className="seed__artist">{track.primary_artist}</span>
              </span>
              <button
                type="button"
                className="seed__remove"
                onClick={() => onRemove(track.id)}
                aria-label={`Remove ${track.name}`}
              >
                <CloseIcon size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="seeds__search">
        <SearchIcon className="seeds__icon" />
        <input
          type="search"
          className="input seeds__input"
          placeholder={full ? `That's ${max} — plenty to go on` : 'Search a song or artist…'}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
          disabled={full}
          aria-label="Search songs you love"
          autoComplete="off"
        />
        {searching && (
          <span className="seeds__status muted small loading-line">
            <TailSpinner size={14} />
            searching…
          </span>
        )}
      </div>

      {visible.length > 0 && !full && (
        <ul className="results" aria-label="Search results">
          {visible.map((track) => (
            <li key={track.id}>
              <button
                type="button"
                className="result"
                onClick={() => add(track)}
                aria-label={`Add ${track.name} by ${track.primary_artist}`}
              >
                <span className="result__name">{track.name}</span>
                <span className="result__meta">
                  {track.artists.join(', ')}
                  {track.year > 0 ? ` · ${track.year}` : ''}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {settled && visible.length === 0 && <p className="muted small">No matches for “{debounced}”.</p>}
      <p className="muted small">
        {seeds.length}/{max} picked
      </p>
    </div>
  )
}
