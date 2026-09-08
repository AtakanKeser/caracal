/**
 * Maps a BCP 47 language tag (navigator.language) to the iTunes storefront country the
 * preview endpoint expects. Unknown languages fall back to the US storefront.
 */

/** Languages that name a storefront on their own (no region subtag needed). */
const LANGUAGE_TO_COUNTRY: Readonly<Record<string, string>> = {
  tr: 'tr',
  pt: 'br',
  en: 'us',
  de: 'de',
  fr: 'fr',
  es: 'es',
  it: 'it',
  nl: 'nl',
  ja: 'jp',
  ko: 'kr',
  ru: 'ru',
  pl: 'pl',
  sv: 'se',
  da: 'dk',
  nb: 'no',
  nn: 'no',
  no: 'no',
  fi: 'fi',
  el: 'gr',
  cs: 'cz',
  hu: 'hu',
  ro: 'ro',
  uk: 'ua',
  he: 'il',
  ar: 'sa',
  hi: 'in',
  th: 'th',
  vi: 'vn',
  id: 'id',
  ms: 'my',
  zh: 'cn',
}

export const DEFAULT_COUNTRY = 'us'

/** Region subtags the iTunes Search API does not serve; mapped to the nearest storefront. */
const REGION_ALIASES: Readonly<Record<string, string>> = {
  uk: 'gb',
  // Older Safari builds report "en-419" (Latin America) — pick the largest storefront there.
  '419': 'mx',
}

export function storefrontCountry(language: string | null | undefined): string {
  if (!language) return DEFAULT_COUNTRY
  const parts = language.trim().toLowerCase().split(/[-_]/)
  const lang = parts[0] ?? ''
  // A two-letter region subtag wins ("tr-TR" → tr, "en-US" → us, "pt-PT" → pt).
  for (const part of parts.slice(1)) {
    if (/^[a-z]{2}$/.test(part)) return REGION_ALIASES[part] ?? part
    if (/^\d{3}$/.test(part)) return REGION_ALIASES[part] ?? DEFAULT_COUNTRY
  }
  return LANGUAGE_TO_COUNTRY[lang] ?? DEFAULT_COUNTRY
}

/** The storefront for this browser. */
export function detectCountry(): string {
  return storefrontCountry(typeof navigator === 'undefined' ? null : navigator.language)
}
