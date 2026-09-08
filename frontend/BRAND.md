# Caracal — brand notes (web client)

**Name:** Caracal. A desert cat with tall black-tufted ears (Turkish *karakulak*). Use "Caracal"
everywhere the product speaks: page title, header wordmark, chat greeting ("Hey, I am Caracal…"),
onboarding copy, Media Session album name, aria labels.

## Mark

A minimal geometric caracal head: a round head, two tall pointed ears with small dark tufts at the
tips, two eyes. Drawn in a 24×24 viewBox and readable at 16 px.

| File | What it is |
|---|---|
| `src/components/CaracalMark.tsx` | React component; fills with `var(--accent)` / `var(--tuft)` so it follows the theme |
| `public/caracal-mark.svg` | Standalone mark, 256×256, transparent background |
| `public/caracal-wordmark.svg` | Mark + "Caracal" wordmark (system-font `<text>`), horizontal, for dark backgrounds |
| `index.html` | Favicon: the same mark as a data-URI SVG |

## Mascot

`src/components/CaracalMascot.tsx` is the DJ itself: a stylised caracal head, front view, in a
240×240 viewBox. Proportions that make it read as a caracal at a glance: ears about 45 % of the
head height, black tufts about 20 % of the ear, inner-ear shading, almond eyes with big pupils and
a dark line running out from the outer corner, brow marks and tear lines, a cream (`--sand`)
muzzle and chest, tawny fur gradient (`--accent-hover` → `--accent` → deeper tawny `#c4742a`).
It is medium (120 px, 88 px under 900 px wide) in the player card next to the track title, large
(260 px, 200 px on phones) as the onboarding hero, and mid-size on the splash screen.

Every pose is a CSS transform on a named group (`.mascot__body`, `__head`, `__ear`, `__pupil`,
`__lid`, `__open`, `__squint`); nothing is re-rendered per frame.

| Mood | When | What moves |
|---|---|---|
| `idle` | nothing is playing / onboarding | slow breathing (3.8 s), blink every 4–7 s |
| `listening` | a track is playing | ears perked (+5°), head bobs once per beat: `60 / tempo` s from the track's `features.tempo` |
| `thinking` | the DJ chat is waiting for a reply | ears angled back (−17°), pupils up-left, small head tilt |
| `happy` | 1.2 s after a like (button, `L`, or chat) | ears wiggle twice, eyes squint into arcs |
| `sleepy` | playback paused / autoplay blocked | lids half down, ears relaxed, slower breathing |

On pointer devices the pupils follow the cursor by at most 3 px on screen (`--px`/`--py` set on
the SVG, no React state). `prefers-reduced-motion` freezes every pose, the blink and the pupils.

Small caracal touches (`src/components/Decor.tsx`): `PawPrint` (step bullets in onboarding, next
to the plan line), `PawDots` (three paw pads that step in turn while the DJ thinks),
`TailSpinner` (a curled tawny tail with a dark tip, spinning, for every "loading" state),
`CaracalSilhouette` (sitting side view, the page watermark), the ear-tip motif before every
`.section-title` and the hero eyebrow (CSS `::before`), and a paw-print trail up the hero's edge.

## Palette ("desert at night")

| Token | Hex | Used for |
|---|---|---|
| `--bg` | `#0f0e0c` | Page background, `theme-color` |
| `--panel` / `--panel-2` / `--panel-3` | `#17150f` / `#1d1a13` / `#26221a` | Cards, inputs, hover surfaces |
| `--border` / `--border-strong` | `#2a2620` / `#3a352c` | Hairlines, button borders |
| `--text` / `--muted` / `--faint` | `#efe7d8` / `#9b9282` / `#6f675a` | Body copy, secondary copy, hints |
| `--accent` | `#e2953f` | Tawny caracal fur: the mark, primary buttons, progress, focus rings, artwork glow fallback |
| `--accent-hover` | `#f2a955` | Hover state of accent surfaces |
| `--accent-soft` | `rgba(226, 149, 63, .16)` | Tinted fills (own chat bubbles, seed chips, focus halo) |
| `--sand` | `#ecc98f` | Cream belly: pills, steering label, slider thumbs, the selected source, watermark |
| `--tuft` | `#17130f` | Ear-tuft black: the mark's tufts and eyes, dark pill backgrounds, the segmented thumb |
| `--plum` | `#2b1a2e` | Deep night plum: the third ambience blob and the album-card gradients |
| `--like` | `#7dd3a3` | Like state, heart burst |
| `--dislike` | `#e8788a` | Dislike state, errors, offline banner |

## Typography

Loaded from Google Fonts in `index.html` (`display=swap`, preconnected):

| Token | Face | Used for |
|---|---|---|
| `--font-display` | **Sora** 600/700 | The hero headline, the wordmark, the track title, splash titles |
| `--font` | **Inter** 400/500/600 | Everything else (UI, chat, labels) |

Both fall back to the system sans stack, so nothing breaks offline.

## Motion

Rules: animate only `transform`, `opacity` and `filter` (the one exception is the progress ring's
`stroke-dashoffset`, updated four times a second from `currentTime / duration`); stagger with
custom properties (`--i`) instead of per-item state; sync to the music with `--beat`
(`60 / tempo` s) and `--energy` from the track features; never touch the Web Audio API
(`createMediaElementSource` can silence cross-origin clips). Shared easing: `--ease-out`
(`cubic-bezier(.2,.8,.2,1)`). Everything respects `prefers-reduced-motion`.

| Where | Motion |
|---|---|
| Ambience | three radial-gradient blobs (accent 8 %, sand 6 %, plum) drifting over 44–58 s behind the page; a static film-grain overlay at 5 %; the watermark silhouette at 4.5 % bottom-right |
| Onboarding hero | headline gradient sweep (6 s, alternating); six blurred album cards drifting 17–31 s; mascot pops in; steps rise in 90 ms apart; chips fade-lift in 28 ms apart |
| Player artwork | new cover slides in from the right with scale .96 → 1 and fade, the old one slides out left; a glow behind the cover takes its colour from the artwork (canvas sample, `--accent` fallback) and pulses every two beats while playing; the progress ring hugs the cover |
| Equaliser | six bars beside the title scaled by tempo (`--beat`) and energy, frozen when paused |
| Segmented control | the dark thumb slides between options (340 ms) |
| Like / dislike / next | eight hearts burst from the like button and the mascot goes `happy`; a dislike shakes the card (420 ms); the queue re-cascades 40 ms per item on every change |
| Chat | bubbles slide-fade in (user from the right, DJ from the left); paw-pad dots while thinking |
| Buttons | soft accent glow on hover, `scale(.95)` on press; the play button glows brighter |
| Toasts | slide down from the top-right (full width on phones) |
| Modal | pops in with scale .96 → 1; history rows rise 30 ms apart |

## Storage keys

`caracal.profileId` (profile id; `fennec.profileId` is copied over once on boot),
`caracal.volume` (0–100), `caracal.mode` (`preview` | `youtube` | `apple`).
