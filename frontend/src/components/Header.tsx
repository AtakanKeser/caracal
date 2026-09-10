import { useEffect, useRef } from 'react'
import { loadGoogleIdentity } from '../lib/google'
import type { Profile } from '../types'
import { CaracalMark } from './CaracalMark'
import { CloseIcon, HistoryIcon } from './Icons'

interface HeaderProps {
  label: string | null
  canClear: boolean
  relaxed: boolean
  /** What the DJ gave up to fill the queue (see Queue.dropped). */
  dropped?: string[]
  clearing: boolean
  onClear: () => void
  onOpenHistory: () => void
  /** Forget what the DJ has learned about this listener, keeping the listener. */
  onResetTaste?: () => void
  /** Leave this listener behind and start again as a stranger. */
  onStartOver?: () => void
  /** Sign in with Google: the client id (null = hidden), the signed-in profile, and the handlers. */
  googleClientId?: string | null
  account?: Profile | null
  authBusy?: boolean
  onCredential?: (credential: string) => void
  onSignOut?: () => void
}

/** Renders Google's own sign-in button once the Identity Services script is ready. */
function GoogleButton({ clientId, onCredential }: { clientId: string; onCredential: (credential: string) => void }) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const callbackRef = useRef(onCredential)
  useEffect(() => {
    callbackRef.current = onCredential
  })
  useEffect(() => {
    let cancelled = false
    loadGoogleIdentity()
      .then((google) => {
        const host = hostRef.current
        if (cancelled || !host) return
        google.initialize({
          client_id: clientId,
          callback: (response) => callbackRef.current(response.credential),
          ux_mode: 'popup',
          itp_support: true,
        })
        host.replaceChildren()
        google.renderButton(host, { theme: 'filled_black', size: 'medium', shape: 'pill', text: 'signin', logo_alignment: 'left' })
      })
      .catch(() => {
        // Script blocked (ad blocker, offline): the app simply has no sign-in button.
      })
    return () => {
      cancelled = true
    }
  }, [clientId])
  return <div ref={hostRef} className="google-btn" aria-label="Sign in with Google" />
}

/** Plain words for the soft rules a mood word turns into. */
const RULE_WORDS: Record<string, string> = {
  energy: 'energy',
  valence: 'mood',
  danceability: 'danceability',
  acousticness: 'acoustic feel',
  instrumentalness: 'instrumental feel',
  speechiness: 'vocals',
  liveness: 'live feel',
  loudness: 'loudness',
  tempo: 'tempo',
  popularity: 'popularity',
  duration_ms: 'length',
}

function relaxedText(dropped: string[]): string {
  const soft = dropped.filter((d) => d !== 'recent').map((d) => RULE_WORDS[d] ?? d)
  const parts: string[] = []
  if (soft.length) parts.push(`loosened ${soft.join(', ')}`)
  if (dropped.includes('recent')) parts.push('replaying recent tracks')
  return parts.join(' · ') || 'relaxed match'
}

export function Header({
  label,
  canClear,
  relaxed,
  dropped = [],
  clearing,
  onClear,
  onOpenHistory,
  onResetTaste,
  onStartOver,
  googleClientId = null,
  account = null,
  authBusy = false,
  onCredential,
  onSignOut,
}: HeaderProps) {
  const signedIn = Boolean(account?.signed_in)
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
          <span
            className="steer__notice"
            title="Not enough exact matches. Your hard rules (genre, artist, year, clean) were kept; this is what gave way."
          >
            {relaxedText(dropped)}
          </span>
        )}
      </div>

      <div className="topbar__actions">
        <button type="button" className="btn btn--ghost btn--sm" onClick={onOpenHistory}>
          <HistoryIcon />
          <span>History</span>
        </button>
        {onResetTaste && (
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            onClick={() => {
              // both of these throw work away, so both ask first
              if (window.confirm('Forget everything the DJ has learned about you? Your first choices stay.')) onResetTaste()
            }}
            title="Likes, skips and history go; the queue starts cold again"
          >
            Reset taste
          </button>
        )}
        {onStartOver && (
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            onClick={() => {
              if (window.confirm('Leave this listener behind and start again from the beginning?')) onStartOver()
            }}
            title="A new listener, back at the first screen"
          >
            Start over
          </button>
        )}
        {signedIn && account ? (
          <div className="account" title={account.email ?? account.name}>
            {account.avatar_url ? (
              <img className="account__avatar" src={account.avatar_url} alt="" referrerPolicy="no-referrer" />
            ) : (
              <span className="account__avatar account__avatar--initial">{account.name.slice(0, 1).toUpperCase()}</span>
            )}
            <span className="account__name">{account.name.split(' ')[0]}</span>
            <button type="button" className="btn btn--ghost btn--sm" onClick={onSignOut} disabled={authBusy}>
              Sign out
            </button>
          </div>
        ) : googleClientId && onCredential ? (
          <div className={authBusy ? 'account account--busy' : 'account'}>
            <GoogleButton clientId={googleClientId} onCredential={onCredential} />
          </div>
        ) : null}
      </div>
    </header>
  )
}
