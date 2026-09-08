import { API_BASE_URL } from '../api'
import { RefreshIcon } from './Icons'

interface OfflineBannerProps {
  checking: boolean
  onRetry: () => void
}

export function OfflineBanner({ checking, onRetry }: OfflineBannerProps) {
  return (
    <div className="banner" role="alert">
      <span className="banner__dot" aria-hidden="true" />
      <span className="banner__text">
        Backend offline — could not reach <code>{API_BASE_URL}</code>
      </span>
      <button type="button" className="btn btn--sm" onClick={onRetry} disabled={checking}>
        <RefreshIcon />
        {checking ? 'Checking…' : 'Retry'}
      </button>
    </div>
  )
}
