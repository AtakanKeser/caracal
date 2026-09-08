import type { ReactNode } from 'react'
import { CaracalMascot } from './CaracalMascot'
import { TailSpinner } from './Decor'

interface SplashProps {
  title: string
  text?: string
  action?: ReactNode
  /** Something is loading: show the curled-tail spinner. */
  busy?: boolean
}

export function Splash({ title, text, action, busy = false }: SplashProps) {
  return (
    <div className="splash">
      <CaracalMascot size={168} mood={busy ? 'listening' : 'idle'} className="splash__mascot" />
      <h1>{title}</h1>
      {text && (
        <p className="loading-line">
          {busy && <TailSpinner size={18} />}
          {text}
        </p>
      )}
      {action}
    </div>
  )
}
