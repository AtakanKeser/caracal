import { useEffect, useId, useRef, useState } from 'react'
import { HistoryIcon } from './Icons'
import { formatTime } from '../lib/format'

interface SleepTimerProps {
  active: boolean
  remaining: number
  onStart: (minutes: number) => void
  onCancel: () => void
}

export function SleepTimer({ active, remaining, onStart, onCancel }: SleepTimerProps) {
  const [open, setOpen] = useState(false)
  const [customMinutes, setCustomMinutes] = useState('')
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const id = useId()
  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !rootRef.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  return (
    <div
      className="sleep-timer"
      ref={rootRef}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && open) {
          event.stopPropagation()
          setOpen(false)
          triggerRef.current?.focus()
        }
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
      }}
    >
      <button
        ref={triggerRef}
        type="button"
        className={`studio-action${active ? ' is-on' : ''}`}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        aria-label={active ? `Sleep timer: ${formatTime(remaining)} remaining` : 'Sleep timer'}
      >
        <HistoryIcon size={16} />
        <span>{active ? formatTime(remaining) : 'Sleep timer'}</span>
      </button>
      {open && (
        <div className="sleep-timer__panel" id={id}>
          <strong>Call it a night.</strong>
          <p>Pause the music after…</p>
          <div className="sleep-timer__presets">
            {[5, 15, 30, 60].map((minutes) => (
              <button
                type="button"
                key={minutes}
                onClick={() => {
                  onStart(minutes)
                  setOpen(false)
                  triggerRef.current?.focus()
                }}
              >
                {minutes}
                <span>min</span>
              </button>
            ))}
          </div>
          <form
            className="sleep-timer__custom"
            onSubmit={(event) => {
              event.preventDefault()
              const minutes = Number(customMinutes)
              if (!Number.isInteger(minutes) || minutes < 1 || minutes > 120) return
              onStart(minutes)
              setOpen(false)
              triggerRef.current?.focus()
            }}
          >
            <label htmlFor={`${id}-minutes`}>Or pick your own</label>
            <div>
              <input
                id={`${id}-minutes`}
                type="number"
                min="1"
                max="120"
                step="1"
                required
                value={customMinutes}
                onChange={(event) => setCustomMinutes(event.target.value)}
                placeholder="1–120 min"
                aria-label="Custom sleep timer minutes"
              />
              <button type="submit">Set timer</button>
            </div>
          </form>
          {active && (
            <button
              type="button"
              className="sleep-timer__cancel"
              onClick={() => {
                onCancel()
                setOpen(false)
                triggerRef.current?.focus()
              }}
            >
              Cancel timer
            </button>
          )}
        </div>
      )}
    </div>
  )
}
