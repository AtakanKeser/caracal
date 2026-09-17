# Caracal roadmap v2: the semantic music brain

Revised 2026-09-09 after an outside review; supersedes v1 of the same day. Every number was measured
on the development Mac or verified against a live service that day; assumptions are marked.

## Goal and definition of done

The product's core, in the founder's words: *the most features for the most songs, new releases
included*, in service of two things: a chat that answers any kind of request realistically and
correctly, and personalization that learns the listener day by day and recommends with precision.

Three dimensions, each with its own question and its own measurement:

| dimension | question |
|---|---|
| coverage | can we find the song, the version or the music knowledge that was asked for? |
| fulfilment | can we pick tracks that satisfy the listener's conditions and context? |
| personalization | do the same listener's recommendations get better over time? |

"The most features" stays the goal, but a feature's value is its accuracy and its measured
contribution to recommendations, not the fact that it is filled in. A wrongly filled language or
theme field raises coverage on paper and worsens the experience, so every record shows both what is
known and what is not.

Done means:

1. Every request kind in the ask suite has a path through the system; the suite scores ≥ 90% on the
   hot tier, reported per kind. A request the system cannot satisfy and says so correctly counts as
   an accuracy success, never as fulfilment; the two are reported separately.
2. Hard conditions are never silently removed.
3. A song missing from the catalog can be searched for, added and played when a source exists.
4. The conversation can refer to earlier requests and sessions.
5. New songs join recommendations before all their analyses are finished.
6. Every recommendation is linked to what happened to it, and the link is measured.

## Decisions taken on 2026-09-09

