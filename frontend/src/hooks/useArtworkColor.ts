import { useEffect, useState } from 'react'

/** Side of the tiny canvas the artwork is shrunk onto before averaging. */
const SAMPLE_SIZE = 24
const CACHE_LIMIT = 64

const cache = new Map<string, string | null>()

function remember(url: string, value: string | null): void {
  if (cache.size >= CACHE_LIMIT) {
    const oldest = cache.keys().next().value
    if (oldest !== undefined) cache.delete(oldest)
  }
  cache.set(url, value)
}

/**
 * The dominant colour of a decoded image as an `hsl()` string, biased toward vivid pixels and
 * lifted so it always glows on the dark page. Throws when the canvas is tainted (no CORS).
 */
function sampleColor(img: HTMLImageElement): string | null {
  const canvas = document.createElement('canvas')
  canvas.width = SAMPLE_SIZE
  canvas.height = SAMPLE_SIZE
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  if (!ctx) return null
  ctx.drawImage(img, 0, 0, SAMPLE_SIZE, SAMPLE_SIZE)
  const { data } = ctx.getImageData(0, 0, SAMPLE_SIZE, SAMPLE_SIZE)

  let r = 0
  let g = 0
  let b = 0
  let total = 0
  for (let i = 0; i < data.length; i += 4) {
    const pr = data[i] ?? 0
    const pg = data[i + 1] ?? 0
    const pb = data[i + 2] ?? 0
    const max = Math.max(pr, pg, pb)
    const min = Math.min(pr, pg, pb)
    const saturation = max === 0 ? 0 : (max - min) / max
    const brightness = max / 255
    // Vivid, bright pixels shape the glow; near-black and grey pixels barely count.
    const weight = 0.08 + saturation * brightness
    r += pr * weight
    g += pg * weight
    b += pb * weight
    total += weight
  }
  if (total === 0) return null

  const rn = r / total / 255
  const gn = g / total / 255
  const bn = b / total / 255
  const max = Math.max(rn, gn, bn)
  const min = Math.min(rn, gn, bn)
  const l = (max + min) / 2
  const d = max - min
  let h = 0
  let s = 0
  if (d > 0) {
    s = d / (1 - Math.abs(2 * l - 1))
    if (max === rn) h = ((gn - bn) / d) % 6
    else if (max === gn) h = (bn - rn) / d + 2
    else h = (rn - gn) / d + 4
    h = (h * 60 + 360) % 360
  }
  const hue = Math.round(h)
  const sat = Math.round(Math.max(0.4, Math.min(0.85, s)) * 100)
  const light = Math.round(Math.max(0.48, Math.min(0.66, l)) * 100)
  return `hsl(${hue} ${sat}% ${light}%)`
}

/**
 * Samples the artwork's dominant colour on a canvas (needs a CORS-enabled image). Returns null
 * until it is known or when sampling fails, so the caller falls back to `--accent`.
 */
export function useArtworkColor(url: string | null): string | null {
  const [result, setResult] = useState<{ url: string | null; color: string | null }>({ url: null, color: null })

  useEffect(() => {
    if (!url || cache.has(url)) return
    let cancelled = false
    const img = new Image()
    img.crossOrigin = 'anonymous'
    img.decoding = 'async'
    img.onload = () => {
      if (cancelled) return
      let color: string | null = null
      try {
        color = sampleColor(img)
      } catch {
        // Tainted canvas or a blocked read: the accent colour stands in.
        color = null
      }
      remember(url, color)
      setResult({ url, color })
    }
    img.onerror = () => {
      if (cancelled) return
      remember(url, null)
      setResult({ url, color: null })
    }
    img.src = url
    return () => {
      cancelled = true
    }
  }, [url])

  if (url === null) return null
  const cached = cache.get(url)
  if (cached !== undefined) return cached
  return result.url === url ? result.color : null
}
