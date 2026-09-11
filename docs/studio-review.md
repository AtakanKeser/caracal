# Caracal Studio review

The first listening-room design is preserved at `bcb7547` on
`codex/listening-room-redesign`. The second design lives on `codex/caracal-studio`.

## What changed

The page is now an application shell with a permanent transport. Album artwork and a
playback-linked vinyl record define the main stage; a fixed desktop sidebar contains
navigation, the active direction, and account controls. Queue and requests share a
compact tabbed panel. On phones, playback remains available while scrolling, including
volume, mute, and negative feedback through More controls.

New useful interactions include focus view, contextual artist/decade requests, three
original listening-scene sleeves, expandable recommendation explanations, and a sleep
timer with presets and a custom 1–120-minute duration. Onboarding is a three-step flow
that preserves optional choices. Existing accounts, APIs, catalog, and playback providers
remain connected to the interface.

## Validation

- `npm run build`: TypeScript and production Vite build pass.
- `npm run lint`: no warnings or errors.
- `git diff --check`: clean.
- Real local backend: onboarding genre/mood/decade selection, keyboard song search and
  selection, profile creation, preview playback, source switching, and queue refresh.
- Scene request: After hours submitted a real request and returned a jazz/soul queue.
- Sleep timer: a real one-minute deadline paused a playing preview at 17 seconds;
  explicit Play resumed from that position rather than restarting the track.
- Like acknowledgment and keyboard L after clicking the playback button.
- Focus view, Escape, and `/` returning to the request composer.
- Mobile More controls: mute/unmute, volume slider, and negative feedback are reachable.
- Listening history, liked filter, native dialog focus restoration.
- Desktop and 390px/320px mobile visual review; rotating vinyl no longer causes horizontal
  overflow; long titles and artist lists remain readable.
- Reduced-motion CSS reviewed for every animation; source controls and panel tabs retain
  keyboard navigation.

Full YouTube playback could not be confirmed inside the embedded browser, although the
source layout and iframe lifecycle were checked. Apple Music is not configured in the
local backend, so subscribed playback and Google account sign-in were not exercised.
Some provider previews expired or were unsupported during testing; the existing player
skipped these and continued with playable tracks.
