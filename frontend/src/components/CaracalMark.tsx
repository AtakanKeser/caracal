interface CaracalMarkProps {
  size?: number
  className?: string
}

/**
 * The Caracal mark: a round head with two tall pointed ears, black tufts at the tips, two eyes.
 * Same geometry as public/caracal-mark.svg and the favicon in index.html.
 */
export function CaracalMark({ size = 22, className }: CaracalMarkProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      {/* ears + head, one tawny silhouette */}
      <path d="M5 1.4 10.6 9.2 6.4 11.4Z" fill="var(--accent)" />
      <path d="M19 1.4 17.6 11.4 13.4 9.2Z" fill="var(--accent)" />
      <circle cx="12" cy="14.6" r="6.6" fill="var(--accent)" />
      {/* ear tufts */}
      <path d="M4.6 0.6 6.85 3.97 5.46 4.7Z" fill="var(--tuft)" />
      <path d="M19.4 0.6 18.54 4.7 17.15 3.97Z" fill="var(--tuft)" />
      {/* eyes */}
      <circle cx="9.5" cy="14.4" r="1.15" fill="var(--tuft)" />
      <circle cx="14.5" cy="14.4" r="1.15" fill="var(--tuft)" />
    </svg>
  )
}