- **Versions are separate records.** Live, acoustic, remix, demo and instrumental versions are not
  folded into the studio track by name normalisation (v1's `DEDUPE_SUFFIX_RE` did). A version-type
  field, alternative ids and equivalent-version handling in the queue arrive in Phase 2; record
  identities change now, while there are no listeners to disrupt. Merges keep a redirect from the
  old id to the new one.
- **Hard constraints are never relaxed.** Genre/family, artist, year, explicit and language stay in
  force; a queue may come back short (3 instead of 8, even 0) with an honest note. Only soft
  preferences (the audio proxies a mood word turns into) give way, in a fixed order; then recently
  played tracks are allowed back; the reply says what gave way. *Implemented the same day.*
- **Phase order follows the review**: measure and fix → semantic recommendation on the existing
  audio space → context and on-demand records → audio pilot → scale-up → learning. Bulk audio
  processing is approved, and gated on the pilot's results.
- **The card model was chosen in the pilot** (run 2026-09-09): gpt-5.4-nano. The two retrieve
  identically, and the model that is cheaper per token turned out to cost twice as much per song,
  because it reasons: 646 output tokens against 78. See `docs/evals.md`.
- Store previews are processed and discarded, never stored or served; the founder accepted the grey
  area of bulk processing.

## Principles adopted from the review

- **Unknown is a state.** A year of 0, an unmeasured popularity, an unset explicit flag, a missing
  language or theme never satisfies a rule about that value: an unknown year is not "before 1980",
  an unknown language is not "only Turkish", an unknown flag is not "clean". Language and region
  are different things; language supports several values, instrumental and unknown.
  *Implemented the same day for year, popularity and explicit (`explicit_known` column).*
- **Provenance per field.** Card information is not all equally trustworthy:

  | kind | example | use |
  |---|---|---|
  | sourced metadata | artist, release date, version | filtering, record matching |
  | source-backed fact | contest result, documented subject | factual requests |
  | measured / estimated audio | preview tempo, key estimate, audio embedding | similarity, fit |
  | model inference | fits a night drive, romantic atmosphere | recommendation signal |
  | unknown | not enough data on language or theme | kept as a gap |

  Fields carry their source or method, timestamp, model and pipeline version, confidence or
  verification state, and for audio the clip they came from. LLM output stays `model_inference`;
  it never turns into a sourced fact. A metadata card never contains an invented year.
- **No single `feature_source`.** A track may hold Spotify features, preview DSP results and a CLAP
  embedding at once: source flags, not one enum.
- **Explicit request beats general taste. A missing signal is not a negative signal. Vectors from
  different models are never compared directly. A new model is judged on the same records as the
  old one. The reranker orders the candidates it is given; it adds no songs and no facts.**
- **One queue builder for every path**, including "after this specific song": hard rules, duplicate
  and equivalent-version checks, artist fatigue and diversity, exclusions, playback fitness, and
  discovery that never violates the active request. Artist and region quotas are contextual: a
  single-artist request is not broken by "one track per artist". *The artist part was implemented
  the same day.* High 9-dim similarity is a diversity heuristic, never proof of the same song.
- **Three memories**, kept apart: the active conversation ("more upbeat than these"), the listening
  session ("like last night": real records — session time, tracks played, feedback — not only an
  LLM summary; the listener's timezone resolves "morning" and "last night"), and standing
  preferences ("no metal from now on") created only from explicit intent, visible, editable and
  removable in the UI. A temporary request never becomes a standing rule by itself.
- **Cache policy.** Context-free interpretations are shared; binding to personal history happens
  per listener and session; personalised rankings are never served as shared answers; card, model
  or catalog version changes invalidate what depends on them; final explanations are not replayed
  blindly to other listeners. The intent cache stores a hash of the normalised message *and* the
  structured plan beside it; that is documented, not described as "only a hash".
- **Jobs are repeatable and resumable**: states pending / running / retry / done / failed /
  no-source; job ids bound to record and pipeline version so a re-trigger never repeats a model call
  or an audio analysis; transient provider errors are never persisted as "this song does not exist";
  retries with backoff and per-provider rate limits.
- **Catalog and index versions ship together** under a manifest that ties id order, vector model
  and card version; equal row counts are not proof of consistency; the API never switches to a
  half-built version. (Today the build overwrites files in place and the API is stopped by hand.)
- **No rewrite.** FastAPI app, SQLite for listeners, events, enrichment records and jobs, the
  existing catalog files and FTS5 search, the existing 9-dim features, a new E5 text index, a CLAP
  index added gradually, and enrichment/analysis workers outside the API. No graph database, no
  distributed recommender, no microservices.

## Architecture

### Components (inside one application, separately testable)

| component | responsibility |
|---|---|
| request interpretation | structure what the listener wants (rules fast path, then the planner) |
| context resolution | bind "yesterday's", "like this one", "a bit calmer" to real history |
| record resolution | bind song and artist names to the right catalog record and version |
| candidate generation | gather candidates from text, audio, taste and neighbour sources |
| ranking | score candidates against the request and the listener |
| queue building | apply hard rules, diversity, playback fitness |
| explanation | tell the listener what was actually done |
| worker | collect data, write cards, compute embeddings and DSP |

### One card per song, three signals

| signal | source | hot-tier size | licence |
|---|---|---|---|
| card: metadata + knowledge fields with provenance | catalog + gpt-5.4-nano or gpt-5-nano | text | model output |
| text embedding of the card | multilingual-e5-small, 384-d | 219 MB fp16 | MIT |
| audio embedding + DSP (bpm, key, mode, LUFS, rms, spectral) | LAION CLAP 512-d, librosa, pyloudnorm, ffmpeg | 292 MB fp16 | Apache 2.0 / ISC / MIT |
| co-listening neighbours | ListenBrainz via MusicBrainz ids, where a match exists | top-50 per track | CC0 |

Evidence: e5-small matched 6 of 6 Turkish requests to the right English card and embeds 516 real
cards/s here — the hot tier in 9 minutes, the whole 2.2M catalog in about 71 (an earlier 1,416/s
came from short synthetic text); gpt-5.4-nano wrote accurate cards for well-known
songs, Turkish included, and "low" with empty lists for pieces it did not know (70 in + 86 out
tokens per song); ListenBrainz returned 100 co-listening neighbours per recording. Essentia's models
are CC BY-NC-SA and therefore out; MERT is CC BY-NC.

### Record identity

A stable internal id; the current catalog ids and alternative ids; title, artists, duration; version
type when known; Apple, Deezer and MusicBrainz counterparts with how each match was made and its
confidence. Several store records may represent one recording; a live and a studio version stay two
recordings. Matching priority: a trusted shared id; then artist + title + duration + version
together; an ambiguous match is never auto-confirmed. MusicBrainz matching is not a precondition
for anything; features that need it (ListenBrainz neighbours, AcousticBrainz features) apply to the
records that have a match. Catalog updates never break likes or history.

### Tiers and priority

- **Hot tier** is the working set kept in RAM (frequently used vectors and the metadata they need),
  with eviction by use and memory limits; enrichment results are kept permanently regardless.
  The popularity-known ≈283k records are the sensible bulk slice (960 sampled recommendations were
  100% from it), but the job order is not popularity alone.
- **Cold tier**: the remaining ≈1.9M: name index (FTS5), metadata card, int8 text embedding
  memory-mapped on disk (≈0.7 GB). Searched in chunks when the hot tier answers weakly, but also
  for an explicit name, a rare record, a specific sub-genre or a discovery need.
- **Recent index**: a small index for records added on demand or from charts, merged into the next
  catalog version.
- **Enrichment priority**: 1) what a listener asked for or tried to play; 2) what active listeners
  like but lacks features; 3) new songs without audio features; 4) frequently recommended or
  currently charting records; 5) under-represented genres and languages; 6) the rest of the bulk
  slice and the long tail.

