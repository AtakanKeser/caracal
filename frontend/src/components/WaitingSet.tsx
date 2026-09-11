import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent as ReactFocusEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import type { HeldOffer } from '../hooks/useHeldSet'
import { offerSummary } from '../lib/held'
import { MusicNoteIcon } from './Icons'

interface WaitingSetProps {
  offer: HeldOffer
  /** A request is on its way and would replace the set when it lands. */
  disabled: boolean
  starting: boolean
  /** The panel was opened: the listener has now been shown the set. */
  onOpen: () => void
  onPlay: () => void
}

/** The set put aside on an earlier visit, offered from the topbar in a popover built like the sleep timer's. */
export function WaitingSet({ offer, disabled, starting, onOpen, onPlay }: WaitingSetProps) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const id = useId()
  // Gone while focus was inside it (the set played, was retired or was replaced): the button that held focus
  // went with it, so the room takes focus instead of the page. Only then — a set replaced while the listener
  // was elsewhere leaves their focus where it was.
  useLayoutEffect(() => {
    const root = rootRef.current
    return () => {
      if (!root?.contains(document.activeElement)) return
      window.requestAnimationFrame(() => {
        if (document.activeElement === null || document.activeElement === document.body) {
          document.getElementById('main-content')?.focus({ preventScroll: true })
        }
      })
    }
  }, [])
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])

  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape' && open) {
      event.stopPropagation()
      setOpen(false)
      triggerRef.current?.focus()
    }
  }
  const onBlur = (event: ReactFocusEvent<HTMLDivElement>) => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
  }

  const n = offer.tracks.length
  const line = [offer.when && `${offer.when.sentence}.`, offer.note].filter(Boolean).join(' ')
  const at = offer.when ? ` ${offer.when.inline}` : ''
  const playName = n === 1 ? `Play it: the song put aside${at}` : `Play all ${n} songs put aside${at}`

  return (
    <div className="waiting-set" ref={rootRef} onKeyDown={onKeyDown} onBlur={onBlur}>
      <button
        ref={triggerRef}
        type="button"
        className="studio-action"
        aria-expanded={open}
        aria-controls={id}
        aria-label={offerSummary(n, offer.when)}
        onClick={() => {
          if (!open) onOpen()
          setOpen(!open)
        }}
      >
        <MusicNoteIcon size={16} />
        <span>Waiting for you</span>
      </button>
      {open && (
        <div className="waiting-set__panel" id={id}>
          <strong>Put aside for you.</strong>
          {line && <p>{line}</p>}
          <ol className="waiting-set__list">
            {offer.tracks.slice(0, 3).map((t) => (
              <li key={t.id}>
                <span className="waiting-set__name">{t.name}</span>
                <span className="sr-only">, by </span>
                <span className="waiting-set__artist">{t.primary_artist}</span>
              </li>
            ))}
          </ol>
          {n > 3 && <p className="waiting-set__more">and {n - 3} more</p>}
          <button
            type="button"
            className="waiting-set__play"
            disabled={disabled || starting}
            aria-busy={starting || undefined}
            aria-label={starting ? undefined : playName}
            onClick={onPlay}
          >
            {starting ? 'Starting…' : n === 1 ? 'Play it' : `Play all ${n}`}
          </button>
        </div>
      )}
    </div>
  )
}
