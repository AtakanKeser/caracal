import { CaracalMark } from './CaracalMark'
import { CloseIcon, HistoryIcon } from './Icons'

interface HeaderProps {
  label: string | null
  canClear: boolean
  relaxed: boolean
  clearing: boolean
  onClear: () => void
  onOpenHistory: () => void
}

export function Header({ label, canClear, relaxed, clearing, onClear, onOpenHistory }: HeaderProps) {
  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand__mark">
          <CaracalMark />
        </span>
        <span className="brand__name">Caracal</span>
        <span className="brand__sub">AI DJ</span>
      </div>

      <div className="steer" aria-live="polite">
        {label ? (
          <span key={label} className={canClear ? 'steer__label steer__label--active' : 'steer__label'}>
            <span className="steer__text">{label}</span>
            {canClear && (
              <button
                type="button"
                className="steer__clear"
                onClick={onClear}
                disabled={clearing}
                aria-label="Clear steering"
                title="Clear steering"
              >
                <CloseIcon size={12} />
              </button>
            )}
          </span>
        ) : null}
        {relaxed && (
          <span className="steer__notice" title="Not enough exact matches, so the DJ loosened the filters">
            relaxed match
          </span>
        )}
      </div>

      <div className="topbar__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onOpenHistory}>
          <HistoryIcon />
          <span>History</span>
        </button>
      </div>
    </header>
  )
}
