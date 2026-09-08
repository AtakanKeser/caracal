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

## Palette ("desert at night")

| Token | Hex | Used for |
|---|---|---|
| `--bg` | `#0f0e0c` | Page background, `theme-color` |
| `--panel` / `--panel-2` / `--panel-3` | `#17150f` / `#1d1a13` / `#26221a` | Cards, inputs, hover surfaces |
| `--border` / `--border-strong` | `#2a2620` / `#3a352c` | Hairlines, button borders |
| `--text` / `--muted` / `--faint` | `#efe7d8` / `#9b9282` / `#6f675a` | Body copy, secondary copy, hints |
| `--accent` | `#e2953f` | Tawny caracal fur: the mark, primary buttons, progress, focus rings, artwork glow |
| `--accent-hover` | `#f2a955` | Hover state of accent surfaces |
| `--accent-soft` | `rgba(226, 149, 63, .16)` | Tinted fills (own chat bubbles, seed chips, focus halo) |
| `--sand` | `#ecc98f` | Cream belly: pills, steering label, slider thumbs, the selected source |
| `--tuft` | `#17130f` | Ear-tuft black: the mark's tufts and eyes, dark pill backgrounds ("30 s preview", selected source) |
| `--like` | `#7dd3a3` | Like state |
| `--dislike` | `#e8788a` | Dislike state, errors, offline banner |

## Storage keys

`caracal.profileId` (profile id; `fennec.profileId` is copied over once on boot),
`caracal.volume` (0–100), `caracal.mode` (`preview` | `youtube` | `apple`).
