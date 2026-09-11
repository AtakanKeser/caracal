import { useCallback, useEffect, useRef, useState } from 'react'

/** Uses a deadline, so background-tab throttling cannot extend the selected session. */
export function useSleepTimer(onExpire: () => void, scope: string | null) {
  const [selection, setSelection] = useState<{ scope: string; at: number } | null>(null)
  const deadline = selection?.scope === scope ? (selection?.at ?? null) : null
  const [remaining, setRemaining] = useState(0)
  // Changing listeners cancels the session, including a later return to the old listener.
  if (selection && selection.scope !== scope) {
    setSelection(null)
    setRemaining(0)
  }
  const callbackRef = useRef(onExpire)
  useEffect(() => {
    callbackRef.current = onExpire
  }, [onExpire])
  useEffect(() => {
    if (deadline === null) return
    let expired = false
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
      setRemaining(seconds)
      if (seconds === 0 && !expired) {
        expired = true
        setSelection(null)
        callbackRef.current()
      }
    }
    tick()
    const interval = window.setInterval(tick, 1000)
    const timeout = window.setTimeout(tick, Math.max(0, deadline - Date.now()))
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(interval)
      window.clearTimeout(timeout)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [deadline])
  const start = useCallback(
    (minutes: number) => {
      if (!scope || !Number.isFinite(minutes) || minutes <= 0 || minutes > 120) return
      setRemaining(minutes * 60)
      setSelection({ scope, at: Date.now() + minutes * 60000 })
    },
    [scope],
  )
  const cancel = useCallback(() => {
    setSelection(null)
    setRemaining(0)
  }, [])
  return { active: deadline !== null, remaining, start, cancel }
}
