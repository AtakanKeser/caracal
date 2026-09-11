# Caracal — the listening room

Caracal is a personal music station. The interface should feel like a good record shop:
knowledgeable, welcoming, and particular about the details. Keep the music in the foreground.

## Visual language

- Warm paper (`#f5f3ed`), ink (`#252923`), and fine ruled dividers establish the page.
- Cobalt (`#2849da`) identifies interactive choices. Use it sparingly and consistently.
- The player is a dark olive instrument (`#272e25`), with a pale chartreuse play control.
- Inter carries the interface. An occasional Georgia italic supplies the editorial contrast.
- Use open layouts and clear type hierarchy. Rounded corners are small and functional.
- Real album artwork has priority. Missing covers get a purpose-built record sleeve;
  queue miniatures use deterministic geometric sleeve illustrations without extra network requests.

## Identity

The name is **Caracal**, the desert cat with tall black-tufted ears (Turkish *karakulak*).
The existing geometric mark remains in `src/components/CaracalMark.tsx`. Its colors follow
`--accent` and `--tuft`; individual surfaces may override them. The favicon uses the same
geometry. Older mascot illustrations are retained as source assets but are not part of the
listening room layout.

## Interaction

Every action has an appropriate response: pressed and selected states, an inline status,
a loading indicator, or a notification. Motion explains a change; it should not compete
with the music. Sleeves enter gently, a like has a brief pulse, and source selection is immediate.
Honor `prefers-reduced-motion` everywhere. Decorative equalizers follow catalog tempo;
they do not claim to visualize the actual audio waveform.

Use native controls, meaningful accessible names, visible focus, and at least 44px touch
controls for the main transport. Native dialogs trap focus, close with Escape, and restore
the trigger. Global music shortcuts preserve native text and button keyboard behavior.

## Voice

Keep the interface in English. Write like a considerate host: short, specific, and useful.
“Press play. Settle in.” is welcome; claims about magic or intelligence are unnecessary.
Label 30-second previews and full-song sources accurately. Empty and failed states should
always suggest a useful next action.

## Styles

- `src/styles.css`: tokens, primitives, page composition, shared accessibility and motion.
- `src/player.css`: artwork, playback sources, transport, and feedback.
- `src/listening-panels.css`: request composer and upcoming track list.
- `src/navigation.css`: header, listener menu, history, dialogs, and notifications.
- `src/onboarding.css`: first-session preferences, song search, and connection splash.
