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
        The connection dropped. Your listening room will be here when it returns.
      </span>
      <button type="button" className="btn btn--sm" onClick={onRetry} disabled={checking}>
        <RefreshIcon />
        {checking ? 'Checking…' : 'Retry'}
      </button>
    </div>
  )
}
