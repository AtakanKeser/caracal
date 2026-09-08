interface FoxMarkProps {
  size?: number
  className?: string
}

/** A tiny fennec: two tall ears on a round head. */
export function FoxMark({ size = 22, className }: FoxMarkProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      <path
        d="M5 2 9.5 9.5h5L19 2l-.5 10.5a6.5 6.5 0 0 1-13 0Z"
        fill="var(--accent)"
      />
      <path d="M6.6 4.6 9.3 9h1.2Z" fill="var(--bg)" opacity="0.55" />
      <path d="M17.4 4.6 14.7 9h-1.2Z" fill="var(--bg)" opacity="0.55" />
      <circle cx="9.4" cy="12.4" r="1.1" fill="var(--bg)" />
      <circle cx="14.6" cy="12.4" r="1.1" fill="var(--bg)" />
      <path d="M10.7 15.4h2.6L12 17.3Z" fill="var(--bg)" />
    </svg>
  )
}