### Request path

1. **Rules fast path** only for commands whose meaning is fully determined: whole-word keyword
   matching, no negation, at most one genre word, no named song or artist. *Fixed the same day:
   "sad" no longer fires inside "sadece"; two genre words go to the model.*
2. **Planner** (LLM, cached by normalised text + plan version): request kind (recommend, specific
   record, factual list, control, preference update); hard conditions; soft preferences; a semantic
   description; sound descriptors from a fixed vocabulary; seed records; a history reference;
   exclusions (artist, record, version, feature); unresolved parts. The backend validates the plan;
   an unsupported feature is surfaced, never silently dropped.
3. **Context resolution**, then **record resolution** (title/artist → FTS5 → id; "like X" → X's
   audio and text neighbours; a membership set for "Eurovision winners" first, neighbours never
   added to it by themselves).
4. **Candidate generation**, weighted by request kind:

   | request | main source | then |
   |---|---|---|
   | theme / occasion | card and text search | fit to the request, then taste |
   | seed similarity | audio, text and neighbours | the direction the listener asked for |
   | numeric feature | the feature filter | context and taste |
   | history reference | the session's records | the requested change |
   | general | taste | session, novelty, diversity |

   Text, audio and neighbour scores are not treated as equivalent; the first combination is simple
   and explainable, with weights tuned on the evaluation set. Candidates that satisfy the hard
   rules are sought inside every channel.
5. **Rerank** only for request kinds where its contribution is measured, with bounded candidates
   and tokens; it orders, it never adds.
6. **Queue building** and **explanation**: the active request is kept with its seeds and context,
   so a refill continues the same request; unplayed items may be re-ranked when the request
   changes, a new seed arrives, several strong negatives accumulate or a standing rule changes;
   the playing track is never replaced by small events. Hard rules kept, soft ones relaxed in order,
   fewer tracks rather than the wrong ones, and the reply states what gave way.

### Listener model

- Separate taste signals from text and from the existing audio features; session preferences from
  recent interactions; explicit like and dislike kept strong; skips read with context and listened
  time (exists); general taste kept apart from the current request. Consecutive skips move the
  session first, not the long-term taste.
- Taste clusters as an experiment: twenty likes do not justify four clusters; without support and
  stability the simpler profile is used. Hour-of-day and weekday are weak signals while data is
  scarce: a few jazz completions one morning create no "morning jazz" rule.
- ListenBrainz neighbours are an additional signal where a match and enough coverage exist; a
  service failure never stops the main flow.
- **Event log before any learned ranker.** Recommendation record: what was recommended, in what
  order, why (listener, session, request and queue ids; recommendation id and position; record id;
  candidate source and discovery flag; score components; model, catalog and plan versions).
  Listening event: playback source; play start; listened time and clip/track length; skip,
  completion, like, dislike; playback error; an event id for de-duplication. Being queued is not
  being heard; a never-played track is never a negative example.
- Ranker experiment after ≥ 2,000 valid outcomes; production only after a time-split evaluation, a
  comparison with the weighted method, per-playback-source checks, shadow running, a limited
  controlled trial if traffic allows, and a rollback path. Training when meaningful new data has
  accumulated, not nightly by rule.

### Runtime

API process ≈ catalog 1.1 GB + hot indexes ≈ 0.5 GB + e5-small ≈ 0.5 GB, before card reads,
neighbour lists, the framework, concurrent requests and index swaps: a 4 GB machine is a starting
target, not a guarantee. CLAP runs offline only (descriptor vectors precomputed). Workers, never the
API, run enrichment and analysis. One listener command never starts an unbounded number of model
calls; planner, rerank and internal token costs are logged separately from the free plan's daily
command budget.

## Phases

