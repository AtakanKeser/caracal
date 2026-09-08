/**
 * Google Identity Services ("Sign in with Google") — minimal typings and a one-time loader.
 * The library renders its own button and hands us an ID token; the backend verifies it.
 */

export interface GoogleCredentialResponse {
  credential: string
  select_by?: string
}

interface GoogleIdConfig {
  client_id: string
  callback: (response: GoogleCredentialResponse) => void
  ux_mode?: 'popup' | 'redirect'
  auto_select?: boolean
  cancel_on_tap_outside?: boolean
  itp_support?: boolean
}

interface GoogleButtonOptions {
  type?: 'standard' | 'icon'
  theme?: 'outline' | 'filled_blue' | 'filled_black'
  size?: 'large' | 'medium' | 'small'
  text?: 'signin_with' | 'signup_with' | 'continue_with' | 'signin'
  shape?: 'rectangular' | 'pill' | 'circle' | 'square'
  logo_alignment?: 'left' | 'center'
  width?: number
  locale?: string
}

export interface GoogleIdApi {
  initialize(config: GoogleIdConfig): void
  renderButton(parent: HTMLElement, options: GoogleButtonOptions): void
  prompt(): void
  disableAutoSelect(): void
}

declare global {
  interface Window {
    google?: { accounts: { id: GoogleIdApi } }
  }
}

const SCRIPT_SRC = 'https://accounts.google.com/gsi/client'

let loader: Promise<GoogleIdApi> | null = null

/** Loads the Identity Services script once and resolves with `google.accounts.id`. */
export function loadGoogleIdentity(): Promise<GoogleIdApi> {
  if (loader) return loader
  loader = new Promise<GoogleIdApi>((resolve, reject) => {
    const existing = window.google?.accounts?.id
    if (existing) {
      resolve(existing)
      return
    }
    const script = document.createElement('script')
    script.src = SCRIPT_SRC
    script.async = true
    script.defer = true
    script.onload = () => {
      const api = window.google?.accounts?.id
      if (api) resolve(api)
      else reject(new Error('Google Identity Services loaded without accounts.id'))
    }
    script.onerror = () => {
      loader = null
      reject(new Error('Could not load Google sign-in'))
    }
    document.head.appendChild(script)
  })
  return loader
}
