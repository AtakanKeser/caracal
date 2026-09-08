import type { ReactNode } from 'react'
import { CaracalMark } from './CaracalMark'

interface SplashProps {
  title: string
  text?: string
  action?: ReactNode
}

export function Splash({ title, text, action }: SplashProps) {
  return (
    <div className="splash">
      <CaracalMark size={48} />
      <h1>{title}</h1>
      {text && <p>{text}</p>}
      {action}
    </div>
  )
}
