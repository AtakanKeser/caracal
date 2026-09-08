import { useEffect, useRef, useState, type FormEvent, type RefObject } from 'react'
import type { ChatMessage } from '../hooks/useChat'
import type { Plan } from '../types'
import { SendIcon } from './Icons'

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

const PLACEHOLDER = 'Tell the DJ what you want… e.g. sad 90s hip hop, play Bohemian Rhapsody, skip'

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
  const wasBusy = useRef(false)

  // Keep the newest message in view.
  useEffect(() => {
    const log = logRef.current
    if (log) log.scrollTop = log.scrollHeight
  }, [messages.length, busy])

  // The input is disabled while waiting, which drops focus; hand it back afterwards.
  useEffect(() => {
    if (wasBusy.current && !busy) inputRef.current?.focus()
    wasBusy.current = busy
  }, [busy, inputRef])

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const message = text.trim()
    if (!message || busy) return
    onSend(message)
    setText('')
  }

  const budget = plan ? planLine(plan) : null
  const exhausted = plan !== null && plan.limit !== null && (plan.remaining ?? plan.limit) <= 0

  return (
    <section className="card chat" aria-label="Talk to the DJ">
      <div className="chat__log" ref={logRef} role="log" aria-live="polite">
        {messages.map((message) => (
          <div key={message.id} className={`msg msg--${message.role}`}>
            {message.text}
          </div>
        ))}
        {busy && (
          <div className="msg msg--dj msg--thinking" aria-label="The DJ is thinking">
            <span className="dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span>thinking</span>
          </div>
        )}
      </div>

      <form className="chat__form" onSubmit={submit}>
        <input
          ref={inputRef}
          type="text"
          className="input chat__input"
          placeholder={PLACEHOLDER}
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={busy}
          aria-label="Message the DJ"
          autoComplete="off"
          enterKeyHint="send"
        />
        <button
          type="submit"
          className="btn btn--primary btn--icon"
          disabled={busy || text.trim().length === 0}
          aria-label="Send"
          title="Send"
        >
          <SendIcon />
        </button>
      </form>

      <div className="chat__foot">
        {budget && (
          <p className={exhausted ? 'chat__plan chat__plan--spent' : 'chat__plan'} aria-live="polite">
            {budget}
          </p>
        )}
        <p className="chat__hint">
          <kbd>Space</kbd> play/pause · <kbd>→</kbd> next · <kbd>L</kbd> like · <kbd>D</kbd> dislike · <kbd>/</kbd> chat
        </p>
      </div>
    </section>
  )
}
