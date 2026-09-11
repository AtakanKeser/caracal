# Caracal Studio

A personal music station with a record shop's eye for design. The music is the main event:
an album sleeve, a turning record, a few good directions, and controls that stay within reach.

## Visual identity

Warm cream (`#f3f0e8`) and ink (`#262822`) carry the application. Vermilion (`#c84b31`)
marks choices. The record stage and permanent transport use deep olive (`#242b23` and
`#1c231c`); the play button is pale chartreuse (`#d9e5a7`). Fine dividers and restrained
corners keep the structure clear. Inter carries the interface; occasional serif type belongs
to the printed sleeve illustrations.

The Caracal mark remains the original geometric desert cat. Its two colors follow
`--accent` and `--tuft`. The logo is an identity, not a repeating ornament.

## Composition and behavior

- Desktop: a 188px navigation sidebar, the record stage, and a tabbed queue/request panel.
- Mobile: a compact header and stacked content, with permanent playback controls. The extra
  controls menu keeps volume, mute, and negative feedback available at every width.
- The transport stays visible while browsing the queue, writing requests, or exploring scenes.
- Focus view gives the cover and current track the room. Escape returns to the application;
  `/` opens and focuses the request composer from either view.
- Three original sleeve illustrations are working listening directions: After hours,
  Headspace, and Off duty. They submit actual requests to the existing recommendation service.
  A caracal lives inside each sleeve's figure, in that sleeve's own inks: asleep on the top
  record, perched on the arch, strolling across the sun.
- Artist and decade actions start contextual requests. Queue explanations expand in place.
- A sleep timer with 5/15/30/60-minute presets and a custom 1–120-minute duration uses a wall-clock deadline. Playback stays suspended after
  expiration until the listener explicitly plays again. Changing listeners cancels the timer.
- After a like, a few songs are put aside for the next visit. The topbar offers them
  ("Waiting for you") only when the server says they were put aside before this visit began;
  playing them replaces the queue like a request does.
- Onboarding has three optional steps and keeps choices when moving back or skipping ahead.

Real album artwork always takes precedence; missing art gets a printed record sleeve.
The record rotates only during playback. Decorative equalizer bars use catalog tempo;
they do not represent a measured audio waveform. Respect reduced motion throughout.

## Interaction standards

Use native controls, meaningful names, visible focus, and usable touch targets. Dialogs trap
focus, close with Escape, and restore their trigger. Music shortcuts must not intercept typing,
native button activation, source navigation, or expanded dialog interactions. Every meaningful
action needs a selected state, an inline acknowledgment, or a concise notification.

Label previews and full-song sources accurately. Keep copy specific and brief. Original API
behavior, recommendation logic, account handling, and playback providers remain the source
of truth. Stored artist, year, and recommendation text should never be embellished with
invented facts.

## Files

- `src/styles.css`: shared tokens, primitives, accessibility, motion.
- `src/studio.css`: shell, focus view, scenes, tabs, timer popover.
- `src/player.css`: cover, vinyl, source controls, permanent transport.
- `src/listening-panels.css`: queue explanations and requests.
- `src/navigation.css`: navigation, account, history, dialogs, notifications.
- `src/onboarding.css`: first-session setup and connection splash.
