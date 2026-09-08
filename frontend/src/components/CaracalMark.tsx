interface CaracalMarkProps {
  size?: number
  className?: string
}

/**
 * The Caracal mark: a wedge-shaped head with two tall ears, black tufts at the tips, tilted eyes
 * and the dark tear lines. Same geometry as public/caracal-mark.svg and the favicon in index.html.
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
      <path d="M5.4 1.8 10.8 8.6 4.4 10.8Z" fill="var(--accent)" />
      <path d="M18.6 1.8 19.6 10.8 13.2 8.6Z" fill="var(--accent)" />
      <path
        d="M6.2 8.2H17.8C19.6 9.6 21.2 11.6 21.4 13.4L22.6 14.2 21.6 15.2C21.2 18.4 17 22 12 22 7 22 2.8 18.4 2.4 15.2L1.4 14.2 2.6 13.4C2.8 11.6 4.4 9.6 6.2 8.2Z"
        fill="var(--accent)"
      />
      {/* ear tufts */}
      <path d="M3.9 0.1 6.5 2.4 4.9 3.4Z" fill="var(--tuft)" />
      <path d="M20.1 0.1 19.1 3.4 17.5 2.4Z" fill="var(--tuft)" />
      {/* eyes, tear lines, nose */}
      <path d="M7.4 13.6C8.2 12.3 10.2 12.4 10.8 13.8 10 15 8.2 15 7.4 13.6Z" fill="var(--tuft)" />
      <path d="M16.6 13.6C15.8 12.3 13.8 12.4 13.2 13.8 14 15 15.8 15 16.6 13.6Z" fill="var(--tuft)" />
      <path d="M10.6 14.6 11 15.9M13.4 14.6 13 15.9" stroke="var(--tuft)" strokeWidth="0.7" strokeLinecap="round" />
      <path d="M11.1 17.3 12.9 17.3 12 18.5Z" fill="var(--tuft)" />
    </svg>
  )
}
