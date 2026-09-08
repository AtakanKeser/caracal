import { useEffect, useRef, useState, type FormEvent, type RefObject } from 'react'
import type { ChatMessage } from '../hooks/useChat'
import { SendIcon } from './Icons'

interface ChatProps {
  messages: ChatMessage[]
  busy: boolean
  inputRef: RefObject<HTMLInputElement | null>
  onSend: (text: string) => void
}

const PLACEHOLDER = 'Tell the DJ what you want… e.g. sad 90s hip hop, play Bohemian Rhapsody, skip'

export function Chat({ messages, busy, inputRef, onSend }: ChatProps) {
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

      <p className="chat__hint">
        <kbd>Space</kbd> play/pause · <kbd>→</kbd> next · <kbd>L</kbd> like · <kbd>D</kbd> dislike · <kbd>/</kbd> chat
      </p>
    </section>
  )
}
