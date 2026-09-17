# Caracal — HTTP API (v1)

Base URL in development: `http://localhost:8010` (the frontend reads it from `VITE_API_URL`). All bodies are JSON. There is no login:
a **profile id** is created once and stored by the client; it is passed in the path.

## Types

```ts
type Track = {
  id: string; name: string; artists: string[]; primary_artist: string;
  year: number; popularity: number; duration_ms: number; explicit: boolean;
  genres: string[]; families: string[]; region: string | null;  // language / region tag, null = global
  features: { danceability: number; energy: number; valence: number; acousticness: number;
              instrumentalness: number; speechiness: number; liveness: number; loudness: number; tempo: number };
};
type Video = { track_id: string; video_id: string; title: string | null; source: string | null; duration_s: number | null };
type Preview = { track_id: string; country: string; provider: "itunes" | null; link_url: string | null;
                 apple_track_id: number | null; preview_url: string; artwork_url: string | null; apple_url: string | null;
                 title: string | null; duration_s: number | null };
type MusicConfig = { previews: "itunes"; youtube: boolean; apple_music: boolean; affiliate_token: string | null };
type Plan = { name: "free" | "pro"; llm_limit_per_day: number | null; llm_remaining_today: number | null };
type QueueItem = { track: Track; reason: string; explore: boolean };  // explore = the queue's discovery slot
type Queue = { items: QueueItem[]; label: string; filters: Filter[]; relaxed: boolean; pool_size: number; cold_start: boolean };
type Filter = { feature: string; op: "<" | "<=" | ">" | ">=" | "=" | "between"; value: number | string | boolean | number[] | null };
type Profile = {
  id: string; name: string; created_at: string; locale: string | null;
  onboarding: { families: string[]; decades: number[]; moods: string[]; seed_track_ids: string[] } | null;
  active_filters: Filter[] | null; active_label: string | null;
  // a set put aside for the next visit; waiting = put aside before this visit began and not played since
  held: { track_ids: string[]; note: string | null; context: object | null; made_at: string;
          played_at: string | null; waiting: boolean } | null;
  // active_at = the last sign the listener was here, stamped now by every answer that marks the visit
  stats: { likes: number; dislikes: number; plays: number;
           last_seen_at: string | null; previous_seen_at: string | null; away_seconds: number | null;
           plays_since: number; likes_since: number; new_artists_since: number; active_at: string | null };
  plan: Plan;
};
type Intent = {
  kind: "recommend" | "play" | "control" | "reset" | "chat";
  action: "pause" | "resume" | "skip" | "volume_up" | "volume_down" | "like" | "dislike" | "mute" | "unmute" | null;
  reply: string; filters: Filter[]; query: string | null; provider: string;
  llm_remaining_today: number | null;  // free plan budget after this command; null = unlimited / no LLM
};
```

## Endpoints

