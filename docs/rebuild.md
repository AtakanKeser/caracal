# Rebuilding the catalog from open sources

The catalog in use (`data/catalog.parquet`) comes from Spotify-derived datasets and is being
replaced (docs/roadmap.md; the launch review). The new one is built beside it, in `data/mb/`, from
three CC0 sources, and nothing in the app reads it until the switch-over. This is the order the
scripts run in, what each needs and what each leaves behind. Everything they write lives under
`data/`, which is never committed.

| step | script | needs | writes | time (2026-10) |
|---|---|---|---|---|
| 1 | `extract_mb_recordings.py` | network: MusicBrainz's core export, streamed, never stored (7.6 GB) | `data/raw/musicbrainz/recording_facts.parquet`: dates, lengths, versions, languages of 40.5 M recordings | 14 min |
| 2 | `match_catalog.py` | the canonical dump, the facts | `data/probe/matching/matches.csv`: the old catalog's songs and their recordings | 5 min |
| 3 | `fetch_listens.py` | network: ListenBrainz's popularity API | `data/raw/listenbrainz/popularity.parquet`: listens and listeners per canonical recording | ~3.5 h, resumable |
| 4 | `fetch_wikidata.py` | network: the Wikidata Query Service | `data/raw/wikidata/artists.parquet`, `genres.parquet` | ~75 min, cached |
| 5 | `build_mb_catalog.py` | 1–4 | `data/mb/catalog.parquet`, `catalog_meta.json`, `search.sqlite`, `id_remap.parquet` | 19.5 min, 4.1 GB at peak |
| 6 | `fetch_neighbours.py` | 5; network: ListenBrainz labs | `data/raw/listenbrainz/artist_neighbours.parquet`: co-listened artists | ~10 min, resumable |
| 6b | `fetch_similar_recordings.py` | 5; network: ListenBrainz labs | `data/raw/listenbrainz/similar_recordings.parquet` and `data/mb/recording_neighbours.parquet`: songs played in the same sessions, for records with 1,000 listeners or more | hours, resumable |
| 6c | `extract_mb_links.py` | network: MusicBrainz's core export, streamed again | `data/raw/musicbrainz/recording_links.parquet`, `release_links.parquet`: YouTube videos and Apple Music pages | 11 min |
| 6d | `map_record_links.py` | 5, 6c | `data/mb/record_links.parquet`: those links on the records they play, version by version | 3 min |
| 7 | `migrate_history.py` | 5, the live database (read only) | `data/mb/caracal.sqlite3`: a copy with the history on the new ids | seconds |
| 8 | `plan_cards.py` | 5 | `data/mb/card_order.parquet` and the cost of each budget; asks no model | seconds |

The canonical dump itself (`data/raw/musicbrainz/canonical_musicbrainz_data.csv` and its archive,
which holds the redirect table) was downloaded once, by hand, from MetaBrainz.

## What decides what

- **Scope** (`build_mb_catalog.py`): canonical recordings with at least `--min-listeners`
  listeners on ListenBrainz (100), each release language's `--language-floor` most listened (20,000)
  whatever their count, and every song a listener of ours was shown, played or judged, matched with
  certainty. ListenBrainz's listeners are mostly English-speaking: without the floor, 100 listeners
  kept 5,522 Turkish and 2,618 Korean recordings on half the data. `measure_scope.py` reports what
  each threshold and floor keeps per language and per stratum of the open-sources sample.
- **Popularity** is the listeners' percentile within the record's language, so that the scorer's
  popularity term does not carry ListenBrainz's English lean; the global one is kept beside it.
- **Records**: a canonical group split by version (`caracal/versions.py`); the record is the
  original version where the group holds one. A song in the history adds the version it maps to.
- **Ids**: `mb-` and sixteen hex digits of the SHA-1 of the canonical recording and the version.
- **Fields**: the year is the version's earliest release, bootlegs aside; the language is the one
  most of its releases are written in; families come from Wikidata's genres with the rule in
  `wikidata_genres.py`, and turkish and latin also from the artist's country or the release
  language; popularity is the listeners' percentile, and unknown where ListenBrainz has none.
- **What the new sources cannot say** is marked so: no explicit flag (`explicit_known` false) and
  no Spotify audio features (`has_features` false).

The measurements behind these choices are in `docs/evals.md`, from "Matching our songs to
MusicBrainz recordings" on. Three scripts report on a build without changing it:
`measure_mb_catalog.py` (fields, shares and the sample's coverage beside the old catalog),
`measure_mb_search.py` (the app's search finding the history's songs in both catalogs) and
`measure_scope.py` (what each threshold and floor would keep).

## The switch-over, still to do

In the order they depend on each other:

1. **The loader.** `caracal/catalog.py` loads `features.npy` and the meta's `similarity_features`,
   `feature_means` and `feature_stds`, and asserts the matrix has a row per song. The new catalog has
   no audio features. The loader takes a catalog without them (`similarity` scores zero, as
   `has_features` already says), until the taste space below replaces them.
2. **Cards.** `enrich_cards.py --data-dir <abs>/data/mb --model gpt-5.4-nano --limit N --batch`, then
   `--collect` with the same `--data-dir`, then `build_cards.py --tier hot --data-dir ../data/mb
   --only-carded --card-model gpt-5.4-nano`. The cards are written to the live database under the
   new ids, so the migration carries them over; each batch's output is also kept in
   `data/mb/raw/`. The first 100,000 cost $3.90 (2026-10-15, `docs/evals.md`).
3. **The scorer's terms** (the 2026-09-12 note): `popularity` is already the within-language
   percentile of ListenBrainz listeners, masked by `pop_known`; a co-listening term reads
   `artist_neighbours.parquet` (`fetch_neighbours.py`); taste moves from audio features to a
   64-dimensional projection of the card vectors. CLAP stays quarantined. Done on 2026-10-15: the
   co-listening term (`W_COLISTEN`, 0.5, reading `data/mb/artist_neighbours.parquet`), and a queue
   takes one record of a song by the catalog's song keys, where the near-duplicate rule compares
   audio vectors the new catalog does not have. The song-level term (`W_SONGSIM`, reading
   `data/mb/recording_neighbours.parquet`) followed the same day. Still open: taste from the card
   vectors.
4. **Playback links.** `video_links` and `preview_links` are keyed by the old ids.
   `migrate_history.py` copies the ones that may still be served to the new ids (YouTube videos the
   Data API found, iTunes previews); the rest resolve again on demand, under the new titles. Where
   `record_links.parquet` names a record's YouTube videos or Apple song, they are checked or looked
   up first (one unit for fifty videos, against a search's hundred).
5. **Evals** on the new catalog before anything switches: the ask suite, the taste and next-song
   evals. The old baselines do not carry over, since their pools and labels were Spotify's (the
   2026-09-12 note).
6. **The switch**: catalog, search index and card vectors published together under one manifest,
   the migrated database (`migrate_history.py`) put in place, then the Spotify-derived files purged
   (`purge_unlicensed.py`, and the old catalog).
