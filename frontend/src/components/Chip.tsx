import type { ReactNode } from 'react'

interface ChipProps {
  selected: boolean
  onClick: () => void
  children: ReactNode
  count?: number
  disabled?: boolean
}

export function Chip({ selected, onClick, children, count, disabled }: ChipProps) {
  return (
    <button
      type="button"
      className={selected ? 'chip chip--on' : 'chip'}
      aria-pressed={selected}
      onClick={onClick}
      disabled={disabled}
    >
      <span>{children}</span>
      {count !== undefined && <span className="chip__count">{count}</span>}
    </button>
  )
}
