import { useToasts } from '../hooks/useToasts'
import { toast, type ToastKind } from '../lib/toast'
import { CloseIcon } from './Icons'

function NotificationIcon({ kind }: { kind: ToastKind }) {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
      <circle cx="10" cy="10" r="8" stroke="currentColor" strokeWidth="1.4" />
      {kind === 'success' ? <path d="m6.4 10 2.3 2.3 4.9-5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /> : <><path d={kind === 'error' ? 'M10 5.7v5' : 'M10 9v5'} stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /><circle cx="10" cy={kind === 'error' ? 13.6 : 6.1} r=".9" fill="currentColor" /></>}
    </svg>
  )
}

export function Toasts() {
  const toasts = useToasts()
  return (
    <div className="listening-notifications" aria-label="Notifications">
      {toasts.map((notification) => (
        <div key={notification.id} className={`listening-toast listening-toast--${notification.kind}`} role={notification.kind === 'error' ? 'alert' : 'status'} aria-atomic="true">
          <span className="listening-toast__icon"><NotificationIcon kind={notification.kind} /></span>
          <span className="listening-toast__text">{notification.message}</span>
          <button type="button" className="navigation-icon listening-toast__close" onClick={() => toast.dismiss(notification.id)} aria-label="Dismiss notification"><CloseIcon size={15} /></button>
        </div>
      ))}
    </div>
  )
}