| Method | Path | Body | Returns | Notes |
|---|---|---|---|---|
| GET | `/health` | | `{status, catalog_size, interpreter, youtube}` | |
| POST | `/profiles` | `{name?, locale?}` | `Profile` (201) | create a listener; `locale` = `navigator.language`, picks the preview store front |
| GET | `/profiles/{id}` | | `Profile` | 404 if unknown |
| PUT | `/profiles/{id}/onboarding` | `{name?, locale?, families[], decades[], moods[], seed_track_ids[]}` | `Profile` | moods: happy, sad, energetic, calm, dark, focus, party, romantic, nostalgic, angry |
| POST | `/profiles/{id}/queue` | `{size?=8, exclude_ids?[], for_later?}` | `Queue` | fresh queue from taste + active filters; tracks come **without** video; `for_later: true` builds a set to put aside and does not log it as impressions |
| PUT | `/profiles/{id}/held` | `{track_ids[≤50], note?≤300, context?≤4KB, replaces?}` | `Profile` | put a set aside for next time; unknown ids are dropped and `[]` clears the set; **409** while a set is waiting, unless `replaces` equals its `made_at` |
| POST | `/profiles/{id}/held/play` | `{made_at}` | `Queue` | start the set put aside: drops unknown and disliked songs, logs impressions with source `held` and stamps it played; empty `items` when nothing can play; **409** if the set changed |
| POST | `/profiles/{id}/feedback` | `{track_id, kind, source?, progress?}` or `{…, position_s, duration_s}` | `{ok, kind}` (201) | kind: like, dislike, skip, complete; `source`: preview, youtube, apple (a preview completion is a weak signal); `progress` 0..1 says how far the listener got |
| POST | `/profiles/{id}/plays` | `{track_id, video_id?, source?}` | `{ok, play_id}` (201) | call when playback starts; keep `play_id` to report the end |
| PATCH | `/profiles/{id}/plays/{play_id}` | `{listened_ms}` | `{ok}` | how much was actually heard; only ever grows, safe to repeat |
| GET | `/profiles/{id}/history?limit=50` | | `{track, played_at, feedback}[]` | newest first |
| DELETE | `/profiles/{id}/filters` | | `Profile` | clear steering filters |
| POST | `/profiles/{id}/command` | `{message}` | `{intent: Intent, queue: Queue \| null}` | see below |
| GET | `/catalog/families` | | `{name, count}[]` | for onboarding chips |
| GET | `/catalog/search?q=&limit=10` | | `Track[]` | name / artist search, fuzzy |
| GET | `/catalog/tracks?ids=…` | | `Track[]` | several tracks by repeated `ids`, in request order and each once; missing ids are left out; at most 50 (422 above) |
| GET | `/catalog/tracks/{id}` | | `Track` | |
| GET | `/catalog/tracks/{id}/video` | | `Video` | resolves + caches a YouTube video (title/duration matched, embeddability verified); 404 when no convincing video exists; can take 1–3 s the first time |
| POST | `/catalog/tracks/{id}/video/unplayable` | `{video_id}` | `Video` | the embed refused that video; returns an alternative or 404 |
| GET | `/catalog/tracks/{id}/preview?country=tr` | | `Preview` | 30-second clip, artwork and store ids from iTunes (with the Apple Music id) for that storefront; `preview_url` is Apple's own and the browser streams it from there; cached; 404 when no convincing match; **503 + Retry-After** when iTunes is rate limited (retry, do not skip) |
| GET | `/music/config` | | `MusicConfig` | which sound sources this server offers |
| GET | `/music/apple/developer-token` | | `{token, expires_at}` | MusicKit developer token (ES256 JWT) for full playback with the listener's Apple Music subscription; 503 when not configured |

### `/command` semantics

- `control` → `queue` is null; the client performs `intent.action` locally.
- `chat` → `queue` is null; show `intent.reply`.
- `recommend` → the filters are stored on the profile (`active_filters`, `active_label`) and every later
  `/queue` call keeps them. `queue` holds the first batch. If `queue.relaxed` is true the reply explains it.
- `play` → `queue.items[0]` is the requested track, followed by similar tracks. Active filters are untouched.
- `reset` → filters are cleared and `queue` holds a fresh batch from the user's taste.

### Sound sources and plans

- **Free**: the queue plays 30-second previews (`/preview`, an `<audio>` element; works in the background on phones). The web
  client may also offer the YouTube embed as a "full video" mode; it must stay visible and never sit next to ads.
- **Connected Apple Music**: when `MusicConfig.apple_music` is true, the client loads MusicKit JS with the developer token,
  authorises the listener's own subscription and plays the full song by `apple_track_id`.
- **Plans**: every profile has a `plan`. The free plan sends at most `llm_limit_per_day` chat commands to the language
  model per day; afterwards the rule-based interpreter answers (player controls never count).

### Client playback flow

1. `POST /profiles` once, store `id` in localStorage.
2. If `profile.onboarding` is null show onboarding → `PUT …/onboarding`.
3. `POST …/queue` → keep the items client-side. For the current item (and pre-fetch the next),
   `GET /catalog/tracks/{id}/preview` (free) or `GET /catalog/tracks/{id}/video` (YouTube mode) → play it.
4. On play start `POST …/plays` and keep the `play_id`. On the way out of the song `PATCH …/plays/{play_id} {listened_ms}`. On natural end `POST …/feedback {kind:"complete"}`; on skip `{kind:"skip", progress}` with the fraction played. Pass the queue item's `recommendation_id` with any feedback so the impression and its outcome are one row.
5. When the local queue has ≤ 2 items left, `POST …/queue` with `exclude_ids` = ids still queued.
6. If the IFrame player reports an error (codes 2, 5, 100, 101, 150) → `POST …/video/unplayable` and load
   the alternative; on 404 skip to the next item.
