import { useEffect, useId, useRef, useState, type FormEvent, type RefObject } from 'react'
import type { ChatMessage } from '../hooks/useChat'
import type { Plan } from '../types'
import { SendIcon } from './Icons'
import '../listening-panels.css'

/** What the plan line shows: the profile's plan with the budget from the latest command. */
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
  { label: 'Late-night jazz', prompt: 'Play some mellow late-night jazz' },
  { label: 'A little more soul', prompt: 'Play some warm, soulful music' },
  { label: 'Pick up the pace', prompt: 'Play something more upbeat and energetic' },
]

function planLine(plan: PlanStatus): string | null {
  if (plan.limit === null) return null
  const remaining = plan.remaining ?? plan.limit
  if (remaining <= 0) return 'DJ chat budget used for today — quick commands still work'
  const label = plan.name === 'pro' ? 'Pro' : 'Free'
  return `${label} plan · ${remaining} DJ ${remaining === 1 ? 'chat' : 'chats'} left today`
}

export function Chat({ messages, busy, inputRef, plan, onSend }: ChatProps) {
  const [text, setText] = useState('')
  const logRef = useRef<HTMLDivElement | null>(null)
  const hintId = useId()
  const headingId = useId()

  // Keep the newest message in view.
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
      <div className="request-panel__heading">
        <div>
          <h2 id={headingId}>The request line</h2>
          <p>A song, a feeling, a different direction.</p>
        </div>
        <span className="request-panel__shortcut" aria-hidden="true"><kbd>/</kbd> to jump in</span>
      </div>

      <div className="request-panel__log" ref={logRef} role="log" tabIndex={hasConversation ? 0 : undefined} aria-label="Your conversation with Caracal" aria-live="polite" aria-relevant="additions text">
        {messages.map((message) => (
          <div key={message.id} className={`request-message request-message--${message.role}`}>
            <span className="request-message__speaker">
              {message.role === 'user' ? 'You' : message.role === 'system' ? 'Note' : 'Caracal'}
            </span>
            <p>{message.text}</p>
          </div>
        ))}
        {messages.length === 0 && !busy && (
          <p className="request-panel__empty">What would sound good right now? Start with a favorite, or follow a feeling.</p>
        )}
        {busy && (
          <div className="request-message request-message--thinking">
            <span className="request-message__speaker">Caracal</span>
            <p><span className="request-equalizer" aria-hidden="true"><i /><i /><i /></span>Finding your next direction…</p>
          </div>
        )}
      </div>

      {!hasConversation && (
        <div className="request-panel__directions" aria-label="Suggested music requests">
          {DIRECTIONS.map((direction) => (
            <button key={direction.label} type="button" onClick={() => send(direction.prompt)} disabled={busy}>
              {direction.label}<SendIcon size={13} />
            </button>
          ))}
        </div>
      )}

      <form className={`request-panel__form${busy ? ' request-panel__form--busy' : ''}`} onSubmit={submit} aria-busy={busy}>
        <input
          ref={inputRef}
          type="text"
          className="request-panel__input"
          placeholder="What are you in the mood for?"
          value={text}
          onChange={(e) => setText(e.target.value)}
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
          {busy ? <span className="request-panel__spinner" aria-hidden="true" /> : <SendIcon size={19} />}
        </button>
      </form>

      <div className="request-panel__foot">
        {budget && (
          <p className={exhausted ? 'request-panel__plan request-panel__plan--spent' : 'request-panel__plan'} aria-live="polite">
            {budget}
          </p>
        )}
        <p className="request-panel__hint" id={hintId}>
          Try an artist, a decade, or just “skip”.
        </p>
      </div>
    </section>
  )
}
