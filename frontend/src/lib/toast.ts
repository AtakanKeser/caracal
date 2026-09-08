/**
 * Tiny toast store (no dependencies). Subscribe with `useToasts()` from hooks/useToasts.
 */

export type ToastKind = 'info' | 'error' | 'success'

export interface Toast {
  id: number
  kind: ToastKind
  message: string
}

const DEFAULT_TIMEOUT: Record<ToastKind, number> = { info: 4500, success: 4000, error: 7000 }

let toasts: Toast[] = []
let nextId = 1
const listeners = new Set<() => void>()
const timers = new Map<number, number>()

function emit(): void {
  for (const listener of listeners) listener()
}

function schedule(id: number, timeout: number): void {
  const existing = timers.get(id)
  if (existing !== undefined) window.clearTimeout(existing)
  timers.set(
    id,
    window.setTimeout(() => dismiss(id), timeout),
  )
}

function show(message: string, kind: ToastKind = 'info', timeout = DEFAULT_TIMEOUT[kind]): number {
  // Coalesce identical toasts instead of stacking duplicates.
  const duplicate = toasts.find((t) => t.message === message && t.kind === kind)
  if (duplicate) {
    schedule(duplicate.id, timeout)
    return duplicate.id
  }
  const id = nextId++
  toasts = [...toasts, { id, kind, message }]
  emit()
  schedule(id, timeout)
  return id
}

function dismiss(id: number): void {
  const timer = timers.get(id)
  if (timer !== undefined) {
    window.clearTimeout(timer)
    timers.delete(id)
  }
  if (!toasts.some((t) => t.id === id)) return
  toasts = toasts.filter((t) => t.id !== id)
  emit()
}

export const toast = {
  show,
  info: (message: string) => show(message, 'info'),
  success: (message: string) => show(message, 'success'),
  error: (message: string) => show(message, 'error'),
  dismiss,
}

export function subscribeToasts(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function getToastsSnapshot(): Toast[] {
  return toasts
}
