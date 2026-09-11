import { useEffect, useRef } from 'react'

export interface ShortcutHandlers {
  togglePlay: () => void
  next: () => void
  like: () => void
  dislike: () => void
  focusChat: () => void
}

function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

/**
 * Space play/pause, → next, L like, D dislike, / focus chat.
 * Ignored while typing in a field or when a modifier key is held.
 */
export function useKeyboardShortcuts(handlers: ShortcutHandlers, enabled: boolean): void {
  const handlersRef = useRef(handlers)

  useEffect(() => {
    handlersRef.current = handlers
  })

  useEffect(() => {
    if (!enabled) return

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (event.repeat || isEditable(event.target)) return
      // Native controls and dialogs keep their own keyboard behavior.
      if (event.target instanceof HTMLElement) {
        if (event.target.closest('[role=menu], dialog')) return
        if (event.key === ' ' && event.target.closest('button, a, [role=radio]')) return
      }
      if (document.querySelector('dialog[open]')) return

      switch (event.key) {
        case ' ':
          event.preventDefault()
          handlersRef.current.togglePlay()
          break
        case 'ArrowRight':
          event.preventDefault()
          handlersRef.current.next()
          break
        case 'l':
        case 'L':
          handlersRef.current.like()
          break
        case 'd':
        case 'D':
          handlersRef.current.dislike()
          break
        case '/':
          event.preventDefault()
          handlersRef.current.focusChat()
          break
        default:
          break
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [enabled])
}
