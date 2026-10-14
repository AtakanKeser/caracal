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
| 5 | `build_mb_catalog.py` | 1–4 | `data/mb/catalog.parquet`, `catalog_meta.json`, `search.sqlite`, `id_remap.parquet` | |
| 6 | `migrate_history.py` | 5, the live database (read only) | `data/mb/caracal.sqlite3`: a copy with the history on the new ids | |
| 7 | `plan_cards.py` | 5 | `data/mb/card_order.parquet` and the cost of each budget; asks no model | |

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
MusicBrainz recordings" on.

## Not done yet

- Cards for the new catalog (`enrich_cards.py` reading `data/mb/`), in `plan_cards.py`'s order.
  They cost money and wait for a decision.
- The recommender's terms for the new sources: listens in place of Spotify popularity, masked
  where unknown, and taste from the cards in place of audio features (the 2026-09-12 note).
- The switch-over: catalog, indexes and card vectors published together under one manifest, the
  migrated database put in place, then the Spotify-derived files purged.
