import { useEffect, useRef, useState, type ReactNode } from 'react'
import { loadGoogleIdentity } from '../lib/google'
import type { Profile } from '../types'
import { CaracalMark } from './CaracalMark'
import { CloseIcon, HistoryIcon } from './Icons'
import '../navigation.css'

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
  googleClientId?: string | null
  account?: Profile | null
  authBusy?: boolean
  onCredential?: (credential: string) => void
  onSignOut?: () => void
}

function GoogleButton({ clientId, onCredential }: { clientId: string; onCredential: (credential: string) => void }) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const callbackRef = useRef(onCredential)
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [attempt, setAttempt] = useState(0)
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
        google.renderButton(host, {
          theme: 'outline', size: 'large', shape: 'rectangular', text: 'signin_with', logo_alignment: 'left', width: 236,
        })
        setStatus('ready')
      })
      .catch(() => {
        if (!cancelled) setStatus('failed')
      })
    return () => {
      cancelled = true
    }
  }, [clientId, attempt])
  return (
    <div className="listener-signin">
      <div ref={hostRef} className="google-btn" aria-label="Sign in with Google" />
      {status === 'loading' && <p role="status">Loading Google sign-in…</p>}
      {status === 'failed' && (
        <p>Google sign-in is unavailable. <button type="button" onClick={() => { setStatus('loading'); setAttempt((value) => value + 1) }}>Try again</button></p>
      )}
    </div>
  )
}

const RULE_WORDS: Record<string, string> = {
  energy: 'energy', valence: 'mood', danceability: 'danceability', acousticness: 'acoustic feel',
  instrumentalness: 'instrumental feel', speechiness: 'vocals', liveness: 'live feel', loudness: 'loudness',
  tempo: 'tempo', popularity: 'popularity', duration_ms: 'length',
}

function relaxedText(dropped: string[]): string {
  const soft = dropped.filter((d) => d !== 'recent').map((d) => RULE_WORDS[d] ?? d)
  const parts: string[] = []
  if (soft.length) parts.push(`Loosened ${soft.join(', ')}`)
  if (dropped.includes('recent')) parts.push('Replaying recent tracks')
  return parts.join(' · ') || 'A little outside your brief'
}

function HeaderDialog({ title, children, onClose, restoreFocus }: {
  title: string
  children: ReactNode
  onClose: () => void
  restoreFocus: () => void
}) {
  const dialogRef = useRef<HTMLDialogElement>(null)
  const restoreRef = useRef(restoreFocus)
  useEffect(() => { restoreRef.current = restoreFocus })
  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    dialog.showModal()
    return () => {
      dialog.close()
      document.body.style.overflow = previousOverflow
      restoreRef.current()
    }
  }, [])
  return (
    <dialog
      ref={dialogRef}
      className="listening-dialog listening-dialog--compact"
      aria-labelledby="listener-dialog-title"
      onCancel={(event) => { event.preventDefault(); onClose() }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose() }}
      onKeyDown={(event) => event.stopPropagation()}
    >
      <div className="listening-dialog__surface">
        <div className="listening-dialog__head">
          <h2 id="listener-dialog-title">{title}</h2>
          <button type="button" className="navigation-icon" onClick={onClose} aria-label="Close dialog"><CloseIcon size={19} /></button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

type ListenerDialog = 'shortcuts' | 'reset' | 'start-over' | null

