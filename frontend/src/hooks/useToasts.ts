import { useSyncExternalStore } from 'react'
import { getToastsSnapshot, subscribeToasts, type Toast } from '../lib/toast'

export function useToasts(): Toast[] {
  return useSyncExternalStore(subscribeToasts, getToastsSnapshot, getToastsSnapshot)
}
