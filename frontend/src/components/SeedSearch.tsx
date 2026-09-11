import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import * as api from '../api'
import { describeError, isAbort } from '../api'
import { useDebouncedValue } from '../hooks/useDebouncedValue'
import { toast } from '../lib/toast'
import type { Track } from '../types'
import { CloseIcon, MusicNoteIcon, SearchIcon } from './Icons'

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
  failed?: boolean
}

export function SeedSearch({ seeds, max, onAdd, onRemove }: SeedSearchProps) {
  const [query, setQuery] = useState('')
  const [found, setFound] = useState<SearchResult>({ query: '', tracks: [] })
  const [activeIndex, setActiveIndex] = useState(0)
  const [open, setOpen] = useState(false)
  const [announcement, setAnnouncement] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const resultId = useId()
  const helpId = useId()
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
        if (isAbort(err) || controller.signal.aborted) return
        toast.error(describeError(err))
        setFound({ query: debounced, tracks: [], failed: true })
      })
    return () => controller.abort()
  }, [active, debounced])

  // Hide old matches as soon as typing resumes, including during the debounce window.
  const current = query.trim() === debounced
  const results = active && current && found.query === debounced ? found.tracks : []
  const searching = !full && query.trim().length >= MIN_QUERY_LENGTH && (!current || found.query !== debounced)
  const settled = active && current && !searching
  const visible = results.filter((track) => !seeds.some((seed) => seed.id === track.id))
  const expanded = open && visible.length > 0 && !full
  const focusedIndex = Math.min(activeIndex, visible.length - 1)

  const add = (track: Track) => {
    if (full || seeds.some((seed) => seed.id === track.id)) return
    onAdd(track)
    setQuery('')
    setOpen(false)
    setActiveIndex(0)
    setAnnouncement(`${track.name} by ${track.primary_artist} added. ${seeds.length + 1} of ${max} songs selected.`)
    inputRef.current?.focus()
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      setOpen(false)
      return
    }
    if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && visible.length > 0) {
      event.preventDefault()
      const next = !expanded ? 0 : (focusedIndex + (event.key === 'ArrowDown' ? 1 : -1) + visible.length) % visible.length
      setOpen(true)
      setActiveIndex(next)
      listRef.current?.children[next]?.scrollIntoView({ block: 'nearest' })
    }
    if (event.key === 'Enter') {
      event.preventDefault()
      const track = expanded ? visible[focusedIndex] : undefined
      if (track) add(track)
    }
  }

  return (
    <div className="taste-seeds">
      {seeds.length > 0 && (
        <ul className="taste-seeds__list" aria-label="Selected songs">
          {seeds.map((track) => (
            <li key={track.id} className="taste-seed">
              <MusicNoteIcon size={15} />
              <span className="taste-seed__text"><strong>{track.name}</strong><span>{track.primary_artist}</span></span>
              <button type="button" className="taste-seed__remove" onClick={() => {
                onRemove(track.id)
                setAnnouncement(`${track.name} removed. ${seeds.length - 1} of ${max} songs selected.`)
              }} aria-label={`Remove ${track.name} by ${track.primary_artist}`}><CloseIcon size={14} /></button>
            </li>
          ))}
        </ul>
      )}

      <div className="taste-search">
        <div className="taste-search__field">
          <SearchIcon className="taste-search__icon" size={18} />
          <input
            ref={inputRef}
            type="text"
            inputMode="search"
            role="combobox"
            className="taste-input taste-search__input"
            placeholder={full ? 'Your favorites are on the list' : 'A song, an artist, an all-time favorite…'}
            value={query}
            onChange={(e) => { setQuery(e.target.value); setOpen(true); setActiveIndex(0) }}
            onFocus={() => setOpen(true)}
            onBlur={() => setOpen(false)}
            onKeyDown={onKeyDown}
            disabled={full}
            aria-label="Search songs you love"
            aria-autocomplete="list"
            aria-expanded={expanded}
            aria-controls={expanded ? resultId : undefined}
            aria-activedescendant={expanded ? `${resultId}-${focusedIndex}` : undefined}
            aria-describedby={helpId}
            autoComplete="off"
          />
          {searching && <span className="taste-spinner taste-search__spinner" aria-hidden="true" />}
          {query && !searching && (
            <button type="button" className="taste-search__clear" aria-label="Clear song search" onClick={() => { setQuery(''); inputRef.current?.focus() }}><CloseIcon size={14} /></button>
          )}
        </div>
        {expanded && (
          <ul ref={listRef} id={resultId} className="taste-results" role="listbox" aria-label="Search results">
            {visible.map((track, index) => (
              <li key={track.id} role="presentation">
                <button
                  id={`${resultId}-${index}`}
                  type="button"
                  role="option"
                  aria-selected={index === focusedIndex}
                  tabIndex={-1}
                  className={`taste-result${index === focusedIndex ? ' is-active' : ''}`}
                  onPointerDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setActiveIndex(index)}
                  onClick={() => add(track)}
                  aria-label={`Add ${track.name} by ${track.primary_artist}`}
                >
                  <span className="taste-result__icon"><MusicNoteIcon size={18} /></span>
                  <span className="taste-result__text"><strong>{track.name}</strong><span>{track.artists.join(', ')}{track.year > 0 ? ` · ${track.year}` : ''}</span></span>
                  <span className="taste-result__add" aria-hidden="true">+</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <p className="taste-search__help" id={helpId} role="status">
        {full ? `All ${max} spots filled. That gives us plenty to go on.`
          : searching ? 'Searching the collection…'
          : settled && found.failed ? 'Search couldn’t connect. Try another search in a moment.'
          : settled && visible.length === 0 ? `No new matches for “${debounced}”. Try another song or artist.`
          : expanded ? '↑ ↓ to explore · Enter to add · Esc to close'
          : 'A few favorites help us find your next one.'}
      </p>
      <span className="taste-sr-only" role="status">{announcement}</span>
    </div>
  )
}