| phase | delivers | exit condition |
|---|---|---|
| 0 — baseline and fixes | ask suite, recommendation/event log, fast-path and filter fixes | baseline recorded; hard-rule and unknown-value tests pass |
| 1 — semantic recommendation | metadata cards, E5 index, planner, hybrid retrieval on the existing 9-dim space | measured improvement over today on chosen request kinds |
| 2 — context and new records | session references, cache policy, active plan, record identity with versions, on-demand ingestion | new-record and history-reference scenarios pass end to end |
| 3 — audio pilot | DSP/CLAP on the 949 featureless records and listener requests, plus a representative comparison set | quality, time and match results support the bulk decision |
| 4 — scale-up | hot-tier enrichment, durable jobs, manifest-versioned indexes, neighbour coverage | growth without quality loss, acceptable resource use |
| 5 — learning | session adaptation, standing preferences, taste clusters, ranker experiments | verified listener benefit over the simple method |

Explanations, preference management and "analysis pending" ship with the capability they belong
to, not in a final UI phase. Harmonic transitions and key-based queue shaping wait until the core
recommendation succeeds.

**Phase 0 progress (2026-09-09):** unknown year/popularity/explicit no longer satisfy rules
(`explicit_known` added to the build); hard rules are never dropped and the reply states what gave
way (`dropped` in the API, the frontend badge); single-artist requests fill the queue; whole-word
keyword matching; the fast path declines two genre words; relaxed filters are no longer persisted
onto the profile. Still open in Phase 0: the ask suite, the event log, `metrics.py`,
`eval_spaces.py`, the language field as its own unknown-aware value.

**Phase 1 progress (2026-09-09).** The card builder, the enricher and the index are written and
measured: metadata cards for the whole hot tier (282,864), the knowledge-first wording, `e5-base`,
and the card search wired into the queue next to audio similarity — asked only when the rules cannot
read the message, since a request they read completely is already fully expressed as filters. The
index is optional; without it the app runs exactly as before. What the measurements settled:
metadata cards alone are a fuzzy title search (12% recall@5), the wording of the card matters more
than it should because this model's cosines sit in a 0.08-wide band, `e5-base` beats `e5-small` at
every index size, `gpt-5.4-nano` beats `gpt-5-nano` on cost and honesty at identical retrieval, and
the writing rate had to go from one batch at a time to eight. `language` is now its own field, filled from
the cards — 29,982 tracks and 56 languages from the first 53k cards, with the region tag left doing
its own job, since plenty of Turkish artists sing in English. A song with no language recorded
matches no language rule, so "türkçe rap" is answered as Turkish-language hip hop where that is
known and by the turkish family where it is not. What remains in Phase 1 is enrichment coverage,
which dominates every other number measured.

**Phase 3 progress (2026-09-10).** The pilot answered its question and the bulk pass is running.
CLAP from the thirty-second clips puts 0.480 of a song's ten nearest neighbours in a family it
shares, against 0.354 for the datasets' nine features, winning in all twenty families on a balanced
sample. The space is wired into the recommender as a second similarity term: a listener's likes are
turned into a vector in it, and every song scores its distance from the *average* match among songs
that have been listened to, so a song nobody has reached yet sits at zero — exactly average — and
coverage decides how many songs the term can move, never who wins by default. That is what makes it
safe to ship while the pass is a few per cent in. Measured end to end through the whole scorer
(`scripts/eval_taste.py`): held-out neighbours at 0.177 on the nine features alone and 0.219 with
both, chance 0.091. The weight is 3.0, just above the measured parity of 2.4, because the curve is
flat above it and a larger one only drowns out popularity, region and artist fatigue. Two families
get worse and eighteen better; see docs/evals.md.

**Phase 3 details.** Pinned per analysis: preview provider and matched record, clip length, decode
and sampling settings, CLAP checkpoint, DSP version, pipeline version, outcome. Outputs: CLAP
embedding, tempo, key and mode estimates, clip loudness and RMS, selected spectral features,
measurement confidence and usability. Thirty-second clip results are never presented as the whole
track's definitive features. Decision criteria: seed-similarity quality, fit to sound descriptions,
success of relative changes ("calmer", "more upbeat"), the contribution of new songs, same-genre
neighbourhood as a secondary metric, real total time per record, data and cost per successful
analysis. Regression into the old 9-dim space only where it supports an existing filter accurately.
Rough machine budget for the later bulk run: 285k × ~1 s / 8 cores ≈ 10 h of CPU (CLAP unmeasured),
150–285 GB of downloads, about a day of Deezer-first preview resolution.

