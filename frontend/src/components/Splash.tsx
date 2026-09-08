import type { ReactNode } from 'react'
import { FoxMark } from './FoxMark'

interface SplashProps {
  title: string
  text?: string
  action?: ReactNode
}

export function Splash({ title, text, action }: SplashProps) {
  return (
    <div className="splash">
      <FoxMark size={48} />
      <h1>{title}</h1>
      {text && <p>{text}</p>}
      {action}
    </div>
  )
}
