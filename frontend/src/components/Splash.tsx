import type { ReactNode } from 'react'
import { CaracalMark } from './CaracalMark'
import '../onboarding.css'

interface SplashProps {
  title: string
  text?: string
  action?: ReactNode
  busy?: boolean
}

export function Splash({ title, text, action, busy = false }: SplashProps) {
  return (
    <div className={`taste-splash${busy ? ' is-busy' : ''}`}>
      <p className="taste-eyebrow">CARACAL / YOUR LISTENING ROOM</p>
      <div className="taste-splash__record" aria-hidden="true"><div><CaracalMark size={36} /></div></div>
      <div className="taste-splash__copy" role="status" aria-live="polite">
        <h1>{title}</h1>
        {text && <p>{text}</p>}
      </div>
      {action && <div className="taste-splash__action">{action}</div>}
      {busy && <div className="taste-splash__loading" aria-hidden="true"><i /><i /><i /></div>}
    </div>
  )
}