**Void since 2026-09-17.** The bulk run happened — 173,028 songs between 10 and 12 September — and
should not have. Store previews may not be downloaded or analysed: Apple's are "streamed only, and
not downloaded, saved, cached", for promotion; Deezer's terms allow no commercial use and no data
derived from the service. The job is parked (`scripts/extract_audio.py` refuses to run), what it
measured is quarantined (`caracal.audio.LICENSED_AUDIO` is empty) and waits for
`scripts/purge_unlicensed.py`. Audio analysis comes back only for audio licensed for analysis. The
measured cost of doing without: held-out neighbours 0.219 → 0.177 (chance 0.091). Artist-level
co-listening from ListenBrainz is the intended replacement (56.7 % of matched songs, family purity
0.705 against CLAP's 0.480), once the catalog is keyed by MBID.

**Phase 2 details, on-demand ingestion.** Search the supported stores → match on title, artist,
duration and version → create an internal record when confidence suffices → save the metadata card
and the playback match → add to the recent index → queue card enrichment and audio analysis → merge
into the next catalog version. Two states: *ready* (found, searchable, playable with a source) and
*enrichment pending*. Match ambiguity, no preview and provider access are separate outcomes; no
promise that every feature is complete within minutes. New-music collection keeps the accumulating
country charts, separates "new release" from "currently popular", stores date and date precision
(not only the year), records the last successful update per country and source, and keeps
metadata records that lack a preview (YouTube playback exists). Coverage promises are made per
supported country and provider.

## Evaluation

At least 120 scenarios from the start, covering all 12 kinds: sound, mood, occasion, theme, seed
similarity, factual list, era, language/region, activity, negative conditions, conversation
memory, playback control. Some multi-turn. Turkish, misspellings, obscure records, new songs,
version distinctions and missing metadata are deliberately included. A fixed hold-out set is
separated from the examples used during development; success is never declared on the same few
songs and sentences the system was tuned on.

| area | first acceptance target |
|---|---|
| hard conditions | zero violations in the defined tests |
| metadata filters | unknown values never mismatched |
| theme / occasion | Precision@5 ≥ 80% on labelled, fulfillable requests |
| end-to-end fulfilment | ≥ 80% first, ≥ 90% later |
| request kinds | each reported separately; control commands cannot hide the average |
| card accuracy | error rate reported by field and source kind |
| playback | match success and actual playback success measured separately |
| performance | p50, p95 and time-to-first-sound tracked |
| personalization | comparative result against the current method |

Audio and text models are also compared on the same song pool, so a difference is attributable to
the model rather than to catalog coverage.

## Costs, memory, privacy, risks

**Cards** (verified 2026-09-09: gpt-5.4-nano $0.20 in / $1.25 out per M tokens; gpt-5-nano
$0.05 / $0.40; Batch API ≈ 50% off; 70 in + 86 out tokens per song, before prompt overhead, retries
and verification):

| records | 5.4-nano standard | 5.4-nano batch | 5-nano standard | 5-nano batch |
|---|---|---|---|---|
| 285k | ≈ $35 | ≈ $17 | ≈ $11 | ≈ $5.5 |
| 2.2M | ≈ $268 | ≈ $134 | ≈ $85 | ≈ $43 |

Batching 16 songs per call and the Batch API are separate optimisations, and both are now in
`enrich_cards.py`: live at eight requests at a time when the cards are wanted now, or `--batch` to
send the work at half price and `--collect` to write down what came back.

**Privacy.** Standing preferences visible and deletable; the structured data needed for conversation
context defined explicitly; no unnecessary raw conversation text kept; retention configurable;
deleting history or preferences also updates personal caches and derived profiles; shared cards and
personal memory live in different data areas.

**Risks and mitigations.** Card errors at medium confidence → confidence-weighted scoring, a "wrong
info" report, verification priority for asked-about facts, frequently recommended records,
low-confidence or contradictory fields and reported records. Rate limits and bans → resumable jobs,
backoff (the "Deezer first" that stood here is void: Deezer is off since 2026-09-17). RAM growth → tiers, eviction, int8 cold index. Ranker overfitting → minimum
samples, regularisation, shadow mode, rollback. CLAP's text side is English-only → the planner
writes English descriptors; e5's cross-lingual matching is verified.

**Planning ranges** (not commitments; a part-time calendar follows the hours actually available):
Phase 0: 1–2 focused days. Phase 1: 3–5. Phase 2: 2–4. Phase 3: 3–5 plus pilot machine time.
Phase 4: 2–4 of infrastructure work plus the bulk runs. Phase 5: depends on usage data, which
development days cannot accelerate.

**First concrete product delivery:** "Şımarık gibi ama daha sakin" resolved to the right seed, fitting
tracks found, conditions kept, the queue continuing the request; the same release handles theme,
factual-list, history-reference and new-record scenarios under separate evaluations.
