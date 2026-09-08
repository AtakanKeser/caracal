# Fennec AI DJ — HTTP API (v1)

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
type QueueItem = { track: Track; reason: string; explore: boolean };  // explore = the queue's discovery slot
type Queue = { items: QueueItem[]; label: string; filters: Filter[]; relaxed: boolean; pool_size: number; cold_start: boolean };
type Filter = { feature: string; op: "<" | "<=" | ">" | ">=" | "=" | "between"; value: number | string | boolean | number[] | null };
type Profile = {
  id: string; name: string; created_at: string; locale: string | null;
  onboarding: { families: string[]; decades: number[]; moods: string[]; seed_track_ids: string[] } | null;
  active_filters: Filter[] | null; active_label: string | null;
  stats: { likes: number; dislikes: number; plays: number };
};
type Intent = {
  kind: "recommend" | "play" | "control" | "reset" | "chat";
  action: "pause" | "resume" | "skip" | "volume_up" | "volume_down" | "like" | "dislike" | "mute" | "unmute" | null;
  reply: string; filters: Filter[]; query: string | null; provider: string;
};
```

## Endpoints

| Method | Path | Body | Returns | Notes |
|---|---|---|---|---|
| GET | `/health` | | `{status, catalog_size, interpreter, youtube}` | |
| POST | `/profiles` | `{name?, locale?}` | `Profile` (201) | create a listener; `locale` = `navigator.language`, seeds the language preference |
| GET | `/profiles/{id}` | | `Profile` | 404 if unknown |
| PUT | `/profiles/{id}/onboarding` | `{name?, locale?, families[], decades[], moods[], seed_track_ids[]}` | `Profile` | moods: happy, sad, energetic, calm, dark, focus, party, romantic, nostalgic, angry |
| POST | `/profiles/{id}/queue` | `{size?=8, exclude_ids?[]}` | `Queue` | fresh queue from taste + active filters; tracks come **without** video |
| POST | `/profiles/{id}/feedback` | `{track_id, kind, progress?}` or `{…, position_s, duration_s}` | `{ok, kind}` (201) | kind: like, dislike, skip, complete; `progress` 0..1 says how far the listener got (skips are weighed by it) |
| POST | `/profiles/{id}/plays` | `{track_id, video_id?}` | `{ok}` (201) | call when playback starts |
| GET | `/profiles/{id}/history?limit=50` | | `{track, played_at, feedback}[]` | newest first |
| DELETE | `/profiles/{id}/filters` | | `Profile` | clear steering filters |
| POST | `/profiles/{id}/command` | `{message}` | `{intent: Intent, queue: Queue \| null}` | see below |
| GET | `/catalog/families` | | `{name, count}[]` | for onboarding chips |
| GET | `/catalog/search?q=&limit=10` | | `Track[]` | name / artist search, fuzzy |
| GET | `/catalog/tracks/{id}` | | `Track` | |
| GET | `/catalog/tracks/{id}/video` | | `Video` | resolves + caches a YouTube video (title/duration matched, embeddability verified); 404 when no convincing video exists; can take 1–3 s the first time |
| POST | `/catalog/tracks/{id}/video/unplayable` | `{video_id}` | `Video` | the embed refused that video; returns an alternative or 404 |

### `/command` semantics

- `control` → `queue` is null; the client performs `intent.action` locally.
- `chat` → `queue` is null; show `intent.reply`.
- `recommend` → the filters are stored on the profile (`active_filters`, `active_label`) and every later
  `/queue` call keeps them. `queue` holds the first batch. If `queue.relaxed` is true the reply explains it.
- `play` → `queue.items[0]` is the requested track, followed by similar tracks. Active filters are untouched.
- `reset` → filters are cleared and `queue` holds a fresh batch from the user's taste.

### Client playback flow

1. `POST /profiles` once, store `id` in localStorage.
2. If `profile.onboarding` is null show onboarding → `PUT …/onboarding`.
3. `POST …/queue` → keep the items client-side. For the current item (and pre-fetch the next),
   `GET /catalog/tracks/{id}/video` → load `video_id` into the YouTube IFrame player.
4. On play start `POST …/plays`. On natural end `POST …/feedback {kind:"complete"}`; on skip `{kind:"skip", progress}` with the fraction played.
5. When the local queue has ≤ 2 items left, `POST …/queue` with `exclude_ids` = ids still queued.
6. If the IFrame player reports an error (codes 2, 5, 100, 101, 150) → `POST …/video/unplayable` and load
   the alternative; on 404 skip to the next item.
