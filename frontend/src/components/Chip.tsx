import type { CSSProperties, ReactNode } from 'react'

interface ChipProps {
  selected: boolean
  onClick: () => void
  children: ReactNode
  count?: number
  disabled?: boolean
  /** Position in its group; staggers the entrance animation. */
  index?: number
}

export function Chip({ selected, onClick, children, count, disabled, index }: ChipProps) {
  const style = index === undefined ? undefined : ({ '--i': index } as CSSProperties)
  return (
    <button
      type="button"
      className={selected ? 'chip chip--on' : 'chip'}
      aria-pressed={selected}
      onClick={onClick}
      disabled={disabled}
      style={style}
    >
      <span>{children}</span>
      {count !== undefined && <span className="chip__count">{count}</span>}
    </button>
  )
}