export function Header({
  label, canClear, relaxed, dropped = [], clearing, onClear, onOpenHistory, onResetTaste, onStartOver,
  googleClientId = null, account = null, authBusy = false, onCredential, onSignOut,
}: HeaderProps) {
  const signedIn = Boolean(account?.signed_in)
  const [menuOpen, setMenuOpen] = useState(false)
  const [dialog, setDialog] = useState<ListenerDialog>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const menuButtonRef = useRef<HTMLButtonElement>(null)
  const menuItemsRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menuOpen) return
    menuItemsRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus()
    const handleOutside = (event: PointerEvent) => {
      if (event.target instanceof Node && !menuRef.current?.contains(event.target)) setMenuOpen(false)
    }
    document.addEventListener('pointerdown', handleOutside)
    return () => document.removeEventListener('pointerdown', handleOutside)
  }, [menuOpen])

  const closeMenu = () => {
    setMenuOpen(false)
    menuButtonRef.current?.focus()
  }
  const openDialog = (next: ListenerDialog) => {
    setMenuOpen(false)
    setDialog(next)
  }

  return (
    <>
      <header className="listening-header">
        <div className="listening-brand" aria-label="Caracal listening room">
          <span className="listening-brand__mark"><CaracalMark size={27} /></span>
          <span className="listening-brand__name">Caracal<span aria-hidden="true">.</span></span>
          <span className="listening-brand__edition">The listening room</span>
        </div>

        <div className="listening-direction" aria-live="polite" aria-atomic="true">
          {label && (
            <div className="listening-direction__brief">
              <span className="listening-direction__dot" aria-hidden="true" />
              <span className="listening-direction__text" title={label}>{label}</span>
              {canClear && (
                <button
                  type="button" className="listening-direction__clear" onClick={onClear} disabled={clearing}
                  aria-label={clearing ? 'Clearing direction' : 'Clear listening direction'} title="Clear listening direction"
                >
                  {clearing ? <span className="navigation-spinner" /> : <CloseIcon size={13} />}
                </button>
              )}
            </div>
          )}
          {relaxed && <span className="listening-direction__notice" title="Your genre, artist, year and clean-content rules are still respected.">{relaxedText(dropped)}</span>}
        </div>

        <nav className="listening-navigation" aria-label="Your listening room">
          <button type="button" className="navigation-button navigation-button--history" onClick={onOpenHistory} aria-label="Listening history">
            <HistoryIcon size={17} /><span>History</span>
          </button>
          <div className="listener-menu" ref={menuRef}>
            <button
              ref={menuButtonRef} type="button" className={`navigation-button listener-menu__trigger${menuOpen ? ' is-open' : ''}`}
              aria-haspopup="menu" aria-expanded={menuOpen} aria-controls="listener-menu" aria-label="Listener settings"
              onClick={() => setMenuOpen((open) => !open)}
              onKeyDown={(event) => {
                if (event.key === 'ArrowDown') { event.preventDefault(); setMenuOpen(true) }
              }}
            >
              {signedIn && account ? (
                <>
                  {account.avatar_url ? (
                    <img className="listener-avatar" src={account.avatar_url} alt="" referrerPolicy="no-referrer" />
                  ) : <span className="listener-avatar listener-avatar--initial" aria-hidden="true">{account.name.slice(0, 1).toUpperCase()}</span>}
                  <span className="listener-menu__name">{account.name.split(' ')[0]}</span>
                </>
              ) : <span>Your room</span>}
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true"><path d="m3 4.5 3 3 3-3" stroke="currentColor" strokeWidth="1.4" /></svg>
            </button>
            {menuOpen && (
              <div
                className="listener-menu__panel"
                onBlur={(event) => {
                  if (event.relatedTarget instanceof Node && !menuRef.current?.contains(event.relatedTarget)) setMenuOpen(false)
                }}
                onKeyDown={(event) => {
                  event.stopPropagation()
                  if (event.key === 'Escape') { event.preventDefault(); closeMenu() }
                }}
              >
                <div className="listener-menu__intro">
                  <span className="navigation-eyebrow">Your listening room</span>
                  <strong>{signedIn && account ? account.name : 'Make yourself at home.'}</strong>
                  <span>{signedIn && account ? account.email || 'Signed in with Google' : 'Good music. On your terms.'}</span>
                </div>
                <div
                  id="listener-menu" ref={menuItemsRef} role="menu" aria-label="Listener settings" className="listener-menu__items"
                  onKeyDown={(event) => {
                    event.stopPropagation()
                    if (event.key === 'Escape') { event.preventDefault(); closeMenu() }
                    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                      event.preventDefault()
                      const items = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)'))
                      const current = items.indexOf(document.activeElement as HTMLButtonElement)
                      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
                      items[next]?.focus()
                    }
                  }}
                >
                  <button type="button" role="menuitem" onClick={() => openDialog('shortcuts')}><span>Keyboard shortcuts</span><kbd>⌨</kbd></button>
                  {onResetTaste && <button type="button" role="menuitem" onClick={() => openDialog('reset')} disabled={authBusy}><span>Reset taste</span><span aria-hidden="true">↺</span></button>}
                  {onStartOver && <button type="button" role="menuitem" onClick={() => openDialog('start-over')} disabled={authBusy}><span>Start a new room</span><span aria-hidden="true">↗</span></button>}
                  {signedIn && onSignOut && <button type="button" role="menuitem" onClick={() => { closeMenu(); onSignOut() }} disabled={authBusy}><span>{authBusy ? 'Signing out…' : 'Sign out'}</span><span aria-hidden="true">→</span></button>}
                </div>
                {!signedIn && googleClientId && onCredential && (
                  <div className={`listener-menu__account${authBusy ? ' listener-menu__account--busy' : ''}`} aria-busy={authBusy}>
                    <p>Keep your taste with you.</p>
                    <GoogleButton key={googleClientId} clientId={googleClientId} onCredential={onCredential} />
                  </div>
                )}
              </div>
            )}
          </div>
        </nav>
      </header>
      {dialog && (
        <HeaderDialog
          title={dialog === 'shortcuts' ? 'Keep your hands on the keys.' : dialog === 'reset' ? 'A fresh pair of ears?' : 'Start a new listening room?'}
          onClose={() => setDialog(null)} restoreFocus={() => menuButtonRef.current?.focus()}
        >
          {dialog === 'shortcuts' ? (
            <>
              <p className="listening-dialog__description">A few shortcuts for an uninterrupted listen.</p>
              <dl className="shortcut-list">
                <div><dt>Play / pause</dt><dd><kbd>Space</kbd></dd></div>
                <div><dt>Next track</dt><dd><kbd aria-label="Right arrow">→</kbd></dd></div>
                <div><dt>Like this track</dt><dd><kbd>L</kbd></dd></div>
                <div><dt>Less like this</dt><dd><kbd>D</kbd></dd></div>
                <div><dt>Talk to your DJ</dt><dd><kbd>/</kbd></dd></div>
              </dl>
              <p className="listening-dialog__note">Shortcuts take a break while you type.</p>
            </>
          ) : (
            <>
              <p className="listening-dialog__description">
                {dialog === 'reset' ? 'This clears your likes, skips and listening history. Your original genre and mood choices stay, and the DJ starts learning again.' : 'Leave this listener behind and choose your music from the beginning. You’ll get a new room with a fresh listening history.'}
              </p>
              <div className="listening-dialog__actions">
                <button type="button" className="navigation-button navigation-button--outlined" autoFocus onClick={() => setDialog(null)}>Keep listening</button>
                <button type="button" className="navigation-button navigation-button--primary" onClick={() => {
                  const action = dialog === 'reset' ? onResetTaste : onStartOver
                  setDialog(null)
                  action?.()
                }}>{dialog === 'reset' ? 'Reset my taste' : 'Start a new room'}</button>
              </div>
            </>
          )}
        </HeaderDialog>
      )}
    </>
  )
}
