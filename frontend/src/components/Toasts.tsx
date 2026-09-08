import { useToasts } from '../hooks/useToasts'
import { toast } from '../lib/toast'
import { CloseIcon } from './Icons'

export function Toasts() {
  const toasts = useToasts()
  if (toasts.length === 0) return null

  return (
    <div className="toasts" aria-live="polite" aria-relevant="additions">
      {toasts.map((t) => (
        <div key={t.id} className={`toast toast--${t.kind}`} role={t.kind === 'error' ? 'alert' : 'status'}>
          <span className="toast__text">{t.message}</span>
          <button
            type="button"
            className="toast__close"
            onClick={() => toast.dismiss(t.id)}
            aria-label="Dismiss notification"
          >
            <CloseIcon size={14} />
          </button>
        </div>
      ))}
    </div>
  )
}
