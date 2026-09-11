import { useEffect, useId, useRef, useState, type FormEvent, type RefObject } from 'react'
import type { ChatMessage } from '../hooks/useChat'
import type { Plan } from '../types'
import { SendIcon } from './Icons'
import '../listening-panels.css'

/** The profile's plan with the budget from its latest command. */
export interface PlanStatus {
  name: Plan['name']
  limit: number | null
  remaining: number | null
}

interface ChatProps {
  messages: ChatMessage[]
  busy: boolean
  inputRef: RefObject<HTMLInputElement | null>
  plan: PlanStatus | null
  onSend: (text: string) => void
}

const DIRECTIONS = [
  { label: 'More energy', prompt: 'Play something more upbeat and energetic', quick: false },
  { label: 'Slow it down', prompt: 'Play something calmer and more relaxed', quick: false },
  { label: 'Surprise me', prompt: 'Surprise me with a different musical direction', quick: false },
  { label: 'Next track', prompt: 'skip', quick: true },
]

function planLine(plan: PlanStatus): string | null {
  if (plan.limit === null) return null
  const remaining = plan.remaining ?? plan.limit
  if (remaining <= 0) return 'Daily requests used. Quick commands still work.'
  return `${plan.name === 'pro' ? 'Pro' : 'Free'} · ${remaining} ${remaining === 1 ? 'request' : 'requests'} left today`
}

export function Chat({ messages, busy, inputRef, plan, onSend }: ChatProps) {
  const [text, setText] = useState('')
  const logRef = useRef<HTMLDivElement | null>(null)
  const hintId = useId()
  const headingId = useId()

  useEffect(() => {
    const log = logRef.current
    if (log) log.scrollTop = log.scrollHeight
  }, [messages.length, busy])

  const send = (message: string) => {
    if (!message.trim() || busy) return
    inputRef.current?.focus()
    onSend(message.trim())
    setText('')
  }

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    send(text)
  }

  const budget = plan ? planLine(plan) : null
  const exhausted = plan !== null && plan.limit !== null && (plan.remaining ?? plan.limit) <= 0
  const hasConversation = messages.some((message) => message.role === 'user')

  return (
    <section className="chat request-panel" aria-labelledby={headingId}>
      <h2 className="listening-panel-sr-only" id={headingId}>
        Music requests
      </h2>
      <p className="request-panel__intro" id={hintId}>
        Request a song, an artist, or a mood.
      </p>
      <form
        className={`request-panel__form${busy ? ' request-panel__form--busy' : ''}`}
        onSubmit={submit}
        aria-busy={busy}
      >
        <input
          ref={inputRef}
          type="text"
          className="request-panel__input"
          placeholder="Try “90s trip-hop”…"
          value={text}
          onChange={(event) => setText(event.target.value)}
          readOnly={busy}
          aria-label="Request a song or a mood"
          aria-describedby={hintId}
          autoComplete="off"
          enterKeyHint="send"
        />
        <button
          type="submit"
          className="request-panel__send"
          disabled={busy || text.trim().length === 0}
          aria-label={busy ? 'Request in progress' : 'Send request'}
          title={busy ? 'Finding your next direction…' : 'Send request'}
        >
          {busy ? <span className="listening-panel-spinner" aria-hidden="true" /> : <SendIcon size={19} />}
        </button>
      </form>

      <div className="request-panel__directions" aria-label="Quick listening directions">
        {DIRECTIONS.map((direction) => (
          <button
            key={direction.label}
            type="button"
            onClick={() => send(direction.prompt)}
            disabled={busy || (exhausted && !direction.quick)}
            title={exhausted && !direction.quick ? 'Daily request limit reached' : direction.prompt}
          >
            {direction.label}
            <SendIcon size={14} />
          </button>
        ))}
      </div>

      {budget && (
        <p
          className={exhausted ? 'request-panel__plan request-panel__plan--spent' : 'request-panel__plan'}
          aria-live="polite"
        >
          {budget}
        </p>
      )}

      <div className="request-panel__conversation">
        <div className="request-panel__log-title">
          <span>Your conversation</span>
          <span className="request-panel__shortcut" aria-hidden="true">
            <kbd>/</kbd> to write
          </span>
        </div>
        <div
          className="request-panel__log"
          ref={logRef}
          role="log"
          tabIndex={hasConversation ? 0 : undefined}
          aria-label="Your conversation with Caracal"
          aria-live="polite"
          aria-relevant="additions text"
        >
          {messages.map((message) => (
            <div key={message.id} className={`request-message request-message--${message.role}`}>
              <span className="request-message__speaker">
                {message.role === 'user' ? 'You' : message.role === 'system' ? 'Service note' : 'Caracal'}
              </span>
              <p>{message.text}</p>
            </div>
          ))}
          {messages.length === 0 && !busy && (
            <p className="request-panel__empty">
              Start with something you love. You can change direction whenever you like.
            </p>
          )}
          {busy && (
            <div className="request-message request-message--thinking">
              <span className="request-message__speaker">Caracal</span>
              <p>
                <span className="request-equalizer" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                Finding your next direction…
              </p>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
