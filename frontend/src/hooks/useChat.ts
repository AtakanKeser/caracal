import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { toast } from '../lib/toast'
import type { CommandResponse } from '../types'

export type ChatRole = 'user' | 'dj' | 'system'

export interface ChatMessage {
  id: number
  role: ChatRole
  text: string
}

export interface ChatState {
  messages: ChatMessage[]
  busy: boolean
  send: (text: string) => Promise<void>
}

const GREETING = 'Hey, I am Caracal. Tell me what you feel like hearing, or just say “skip”.'

let nextMessageId = 1

export function useChat(profileId: string | null, onResponse: (response: CommandResponse) => void): ChatState {
  const [messages, setMessages] = useState<ChatMessage[]>(() => [{ id: nextMessageId++, role: 'dj', text: GREETING }])
  const [busy, setBusy] = useState(false)
  const onResponseRef = useRef(onResponse)

  useEffect(() => {
    onResponseRef.current = onResponse
  })

  const push = useCallback((role: ChatRole, text: string) => {
    setMessages((prev) => [...prev, { id: nextMessageId++, role, text }])
  }, [])

  const send = useCallback(
    async (text: string) => {
      const message = text.trim()
      if (!message || !profileId || busy) return
      push('user', message)
      setBusy(true)
      try {
        const response = await api.sendCommand(profileId, message)
        push('dj', response.intent.reply || 'Done.')
        onResponseRef.current(response)
      } catch (err) {
        const reason = describeError(err)
        toast.error(reason)
        push('system', `Could not reach the DJ: ${reason}`)
      } finally {
        setBusy(false)
      }
    },
    [profileId, busy, push],
  )

  return { messages, busy, send }
}
