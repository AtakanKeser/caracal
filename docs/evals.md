# Evaluation baselines

Numbers the roadmap's decisions are measured against. Every later change reports the same three
measurements so an improvement is a number, not a feeling. Rerun with the commands under each table;
the ask suite needs a running backend, the other two only the data directory.

## Ask suite (chat understanding), baseline 2026-09-09

`uv run --directory backend python scripts/eval_chat.py` over `backend/evals/asks.yaml`: 128
scenarios in 13 kinds, one fresh profile each, the last turn checked. PASS means the expectation
held; HONEST means the system declined and the scenario allows an honest decline (an accuracy
success, not a fulfilment); FAIL is everything else. Before any Phase 0 fast-path fixes, with the
filter-mapping chat and gpt-5.4-nano as the model:

| kind | n | pass | honest | fail | pass rate |
|---|---|---|---|---|---|
| theme | 10 | 0 | 0 | 10 | 0% |
| occasion | 10 | 2 | 0 | 8 | 20% |
| list | 10 | 2 | 0 | 8 | 20% |
| activity | 10 | 3 | 0 | 7 | 30% |
| negative | 10 | 3 | 0 | 7 | 30% |
| memory | 10 | 2 | 1 | 7 | 20% |
| seed | 10 | 5 | 0 | 5 | 50% |
| era | 10 | 5 | 0 | 5 | 50% |
| control | 10 | 6 | 0 | 4 | 60% |
| record | 8 | 6 | 0 | 2 | 75% |
| mood | 10 | 8 | 1 | 1 | 80% |
| language | 10 | 9 | 0 | 1 | 90% |
| sound | 10 | 10 | 0 | 0 | 100% |
| **all** | 128 | 61 | 2 | 65 | **48%** |

What the failures are, by kind: **theme, occasion, list** need knowledge the catalog does not carry
(what a song is about, when it fits, who won what); they wait for the cards and the planner
(Phases 1–2). **seed** fails when "like X" is answered with a question instead of X's neighbours;
**memory** fails because nothing binds "the same but calmer" to the previous turn (Phase 2).
**activity** fails where the model returned no filters at all ("uyku için", "yoga"). **negative**
fails because the filter language has no exclusion ("not metal", "except Tarkan"). **era** failed on
Turkish decades ("90'lar") and on qualifiers the rules cannot read ("before 1980", "bu yılın");
**control** on Turkish forms ("sustur", "bunu sevmedim"); **record** on a live version (versions are
folded today; see the roadmap decision) and on a name the rules mistook for a mood word.

## Ask suite after the Phase 0 fixes, 2026-09-09

The same suite after the fixes the outside review prompted: unknown values satisfy no rule, hard
rules are never dropped, single-artist requests fill the queue, whole-word keyword matching, the
fast path declines any sentence it cannot read completely (a name, "before", "calmer", "bu yılın"),
Turkish decades ("90'lar", "seksenler") and control phrases ("sustur", "sesi geri aç", "bunu
sevmedim"), controls answered before the cache, and the model told the current year.

| kind | n | pass | honest | fail | pass rate |
|---|---|---|---|---|---|
| theme | 10 | 0 | 0 | 10 | 0% |
| occasion | 10 | 1 | 1 | 8 | 10% |
| list | 10 | 3 | 0 | 7 | 30% |
| memory | 10 | 2 | 1 | 7 | 20% |
| activity | 10 | 4 | 0 | 6 | 40% |
| negative | 10 | 6 | 0 | 4 | 60% |
| language | 10 | 7 | 0 | 3 | 70% |
| seed | 10 | 8 | 0 | 2 | 80% |
| era | 10 | 9 | 0 | 1 | 90% |
| record | 8 | 7 | 0 | 1 | 88% |
| sound | 10 | 10 | 0 | 0 | 100% |
| mood | 10 | 9 | 1 | 0 | 90% |
| control | 10 | 10 | 0 | 0 | 100% |
| **all** | 128 | 76 | 3 | 49 | **59%** |

What remains is the roadmap's work, not tuning: **theme, occasion, list** wait for the cards and the
planner (Phases 1–2); **memory** for context binding (Phase 2); **activity** for a planner that
maps "uyku için" to sound rather than to nothing; the model still bends the filter language where
the schema has no word for what was asked (`artist=turkish` for a language, `artist=(not Tarkan)`
for an exclusion), which the planner's hard/soft conditions and exclusions replace. One record case
(a live version) waits for the versions decision.

## Genre-family purity of the audio space, baseline 2026-09-09

`uv run --directory backend python scripts/eval_spaces.py`: for 4,000 labelled tracks of the hot
tier (popularity known, 164,085 labelled tracks in the pool), the share of the 10 nearest cosine
neighbours in the nine-dimensional dataset feature space that share at least one genre family with
the query, next to the same statistic for random neighbours.

| space | purity@10 | chance |
|---|---|---|
| 9-dim dataset features (`features.npy`) | 0.383 | 0.193 |

Per family (queries ≥ 100): latin 0.512, metal 0.516, hip hop 0.504, pop 0.472, rock 0.457,
electronic 0.453, indie / alternative 0.436, classical 0.417, world 0.385, reggae 0.382, punk 0.334,
funk / disco 0.301, jazz 0.294, soundtrack 0.294, folk / acoustic 0.288, country 0.222, r&b / soul
0.202. The space carries genre, weakly: six of ten neighbours are from another family. A text
embedding of the cards and an audio embedding are both expected to beat this; each will be measured
on the same pool with the same command (`--space data/<file>.npy`).

## Recommendation outcomes

`uv run --directory backend python scripts/metrics.py --days 14`: impressions from the
`recommendations` table joined to feedback and plays. No baseline yet: the impression log started on
2026-09-09 and there are no listeners; the first numbers arrive with the first real sessions.
