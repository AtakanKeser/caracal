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

## Card retrieval, metadata-only cards, 2026-09-09

`uv run --group ml --directory backend python scripts/eval_cards.py`: the ask suite's theme, occasion
and list scenarios name songs a good answer would contain. This measurement drops the filters and the
queue and asks only whether the text index can reach one of those songs: embed the listener's
sentence, embed the cards, look at the nearest.

With cards built from catalog metadata alone (name, artists, year, style, region — 282,864 hot-tier
tracks, `intfloat/multilingual-e5-small`):

| kind | scenarios | recall@5 | recall@20 | recall@50 |
|---|---|---|---|---|
| theme | 10 | 20% | 30% | 30% |
| list | 10 | 10% | 10% | 20% |
| occasion | 5 | 0% | 0% | 0% |
| **all** | 25 | **12%** | **16%** | **20%** |

The failures say exactly what a metadata card is: a fuzzy title search. "düğün için şarkılar"
returns songs with wedding words in the *title* ("Evleniyor", "The Wedding Band"), "yağmur hakkında"
returns "Kış Yağmuru" and "Yaz Yağmuru", "ayrılık şarkıları" returns songs called "Sözde Ayrılık".
Nothing in a metadata card says what a song is about, so nothing can match a request that asks. This
is the gap the model-written half of the card exists to close, and this table is what it has to beat.

Throughput, measured on the same run: 282,864 cards embedded in 563 s (516 cards/s, 217 MB of
float16), so the whole 2.19M-track catalog is about 71 minutes. An earlier estimate of 1,416 cards/s
came from short synthetic cards; real cards are longer.

## Designing the card, 2026-09-09

Two things were tried on the same 25 knowledge scenarios, on a subsample of the hot tier that
contains every song the suite expects, so a full 9-minute rebuild was not needed to compare.

**How the card is worded** (20,429 cards, 429 of them carrying model-written knowledge,
`multilingual-e5-small`):

| card wording | recall@5 | recall@20 |
|---|---|---|
| metadata first, knowledge appended | 16% | 24% |
| metadata only, no title | 8% | 20% |
| **knowledge first, then metadata** | **28%** | **36%** |
| knowledge first, no title | 12% | 36% |

Knowledge first wins, and dropping the title hurts — several expected songs are found partly by
their name. The reason the arrangement matters at all is that this model's cosines all sit between
0.80 and 0.88 whatever is asked, so a small difference decides a large difference in rank: with the
knowledge appended at the end, "Marry You" scored 0.8097 for "düğün için şarkılar" against 0.8582
for a song merely *called* "Evleniyor", and landed 27,412th.

**Which embedding model**, same cards, knowledge-first wording, four index sizes:

| index | e5-small recall@5 | e5-base recall@5 | e5-small recall@20 | e5-base recall@20 |
|---|---|---|---|---|
| 429 cards, all carrying knowledge | 44% | 64% | 52% | 76% |
| 5,429 cards (429 with knowledge) | 32% | 40% | 40% | 60% |
| 20,429 cards (429 with knowledge) | 28% | 40% | 40% | 48% |
| 60,429 cards (429 with knowledge) | 24% | 32% | 32% | 44% |

`multilingual-e5-base` wins all eight comparisons, so it is what the index is built with: 768
dimensions instead of 384 (434 MB of float16 for the hot tier, kept in float16 and multiplied in
chunks so a query does not allocate a float32 copy) and about three times the build time.

The other axis is coverage, and it is the larger one: recall falls steadily as un-enriched cards are
added to the index, because a card with no knowledge in it can still win on its title. Every number
above was measured with 429 of the tier's 283k cards enriched, so they are a floor, not a forecast.

## Choosing the card writer, 2026-09-09

Both candidates wrote cards for the same 550 songs — the ones the ask suite expects, plus 100
little-known tracks to see whether a model admits ignorance. The decision rule agreed beforehand was
"pick the cheaper if quality is equal", where quality means retrieval: the same cards, the same
wording, the same index, only the writer differing.

| | gpt-5.4-nano | gpt-5-nano |
|---|---|---|
| recall@5 / @20 on the knowledge scenarios | 40% / 48% | 40% / 48% |
| output tokens per song | 78 | 646 |
| cost for this run | $0.061 | $0.143 |
| projected cost for the 283k hot tier | **$31** | **$74** |
| time for 550 songs | 403 s | 2,188 s |
| says "high confidence" about songs the suite asks for | 56% | 77% |
| admits "low confidence" on little-known songs | 25% | 9% |
| language left "Unknown" | 17% | 3% |

They retrieve identically, so the tie-break is everything else, and it is not close.
`gpt-5-nano` is the cheaper model per token and more than twice as expensive in practice, because it
is a reasoning model: 646 output tokens per song against 78, five times the wall-clock. It is also
markedly more willing to claim it knows a song — 9% "low" on little-known tracks against 25% — which,
for a card that becomes a search index, is the wrong direction. **gpt-5.4-nano is what the catalog
gets carded with.**

Throughput, separately: one batch at a time is 1.4 songs/s, which is 56 hours for the hot tier. The
requests are independent, so they now go out eight at a time (only the SQLite writes are serialised),
which brings it to about 7 hours; the Batch API would halve the cost again for a run that can wait.

## Card retrieval with 18,914 knowledge cards, 2026-09-09

The same measurement after the model-written half arrived for 30k tracks (18,914 of which the writer
stood behind), on the e5-base index with the knowledge-first wording:

| kind | scenarios | recall@5 | recall@20 | recall@50 |
|---|---|---|---|---|
| theme | 10 | 30% | 40% | 50% |
| list | 10 | 30% | 30% | 40% |
| occasion | 5 | 0% | 20% | 40% |
| **all** | 25 | **24%** (was 12%) | **32%** (16%) | **44%** (20%) |

Doubled, and the remaining failures were the same shape as before: titles. "düğün için şarkılar"
now returns "Kır Düğünü", "ayrılık şarkıları" returns a song called "Ayrilik", "yağmur hakkında"
returns "Kış Yağmuru" — all of them cards among the 264k that carry no knowledge yet and can only
match on their name. Coverage is 6.7% of the tier; it is the variable that dominates every other
one measured here.

End to end, the ask suite is unchanged at 59%, and the reason is worth writing down rather than
tuning away: its theme and occasion scenarios name the songs a good answer would contain, and those
lists are Western ("Marry You", "Perfect", "Last Christmas"). Asked "düğün için şarkılar" the system
now answers with Tarkan's "İkimizin Yerine", Kenan Doğulu's "Doktor" and Serdar Ortaç's
"Karabiberim" — whose cards say, in order, wedding, wedding, wedding. For a listener whose region
preference is Turkish that is the better answer, and the suite scores it as a miss. Two things
follow: the card search does reach the queue and does what it was built for, and the suite needs
Turkish expected answers alongside the English ones before its theme and occasion rows mean what
they claim to.

## A question is asked only of cards that can answer it, 2026-09-09

Adding more knowledge did not help: 18,914 knowledge cards gave 24% recall@5, and 30,658 gave the
same 24%. The prediction that coverage dominates was wrong in that range, and the reason is in the
earlier table — what hurts is not the absence of knowledge but the presence of 252k cards that have
none and can still win on their titles. So the search now skips them: a card without the
model-written half can match nothing but a name, and name search is what the FTS5 index is for.

| searched | recall@5 | recall@20 | recall@50 |
|---|---|---|---|
| every card (282,864) | 24% | 28% | 44% |
| only cards carrying knowledge (30,658) | **36%** | **44%** | **52%** |

Theme scenarios go from 30% to 50% at 5, and the search touches ten times fewer vectors. As
enrichment covers the tier the two rows converge, so this costs nothing later.

End to end the ask suite is still 59%, and the reason is now specific rather than general: the
retrieval is no longer what fails. The parses are. "İstanbul hakkında şarkılar" is parsed as
`artist = İstanbul`, which narrows the pool to 62 tracks by bands with Istanbul in their name;
"ayrılık şarkıları" becomes `genre = chill / lo-fi`; "yağmur hakkında şarkılar" becomes
`genre = world`. A hard filter is never relaxed, by design, so the card search can only reorder
whatever the mis-parse left in the pool. This is what the planner in Phase 2 is for: a request whose
meaning is semantic should carry a description, not a genre the model had to invent to have
something to say.

## What actually limits card retrieval, 2026-09-09

Two hypotheses were tested against the same 30,658 knowledge cards. The first was wrong.

**The title inside the card is not the problem.** Tracing one scenario made it look obvious: asked
"ayrılık şarkıları", the index put songs *called* "Ayrilik" and "The Breakup" above Adele's "Someone
Like You", whose card says in as many words "Good for breakup" and "A heartbreaking breakup ballad".
Removing the title makes it worse:

| card contents | recall@5 | recall@20 | recall@50 |
|---|---|---|---|
| **knowledge, then title and metadata (today)** | **36%** | **48%** | **52%** |
| knowledge, artist, no title | 28% | 36% | 44% |
| knowledge only | 36% | 40% | 48% |

The title costs some scenarios and wins more of them, so it stays. This is the second wording
hypothesis this work has produced and the second to be settled by measurement rather than argument.

**The language of the request is the problem.** The same Adele card, the same index, three ways of
asking the same thing:

| query | rank of the song whose card says "Good for breakup" |
|---|---|
| "songs about a breakup" | 226 |
| "breakup songs" | 344 |
| "ayrılık şarkıları" | 3,290 |

An order of magnitude, from the language alone. The cards are written in English and the model
bridges Turkish only weakly. Two ways out: a stronger multilingual encoder, or the planner writing
an English description of what the listener asked for — which is what the roadmap already has it
doing, for exactly this reason.

## Where the ask suite stands, 2026-09-09 (end of the day)

Three identical runs scored 61%, 61% and 62%, and only one kind moved between them, by one scenario:
that is the noise floor, and nothing smaller than two scenarios should be read as a change.

| kind | at the start of the day | now |
|---|---|---|
| control | 60% | 100% |
| era | 50% | 100% |
| sound | 100% | 100% |
| mood | 80% | 90% |
| record | 75% | 88% |
| seed | 50% | 80% |
| language | 90% | 70% |
| activity | 30% | 60% |
| negative | 30% | 50% |
| list | 20% | 30–40% |
| memory | 20% | 20% |
| occasion | 20% | 10% |
| theme | 0% | 0% |
| **all** | **48%** | **61%** |

The last three rows are the honest state of the work: theme, occasion and memory are what the cards
and the planner exist to fix, and only the first half of that is built. Retrieval reaches the right
song for 36% of knowledge scenarios at 5 and 52% at 50, but the queue cannot use it while the parse
imposes a genre the listener never asked for or answers a music request with conversation instead of
a queue — five of those scenarios come back with no queue at all. Language slipped because the rules
now answer more requests themselves, and one of them ("korece pop") they answer worse than the model
did; that is a rule to fix, not a measurement to explain away.

## The planner, 2026-09-10

A request has two halves, and until now the model had somewhere to put only one of them. Everything
had to become a filter, so "songs about Istanbul" became `artist = İstanbul` and "ayrılık şarkıları"
became `genre = chill / lo-fi`. The plan now carries a description as well — one English sentence
about what the songs should be, matched against the cards — plus preferences it inferred, songs it
was told to start from, and what to keep out.

| kind | before the planner | after |
|---|---|---|
| theme | 0% | 60% |
| occasion | 10% | 60% |
| activity | 60% | 100% |
| mood | 90% | 100% |
| record | 88% | 100% |
| negative | 50% | 70% |
| list | 30–40% | 70% |
| language | 70% | 70% |
| seed | 80% | 60% |
| memory | 20% | 20% |
| sound, era, control | 100% | 100% |
| **all** | **61%** | **77%** |

Adding the conversation took it to **80%**, the roadmap's first acceptance target. What reaches the
model is what the listener is in the middle of — the request steering the queue, how it was
described, the songs just played — and only when the new message leans on it. A message that stands
on its own is sent without any of it, so "sad 90s rock" stays one shared answer rather than becoming
a different question for every listener; the context is part of the cache key, so two listeners in
the same place still share theirs. Follow-ups went from 20% to 40%, and nothing else moved down.

Three things were found on the way there, and two of them were mine.

**The answer was hiding half the request.** The preferences the model inferred and the exclusions it
recorded were appended to the filter list *after* the response object had been built, and pydantic
had already copied the list — so they steered the queue but never reached the client, and the suite
could not see them either. Mood went from 40% to 100% and activity from 40% to 100% on that fix
alone, with no change to the prompt.

**A preference shapes the queue as firmly as a condition.** Measured on the real catalog over ten
queues: `energy >= 0.7` as a condition gives eight tracks out of eight above that line, and as a
preference it gives the same eight. The difference between them is whether they may be given up
when the pool runs dry, not whether the listener was heard — so the suite counts either as
understanding the request.

**The parser was not deterministic.** No temperature was set, so the same sentence became a mood
filter in one run and a description in the next; theme scored 80%, then 60%, then 30% across three
runs of the same code. Pinned to 0 it is stable, which also makes the intent cache worth having.

## What a difference has to be to count, 2026-09-10

Three runs of identical code, with the intent cache cleared between them so every parse was made
afresh:

| | run a | run b | run c |
|---|---|---|---|
| **all** | 80% | 81% | 80% |

| kind | scenarios passed | spread |
|---|---|---|
| theme | 6, 5, 4 | 2 |
| seed | 6, 7, 8 | 2 |
| list, memory, language, era, negative | — | 1 |
| sound, mood, activity, control, occasion, record | — | 0 |

The total is steady to a scenario; individual kinds are not. Theme and seed move by two either way
between identical runs, which is a fifth of those rows, so a single run cannot tell a real
improvement from a shuffle. Two changes were read as regressions during the day's work and were
neither. From here, nothing under two scenarios on one kind, or two on the total, is treated as a
change; the six stable kinds are the ones where a single scenario means something.

The parser is pinned to temperature 0 and is still not deterministic — the provider does not promise
it — and the queue keeps a small random term of its own, which is what the remaining movement is.

## Reading the shortlist, 2026-09-10

The card index finds the right song and then buries it. Measured over the knowledge scenarios:

| | @5 | @20 | @50 | @200 | @1000 |
|---|---|---|---|---|---|
| a right answer is in the top… | 36% | 44% | 52% | **76%** | **92%** |

Everything between five and two hundred is a song the app has already found and does not play. So
the model now reads that shortlist — two hundred songs with what is known about each, about ten
thousand tokens and a fifth of a cent — and says which of them actually answer the request. It runs
only where meaning is in play: a genre or a decade is already exactly answered, and a request that
named its own songs has nothing to choose between (leaving those alone recovered the two scenarios
the first version cost).

What it picks, traced on three requests:

| request | chosen, with their rank in the index |
|---|---|
| ayrılık şarkıları | We Are Never Ever Getting Back Together (#15), idontwannabeyouanymore (#19), Turning Tables (#39), All Too Well (#42), Last Kiss (#54), Out Of The Woods (#173) |
| İstanbul hakkında şarkılar | Istanbul (Not Constantinople) (#1), İstanbul'da Sonbahar (#3), Sensiz İstanbul'a Düşmanım (#4), İstanbul İstanbul Olalı (#5) |
| yağmur hakkında şarkılar | Why Does It Always Rain On Me? (#2), Feels Like Rain (#3), It's Raining Again (#6), Rain (#7) |

Those are answers. The suite scores them as misses, and this is where its theme and occasion rows
stop meaning what they claim: they ask for one of a handful of named songs — "someone like you |
adele", "back to black | amy winehouse" — and a queue of Taylor Swift breakup songs is not on the
list. The total stayed at 80% and theme fell to 30%, both of which say more about the measurement
than about the queue.

The strict lists stay as they are: they are a floor that cannot be argued with, and widening them
to fit today's output would be worth nothing tomorrow. What is needed alongside them is a judge that
reads the request and the songs that came back — names and artists only, never the cards that
retrieved them — and says whether they answer it.

## A second opinion, 2026-09-10

`scripts/eval_judge.py` asks a model whether the songs that came back answer the request. It sees
what a listener would — the request in their own words, and the titles and artists that played —
and never the cards, which are what retrieved them; a judge reading those would be agreeing with
itself. Reported as precision@5.

| kind | strict list (ask suite) | judged |
|---|---|---|
| theme | 30% | **70%** |
| occasion | 60% | 30% |
| list | 70% | 26% |
| **all three** | | **42%** |

The two measures disagree in both directions and both disagreements are informative. Theme is far
better than the named-song lists can show: "yağmur hakkında şarkılar" and "arkadaşlık üzerine
şarkılar" score five out of five, and "ayrılık şarkıları" three. Occasion and factual lists are
worse than the suite suggested: the suite is satisfied when one expected song appears anywhere in
the queue, and the judge asks about all five. "anma töreni için" and "akşam yemeği davetinde arka
fon" answer nothing at all.

The judge is not an oracle. It marked Billie Jean as not answering "Michael Jackson'ın Thriller
albümü", which is wrong — it is the second track on it — and it is strict about occasions in a way a
listener might not be. It is a second opinion, not a replacement: where the two measures agree, that
is a fact about the system; where they disagree, it is a question about which one is asking the
right thing.

## Where the day ended, 2026-09-10

| kind | at the start of yesterday | now |
|---|---|---|
| sound, mood, era, activity, control, record | 100 / 80 / 50 / 30 / 60 / 75% | **100%** each |
| language | 90% | 90% |
| negative | 30% | 80% |
| occasion | 20% | 70% |
| seed | 50% | 70% |
| list | 20% | 70% |
| memory | 20% | 70% |
| theme | 0% | 50% |
| **all** | **48%** | **84%** |

Above the noise band, which three identical runs put at 80–81%. Six of the thirteen kinds answer
every scenario.

The judge, on the same code: theme 64%, list 34%, occasion 18%, and it disagrees with the strict
suite about occasions in both directions on consecutive runs — 60% then 70% on the lists, 30% then
18% judged. Its own noise has not been measured yet, and until it is, only the strict suite's total
is worth reading as a number.

Factual lists are where the model tier shows. Asked for the Grammy record of the year for 2023 it
names As It Was and Bad Guy — the first is right, the second won three years earlier — and asked for
Oscar-winning songs it names nothing at all, while naming the Bond themes and the Thriller album
correctly. Seeds are resolved to one recording per song now, since the catalog offers Billie Jean
three times and a queue of remixes of one song is not what was asked for.

## What covering the catalog did, 2026-09-10

The batch finished: 231,713 cards for $10.35, so the working set went from 30,658 songs the model
had something to say about to 113,665, and 107,388 songs now have a language recorded rather than
29,982.

The retrieval measurement got worse. Sharply.

| | 30,658 knowledge cards | 113,665 |
|---|---|---|
| recall@5 | 36% | **20%** |
| recall@20 | 44% | 28% |
| recall@50 | 52% | 40% |
| recall@200 | 76% | 52% |

Nothing was lost; the field grew. Four times as many cards can plausibly answer "songs about rain",
so the particular five the suite names sit further down. The earlier numbers were flattered by a
small pool, and "coverage dominates every other variable" — written here twice — was wrong twice:
first when adding cards changed nothing, and now when adding four times as many made the proxy fall.

The product went the other way. The ask suite is unchanged at 83% (84% before, inside the noise
band), and the judge, which reads what actually played, scores occasions 18% → 32% and themes 64% →
70%. The three requests that answered nothing at all now answer well:

| request | what plays |
|---|---|
| anma töreni için sakin ve saygılı | Ave Maria (Pavarotti), Mozart's Requiem, Supermarket Flowers, Peace Be Still |
| akşam yemeği davetinde arka fon | Strangers In The Night, Fascination, Love's Theme |
| gece ve uykusuzluk hakkında | Insomnia, Narcolepsy, Losing Sleep, Jag kan inte sova |

The two measurements came apart because the pipeline never needed the card ranking to be right at
position five: the model reads two hundred candidates and the listener's conditions cut the pool
first. A proxy that falls by half while the thing it stands for improves is a proxy that was being
read too literally — recall@k over a growing corpus measures the corpus as much as the ranking. It
stays in the table as a diagnostic, not as a target.

## Listening to the previews: the first pilot, 2026-09-10

*This line of work stopped on 2026-09-17 for licence reasons, and the app does not use its
measurements ([roadmap](roadmap.md), Phase 3). The notes on it, here and below, are the record of what
was learned.*

Phase 3 exists to answer one question before a day of machine time is spent on it — is what a
thirty-second clip measures better than the nine features the datasets came with? The pipeline is
built (`scripts/extract_audio.py`, table `track_audio`) and the first answer is not encouraging.

**Speed.** With fourteen songs in flight: 4.5 a second, which is 17.7 hours for the working set.
Per song, inside its thread: 386 ms fetching, 257 ms decoding, 342 ms in CLAP, 781 ms in librosa.
`chroma_stft` replaced `chroma_cqt` after both named the same key on the clips tried at a third of
the cost.

**Quality, over the 514 songs measured so far that have a genre family:**

| space | purity@10 | chance |
|---|---|---|
| nine dataset features | **0.805** | 0.499 |
| CLAP audio embedding | 0.779 | 0.499 |

CLAP is not better here. The sample is not representative — chance is 0.499 against 0.193 on the
hot tier, so these 514 songs are crowded into a few families — and the comparison is on the same
songs in both rows, so it is fair as far as it goes. It does not yet justify the full pass.

CLAP itself is working: asked to match four clips against four descriptions it puts a Bach passion
at 0.88 on "a classical orchestral piece" and a rap track at 0.98 on "a hip hop track with rapping".
It is much less sure on anything in between, and the stored vectors are exactly what the model's own
forward pass uses — verified by cosine 1.0 against `audio_embeds`.

**An operational fact that changes the plan.** Deezer's preview URLs expire: every one tried a day
after it was found answers 403, while iTunes' URLs still serve. The roadmap had Deezer as the bulk
resolver because it is not rate-limited, but its links cannot be found now and used later — the
resolve and the download have to be one step. iTunes' links are durable and its lookup allows about
twenty requests a minute, which is 237 hours for the working set. Neither is free; a full pass is a
one-to-two day job whichever way round.

## Listening beats the datasets, 2026-09-10 — and the first two measurements said otherwise

2,475 songs, 150 from each of the twenty genre families, every one of them listened to through its
own thirty-second clip. Chance is 0.200, which is what a spread looks like:

| space | songs | purity@10 | chance |
|---|---|---|---|
| nine dataset features | 2,475 | 0.354 | 0.200 |
| **CLAP audio embedding** | 2,475 | **0.480** | 0.200 |

It wins in all twenty families, by +0.02 at worst and +0.24 at best:

| family | nine | CLAP | | family | nine | CLAP |
|---|---|---|---|---|---|---|
| blues | 0.38 | **0.61** | | rock | 0.49 | 0.61 |
| country | 0.25 | **0.49** | | latin | 0.43 | 0.57 |
| jazz | 0.35 | **0.55** | | indie / alternative | 0.46 | 0.57 |
| r&b / soul | 0.25 | **0.44** | | pop | 0.44 | 0.51 |
| metal | 0.56 | **0.71** | | electronic | 0.41 | 0.43 |

And the neighbourhoods read correctly for the first time. Selena Gomez's "Baila Conmigo" sits next to
Bomba Estéreo and Morat; John Williams' "If I Were A Rich Man" next to Louis Armstrong and Beny Moré;
Joe Hisaishi's "The World of the Dead" next to the Terminator main title and Alan Menken. Nothing in
those three is a genre label — the audio put them there.

**Both earlier readings of this question were wrong, and for the same reason.** The first said CLAP
lost (0.779 against 0.805) on 514 songs whose chance level was 0.499; the second said it won on 72
songs whose chance level was 0.872. Neither sample was a sample — the priority order had filled them
with whatever had been recommended lately, which was a handful of families, and inside one family
every space looks good. A measurement whose chance level is 0.87 is not measuring the thing it is
named after. The balanced sample was drawn before anything was listened to, 150 per family, and it
is the only one of the three worth quoting.

Cost of the full pass at the measured 2.5 songs a second: **31.8 hours** for the working set, with
the lookups serial and the listening eight at a time.

## What an independent audit found, 2026-09-10

Ten commits and two thousand lines had been written overnight by one author with no review, so six
reviewers went over them independently — the request path, the offline scripts, the measurements,
data handling, resources, and the design rules in this document. Every finding then went to three
refuters, each told to default to "refuted", one reading the code, one arguing the behaviour was
intended, one trying to reproduce the failure. Sixteen of sixty-one survived two of three.

The one that mattered most: **a genre named in Turkish was being demoted to a preference.** The test
for "did the listener name this genre?" reads an English-and-loanword alias table, so "klasik müzik
aç" and "biraz caz dinleyelim" looked like genres the model had invented. Demoted, they lose to the
listener's own taste — a hip-hop listener asking for classical got eight hip-hop tracks, labelled
with a description rather than "classical", with nothing in the answer saying the genre had stopped
being a condition. The app's first audience is Turkish. Fixed by widening the one table both the
rule parser and the soft/hard test already read; verified after: eight of eight classical, and
"biraz caz" returns jazz-rap.

The rest, in the order they would bite:

| what | where it went wrong |
|---|---|
| An exclusion over a feature the catalog has no column for emptied the catalog | `_sanitise` checked `filters` and never `exclude`, and negating a rule that matched everything leaves nothing. The reply then blamed the request: "nothing in the catalog matches all of that", for a catalog full of rock |
| The reranker's "best two hundred" were two hundred arbitrary cards | `np.argpartition` promises membership, not order, and nothing sorted afterwards. Simulated at scale, 67 of the true top 200 were in the 200 handed over — the reranker was reading a random sample of ranks 1–1000, and its own calibration was measured on a shortlist it never received |
| A malformed year crashed the request | `describe_filters` trusted the value; a one-ended `between` or a year written as words raised out of the endpoint |
| A cache hit dropped "I have no way to filter by X" | the field is excluded from the model-facing serialisation, so it was never stored — every later listener asking the same thing got silence instead of the admission, for ninety days |
| `reset` left the reranker's picks steering the queue | five fields steer a queue and the reset cleared four; the picks carry the largest single term in the score, so "back to your own taste" returned the request just dismissed. The clear button cleared two of the five |
| Excluding an artist switched off one-track-per-artist | "rock ama Nirvana olmasın" came back as four songs by Queen |
| A `language` filter was a 0.9 s Python loop over 2.19M rows | measured at 913 ms against 0.6 ms for a genre; now a mask built once at load, 0.7 ms |

Two more were real and deliberately left: the reranker has no implementation on the Anthropic
provider (unreachable in this configuration, now guarded so it fails loudly rather than quietly),
and a YouTube key could reach a log line in a file this work never touched.

Forty-five of the sixty-one findings did not survive, and the refutations were as useful as the
findings: one reviewer's "the parser is not deterministic" was already fixed, another's alarm about
GIL stalls turned out to measure a spin loop rather than a stall, and a third's claim about provider
selection rested on a config that does not exist here.

## Putting the clip space in the recommender, 2026-09-10

Winning at nearest neighbours is not the same as making the queue better, so the term went in and
was measured through the whole scorer. `scripts/eval_taste.py` invents a listener who liked five
songs from one genre family and asks the scorer for ten out of a pool holding fifteen more from that
family and a hundred and fifty from other families. The genre term is switched off for the
measurement — it already knows the answer — and everything else runs as it does in production. Only
songs that have been listened to take part on either side, so the number is about the space and not
about how much of the catalog it covers yet (15,819 songs at the time of measuring).

| taste built from | precision@10 |
|---|---|
| the datasets' nine features | 0.177 |
| the clips alone | 0.192 |
| both | **0.219** |

Chance is 0.091 and there were 1,200 listeners across twenty families.

**How much the term is worth had to be measured too, and the first answer was wrong.** One standard
deviation in the clip space is 0.15 of a point against 0.36 for the nine-feature cosine, so the
weight of 1.0 it was written with made it a third of the strength it was supposed to have — and the
clips-alone column read 0.128, below the nine features, which would have been the wrong conclusion
entirely. At parity (2.4) the mix reads 0.209, at 3.0 it reads 0.219, and the curve is flat above
that: 8.0 buys 0.218 and 20.0 buys 0.225, both by drowning out popularity, region and artist
fatigue. It is set to **3.0** — just above parity, which the purity result earns, and where nearly
all of the measured gain already is.

Eighteen of the twenty families improve, several of them a lot: metal 0.34 to 0.52, country 0.14 to
0.30, reggae 0.25 to 0.38, rock 0.17 to 0.26, Turkish 0.10 to 0.12. Two get worse, and consistently:
**chill / lo-fi 0.45 to 0.35 and classical 0.18 to 0.12.** Those are the two families whose songs
sound most like songs outside them — a quiet acoustic folk track sounds like lo-fi, a film cue
sounds like classical — so the space pulls in neighbours the genre column calls wrong. Whether a
listener would call them wrong is a different question, and one this label cannot answer.

A song nobody has listened to scores exactly zero from this term, which is the average, so coverage
changes how many songs the term can move and never who wins by default. That is what makes it safe
to ship at four per cent coverage while the pass keeps running.

The ask suite was re-run against the same backend with the term live: **84% (107 of 128)**, the same
as its best reading before, with theme at 40% — inside the ±2 per kind the noise floor allows.
Changing how songs are ranked did not cost anything in understanding what was asked.

## Four changes to how a request finds songs, 2026-09-10

Seventy agents went over the twenty-one failing ask-suite scenarios, each diagnosis put to two
adversarial refuters. Two facts reorganised the rest. `intent.description` is used three times — as
the card-search query, as the request the reranker judges against, and as the queue label — so one
bad sentence poisons retrieval and reranking at once. And the card index holds 113,665 cards inside
a cosine band 0.042 wide, so ties are the normal case and a tie broken at random fills the shortlist
with songs nobody has heard of whose title happens to carry the word.

**Card search now breaks ties on how well known a song is** (`cards.py`, weight 0.05). Measured over
the suite's twenty-five named-song scenarios: recall@200 goes from 13 to 19 and recall@1000 from 20
to 23, and no scenario that had its song loses it. The band is 0.042 wide, so a weight of 0.05 could
in principle order the field by popularity alone — it does not: the mean cosine of the top fifty
falls only from 0.8118 to 0.8086, and pooling the candidates by cosine first changes nothing, so
every song it promotes was already a good match.

**Shipped alone it made the suite worse**: 80% with theme at 0 of 10, because a different shortlist
means different reranker picks, and `W_PICK` is the largest single term in the score. The retrieval
gain is real and the end-to-end loss was real too. The three changes below are what it is for.

**The reranker is told which answer to lead with.** It was told a song that is "merely popular" is
not an answer, and it read that as a reason to prefer obscurity: handed Dear Mama at line 3 it
returned "Dear Mom — Kolton Moore". It is now told that among the songs that do answer the request,
an obscure song whose title contains the word is not a better answer than the standard everybody
knows.

**The planner writes the subject and nothing else.** Its examples taught it to glue mood adjectives
onto an occasion — "happy, celebratory songs that fit a wedding" — while the same mood had already
left as a `soft` filter, so the card search ran against adjectives. Worse, a literal translation
dropped the subject: "yılbaşı gecesi" became "New Year's Eve songs, celebratory, upbeat", in which
the word *Christmas* never appears, and all four songs that scenario wants are Christmas songs. The
examples now name the subject only, and the rule says to write a culture-specific occasion in the
words the songs themselves use.

**A better writer answered the songs the small one did not know.** `gpt-5.4-nano` returns "low" for
168,577 of 282,964 hot-tier cards. On the ten thousand best-known of those, `gpt-5.4-mini` came back
with knowledge for exactly half — 1,112 high and 4,222 medium — for $3.82, or 36 cents per thousand
songs. The searchable index went from 113,665 cards to 119,086. `build_cards.py` now takes the most
confident card per song and, at equal confidence, the larger writer, instead of whichever row the
query happened to return last.

| what was measured | all | occasion | theme | seed | list |
|---|---|---|---|---|---|
| before | 107 / 128 | 6 | 4 | 7 | 7 |
| tie-break alone | 102 / 128 | 5 | 0 | 7 | 7 |
| + reranker | 108 / 128 | 6 | 5 | 7 | 8 |
| + planner | 108 / 128 | 8 | 4 | 6 | 8 |
| + the new cards | **109 / 128** | **9** | 4 | 5 | 8 |

Occasion, the second-weakest kind, went from 6 to 9 and that is where the planner fix was aimed.
The overall move from 107 to 109 is inside the ±1 noise floor and nothing is claimed from it. **Seed
went from 7 to 5 and that is outside its band**: "songs like Şımarık" is exactly the request a
popularity tie-break should be expected to hurt, and it is the next thing to look at.

## A named song now sets the kind and the language, 2026-09-11

Seed was the one kind that left its band in the section above, 7 → 5. On the merged branch it
measured 6 and 6 with the same four scenarios failing both times, so it was not a shuffle. Replaying
those asks and splitting each queue's score into its terms found the cause, and it was not the card
search's popularity tie-break: the named song was found every time and led its queue, and the other
seven slots were the listener's own taste. Three terms did that.

- **The seed's own region was pushed back.** The suite's listener is onboarded on pop and rock with no
  Turkish region, so every Turkish song carried −0.6, the push-back meant for regional music the
  listener never showed interest in. The best card match for "songs in the style of Sagopa Kajmer"
  is worth 0.8.
- **The family lift went to the listener, not to the request.** Toto and Dua Lipa got +0.5 as pop and
  rock; Sagopa Kajmer's rap got nothing.
- **Sounding like the seed does not know genre.** As neighbours of Şımarık the nine-feature term
  scored Levitating 0.81 and Tarkan's own İnci Tanem −0.06.

`lean_on_seeds` (`recommender.py`) now scores a request that named songs with the seeds' regions
counted as the listener's own and the seeds' families leading; the listener's families stay at 0.3
of their weight, to break ties. A region the request named is not rationed by the region quota, the
discovery slot is skipped as it already is for filtered requests, and a song lifted this way says
which named song it was picked to go with instead of "from your pop picks".

| what was measured | all | seed | occasion |
|---|---|---|---|
| before, seed kind alone, twice | — | 6, 6 | — |
| after, seed kind alone, twice | — | 8, 9 | — |
| after, full suite | **111 / 128** | 8 | 8 |
| after, occasion kind alone, twice | — | — | 7, 9 |

The total is two over the previous best, 109, which is exactly the line this log draws for a change,
so the claim rests on seed: three scenarios recovered, twice, out of the same four failures. Occasion
went 9 → 8 in the full run and reads 8, 7, 9 over three; no occasion ask in the suite carries a seed,
so this change cannot reach it, and the spread is the reranker's.

What is left in seed is not scoring. seed-04's outlier, Buray's "Senin Yüzünden" (2020, popularity
71), has neither a genre nor a region in the datasets, so no family check can pass it — and 54,494 of
the 157,657 songs with popularity ≥ 40, 34.6%, have no genre at all. seed-08 fails now and then for a
conversational reason: after "Tarkan Şımarık çal", a `play` command leaves nothing in the
conversation until the player reports the play, so "buna benzer şeyler çal" has nothing to point at.

## The song just asked for is part of the conversation, 2026-09-11

seed-08 is "Tarkan Şımarık çal" followed by "buna benzer şeyler çal", and it had failed in two of the
three runs since the change above. A `play` command stored nothing a later message could point at:
the conversation lists the request steering the queue and the songs the player has reported, and the
player reports a play only once the sound starts. The suite never plays anything, and a listener can
type faster than a preview loads, so "buna" had nothing to mean and the answer was the listener's
usual taste. `conversation_context` now adds "Asked to play just now: Şımarık by Tarkan" for as long
as that play queue is the latest one the listener got; a new request or a refill replaces it. The
line is part of the intent cache key, so each song gets its own cached answer.

| what was measured | seed | memory |
|---|---|---|
| before, full suite | 8 | 7 |
| after, seed and memory together, twice | 9, 9 | 8, 8 |

seed-08 passed both times. The one seed failure left is seed-04, the missing genre described above;
memory's two failures, memory-02 and memory-08, are scenarios that were failing before.

## Where the missing genres should come from, 2026-09-11

54,494 of the 157,657 songs at popularity ≥ 40 have no genre, so no genre filter and no family lean
can reach them; the seed suite's last failure is one of them. Five sources were measured on one
shared sample — 2,000 songs that have genres, stratified by region and popularity band, and 600 that
do not — with the iTunes store label as the only yardstick not derived from the catalog's own genres.

| source | share of the gap it can label | on gap songs, against the store label | per 1,000 songs |
|---|---|---|---|
| artist inheritance | 36% | hit 0.37–0.45; always "pop" scores 0.35 | $0 |
| iTunes store label | 1.1% stored today | the yardstick itself (0.665 against catalog genres) | $0, about 68 min of iTunes time |
| CLAP zero-shot family prompts | 77% have an embedding | 0.19; always "pop" 0.38 | $0 |
| CLAP neighbour vote ≥ 0.80, style families | 5.6% | 0.82 | $0 |
| gpt-5.4-mini, genre prompt v2 | 97 of 100 asked | the gate check below | $0.093 at batch price |

**The free sources do not carry genres for these songs.** Inheritance looks perfect on songs that
already have genres, but that truth is the same artist-level list it copies; on real gap songs it is
no better than guessing "pop", and build_catalog's name copies contaminate it (Tracy Chapman rows
labelled opera). CLAP's text tower carries no genre signal at all: it tags a fifth of non-Turkish
songs "turkish" and never says "latin". Together the free sources label 41.5% of the gap, and only
6.7% at a quality a filter that is never relaxed can trust.

**A gate check on the songs it would apply to.** Both models were asked about the 608 gap songs that
have a store label (G1), and about 100 held-out Turkish songs against 112 hard negatives (G2), for
$0.198; an independent verifier recomputed every number from the raw files.

| | mini, high | mini, high + medium | nano, high + medium |
|---|---|---|---|
| G1 style families: hit / precision | 0.784 / 0.667 | 0.744 / 0.633 | 0.632 / 0.519 |
| G1 all families: hit / precision | 0.799 / 0.546 | 0.743 / 0.507 | 0.671 / 0.401 |
| G2 "turkish": recall / false positives | 0.52 / 9.8% | 0.86 / 17.9% | 0.70 / 20.5% |

Family by family, mini's high labels are right for pop (0.79), hip hop (0.82) and electronic (0.87),
and wrong more often than right for rock (0.35), folk / acoustic (0.27) and indie / alternative
(0.22). Its "turkish" mistakes are all of one kind — German-language rap by Turkish-German artists
(8 of 12) and Kurdish-language songs (9 of 19) — while Greek, Arabic, Egyptian, Khaleeji and
Azerbaijani songs drew none in 69: it reads the artist's heritage, not the song. On the 608 real gap
songs its 38 "turkish" labels look right. Nano fails both gates.

**What follows.** Genres go in tiers. Sourced: the dataset genres and the store label. Strong guess:
only what passed on gap songs — mini's high pop, hip hop and electronic, and the neighbour vote at
0.80 on style families. Weak guess: the rest that is kept. Filters take sourced and strong, leans take
all three, and nothing guessed is ever displayed as a genre. The model's scene labels needed one more step first, below. For new releases a language model is no answer either way — mini claims to
know 6 or 7 of 50 songs from 2025 on — and the store label that comes with the chart lookup is the
source. The theme and occasion re-card waits: the last one moved the suite by a single occasion
scenario, inside noise.

**The scene prompt, revised.** Prompt v3 tells the model to decide "turkish" and "latin" by the
language a song is sung in, never by the artist's heritage, home country or name. It was tuned on a
separate 124-song set that shares no song and no credited artist with any test set, then tested on
fresh songs, and every number was recomputed by a second reader.

| | prompt v2 | prompt v3 |
|---|---|---|
| scene test, high + medium: "turkish" recall / false positives | 0.86 / 17.9% of 112 | 0.88 / 0 of 103 (fresh set) |
| G1, high, style families: hit / precision | 0.784 / 0.667 | 0.753 / 0.669 |
| G1, high + medium: labels per answer | 1.66 | 1.47 |

Precision did not move; v3 simply attaches fewer families, which shortens a queue rather than putting
a wrong song in it. Two limits are worth writing down. The fresh set has few songs of the kinds v2 got
wrong (Turkish-German rap 0 of 3, Kurdish 0 of 16), so the 43 songs v2 got wrong in the first scene test
were asked again with v3 ($0.004). That settles the German case and not the Kurdish one: "turkish" on
German-language rap went from 14 songs to none, 8 of them by Turkish-German artists, but four
Kurdish-language songs — three by artists based in Turkey — are still "turkish" at high confidence
(v2 had six). And "latin" is still wrong for 7.8% of
non-Latin songs in a batch that looks like the real gap. So filters admit gpt-5.4-mini v3's high answers
for pop, hip hop and electronic, and its "turkish" — high or medium — only when the song's region tag
agrees; rock, folk, indie, latin, world and every other medium answer only lean the queue. Confidence
tiers move between runs — on G1, 92 songs went from medium to high and 79 the other way — so these
admissions are re-derived from the full run's own answers on the 608 store-labelled songs. The whole
gap is about $5.24 at batch price; tuning and testing v3 cost $0.16.

## Recommendation outcomes

`uv run --directory backend python scripts/metrics.py --days 14`: impressions from the
`recommendations` table joined to feedback and plays. No baseline yet: the impression log started on
2026-09-09 and there are no listeners; the first numbers arrive with the first real sessions.

## Predicting the next song, baseline 2026-09-12

Nothing in the suite measured the sentence this product is sold on — that the DJ comes to know a
listener and keeps being right. The ask suite measures whether a request is understood, eval_judge
whether the first five songs suit, eval_spaces whether a space groups genres. None of them asks what
the listener did next.

`uv run --directory backend python scripts/eval_next_item.py` replays the log. For every play, the
listener is rebuilt from *only* the events stamped before that moment — a scratch in-memory database
holding that prefix, then the real `build_profile` and the real `score_all`, with the clip space
loaded so W_HEARD is alive exactly as in production. The song they actually started next is the
answer sheet. Three columns: chance, global popularity, and today's scorer.

1,392 predictions from 34 listeners (warmup 3 plays, at most 120 per listener spread evenly over
their history, which pulls the biggest listener down from 75.7 % of the plays to 8.6 % of the
predictions). recall@10 is taken in a pool of 1,000 songs drawn from the 282,864 rows with a
measured popularity, because that is where recommendations come from; recall@100 and MRR are over all
2,192,339 rows.

| first-time songs (n=1,215, 34 listeners) | recall@10 in pool | 95% CI | recall@100 | MRR | median rank |
|---|---|---|---|---|---|
| chance | 0.007 | 0.002–0.012 | 0.0000 | 0.00001 | 1,062,948 |
| global popularity | 0.093 | 0.057–0.131 | 0.0263 | 0.00391 | 34,340 |
| **score_all** | **0.742** | 0.640–0.829 | 0.3193 | 0.03442 | 345 |

Paired on the same predictions, score_all beats popularity by +0.649 recall@10 (95 % CI
+0.557…+0.719). The interval resamples whole listeners, never single predictions, because a
listener's steps are nothing like independent of one another.

**The pool decides the number, so it is stated with it.** Drawn uniformly from all 2,192,339 rows
the same run reads 0.365 for popularity and 0.877 for score_all: 87.3 % of the catalog sits at
popularity 0 and could never have been queued, so an easy field flatters anything that knows
anything. `--pool-from catalog` reproduces the easy version.

**And the loop is closed, which is the real limit here.** 6,257 of the 6,275 plays logged since the
impression log opened (99.7 %) were of a song this same recommender had already put in front of that
listener; for first-ever plays it is 2,129 of 2,147 (99.2 %). A listener can only play what was
queued, and what was queued is what score_all ranked highest, so 0.742 is mostly the scorer agreeing
with itself. Inside the replay, 963 of the 1,215 first-time predictions (79.3 %) were already shown;
a further 241 happened before the impression log opened on 2026-09-09 14:31, where being shown is
unknowable and is not counted either way.

| the only open question in this log (n=11, 2 listeners) | recall@10 in pool |
|---|---|
| chance | 0.000 |
| global popularity | 0.091 |
| score_all | 0.091 |

Eleven predictions from two listeners is nothing. **Until a slot shows something the scorer did not choose, this eval is a regression guard, not
evidence that the DJ has learned anybody.** That is the cheapest next step: a held-out or random
exposure slot, logged as such, would turn these eleven rows into a real measurement.

Two more splits, both from the same run. Repeats are reported apart because 177 of the 1,392
predictions (12.7 %) are a song that listener had already played, and a taste vector ranks those
highly for reasons that are not discovery: score_all reads 0.486 there against popularity's 0.124.

| first-time songs by region | n | listeners | chance | popularity | score_all |
|---|---|---|---|---|---|
| no region tag | 818 | 31 | 0.005 | 0.119 | 0.731 |
| turkish | 336 | 27 | 0.009 | 0.042 | 0.753 |
| latin | 35 | 3 | 0.029 | 0.000 | 0.971 |

| first-time songs by decade | n | listeners | chance | popularity | score_all |
|---|---|---|---|---|---|
| 2010s | 298 | 26 | 0.003 | 0.094 | 0.862 |
| 2020s | 256 | 22 | 0.008 | 0.293 | 0.734 |
| 2000s | 187 | 22 | 0.011 | 0.016 | 0.791 |
| 1980s | 171 | 11 | 0.006 | 0.018 | 0.567 |
| 1990s | 161 | 18 | 0.006 | 0.019 | 0.776 |
| 1970s | 84 | 11 | 0.012 | 0.000 | 0.738 |
| 1960s | 29 | 5 | 0.000 | 0.000 | 0.655 |
| year unknown | 23 | 6 | 0.000 | 0.043 | 0.261 |

Turkish answers are not the weak spot — 0.753 against 0.731 for untagged songs, on 336 predictions
from 27 of the 34 listeners. The two soft spots are the 1980s (0.567) and songs the catalog has no
year for (0.261 on 23 predictions), where popularity is near useless too.

## Does a sitting get better as it goes? 2026-09-12

The cheapest honest test of "it learns you" that today's log can run: within one sitting, is the
second half skipped less than the first? `uv run --directory backend python
scripts/eval_session_half.py`. A sitting is what the app already calls a visit — consecutive plays
less than VISIT_GAP (45 minutes) apart, the constant imported from `routers/profiles.py` rather than
copied. Skips live in `feedback` and the shipped `plays` table carries no outcome, so each play takes
the verdict on that same song within 20 minutes of its start: 6,268 of the 6,800 plays (92.2 %).

38 sittings reach 6 judged plays, from 28 listeners.

| how the halves are counted | first half | second half | change |
|---|---|---|---|
| pooled over every judged play (3,105 / 3,126) | 0.049 | 0.109 | +0.060 |
| pooled without the largest sitting (649 / 670) | 0.173 | 0.204 | +0.032 |
| every sitting counted once (n=38) | 0.341 | 0.339 | **−0.002** |

**No effect.** 11 sittings were skipped less in their second half, 11 more, 16 not at all; the sign
test over the 22 that moved gives p = 1.000, and the mean delta is −0.0016 (median 0.000, 95 % CI
over listeners −0.109…+0.098). The claim is unsupported in either direction.

The two pooled rows are there to be distrusted, not quoted: one sitting holds 4,912 of the 6,231
judged plays, 78.8 % of them, so the pooled +0.060 is a single listener's evening wearing everyone
else's name — that sitting alone went 0.016 → 0.083. This is also why both scripts resample whole
listeners for every interval they print. The whole test rests on 510 skips against 5,637
completions, 79 likes and 42 dislikes.

## A slot the scorer did not choose, 2026-09-18

The two tables above end in the same place: the log cannot say whether the DJ has learned anybody,
because nearly everything a listener heard was the scorer's own pick. 79.6 % of the first-time plays
were songs it had already queued, and the plays it had never offered numbered eleven.

So a queue that follows a known listener (five signals or more, no request, no named songs) now
carries, half the time (`WILDCARD_RATE`, default 0.5), one wildcard: a song drawn uniformly from the
scorer's 300 best that it did not pick, in the slot its weakest pick would have taken. The row logs
`explore_kind = "wildcard"`, the rank the scorer gave the song and the chance it had of being the one
drawn; every other slot now logs its rank too. A queue takes one detour at most, so when the wildcard
fires the scorer's own detour (`discovery`) does not. A set put aside never carries one: nobody sees
it until it is played, and a draw nobody saw measures nothing. The listener sees a "Wildcard" badge
and is told why the song is there.

`scripts/eval_wildcard.py` reads the verdicts that land on those slots through `recommendation_id`
and reports one number: the chance that a kept wildcard sat higher in the scorer's ranking than a
skipped one. 0.5 is a scorer that knows nothing about this listener beyond what put a song in its top
300; popularity, scored the same way on the same songs, is the bar to clear. Below 30 verdicts, or
five of either kind, it reports counts and no rate.

The cost is one slot in eight on half the queues, for listeners who already have a history. On
2026-09-18 there were no wildcards yet: the database had not been migrated, and the one listener who
uses the app daily reads out the rate at which evidence arrives. Expect weeks, not days, before the
first readable number.

## What the open sources know about our songs, 2026-09-18

The catalog is to be rebuilt from MusicBrainz, Discogs, Wikidata and ListenBrainz because what it
carries now is Spotify-derived. Before building on them, `scripts/probe_open_sources.py` asked each
what it knows about the songs we have: the same stratified sample as the ListenBrainz probe (2,165
songs, seed 7), matched through the MusicBrainz canonical dump of 2026-09-17 (combined_lookup:
unidecode of artist and title, with release suffixes such as "- 2009 Remastered Version" cleaned off
first, which lifts the match from 59.6 % to 62.3 %). Coverage columns are shares of the matched songs.

| stratum | n | matched | date | tracklist language | work language | Discogs genre | Wikidata genre | any genre | country | Discogs agrees | year agrees |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ALL (stratified, not catalog-weighted) | 2165 | 62% | 98% | 95% | 39% | 41% | 79% | 81% | 87% | 92% | 79% |
| era:1990-2010 | 149 | 72% | 96% | 89% | 37% | 37% | 85% | 86% | 92% | 90% | 76% |
| era:2022+ | 150 | 59% | 100% | 88% | 30% | 17% | 70% | 70% | 83% | 100% | 100% |
| family:blues | 60 | 85% | 96% | 98% | 75% | 61% | 94% | 94% | 98% | 100% | 61% |
| family:chill / lo-fi | 60 | 40% | 100% | 96% | 17% | 38% | 54% | 54% | 54% | 67% | 62% |
| family:classical | 60 | 40% | 100% | 100% | 50% | 67% | 100% | 100% | 100% | 75% | 63% |
| family:country | 60 | 82% | 100% | 96% | 63% | 47% | 92% | 92% | 98% | 96% | 78% |
| family:electronic | 60 | 58% | 100% | 97% | 37% | 43% | 74% | 74% | 80% | 87% | 94% |
| family:folk / acoustic | 59 | 73% | 98% | 95% | 53% | 51% | 91% | 91% | 93% | 73% | 79% |
| family:funk / disco | 60 | 72% | 100% | 88% | 53% | 60% | 86% | 88% | 91% | 100% | 86% |
| family:hip hop | 60 | 60% | 97% | 97% | 33% | 47% | 83% | 83% | 94% | 100% | 94% |
| family:indie / alternative | 60 | 82% | 100% | 98% | 63% | 57% | 84% | 88% | 92% | 100% | 83% |
| family:jazz | 60 | 85% | 100% | 98% | 61% | 63% | 98% | 98% | 98% | 94% | 62% |
| family:latin | 60 | 65% | 95% | 97% | 26% | 21% | 67% | 67% | 85% | 75% | 76% |
| family:metal | 60 | 95% | 100% | 100% | 61% | 63% | 93% | 93% | 93% | 100% | 97% |
| family:pop | 60 | 58% | 100% | 94% | 46% | 29% | 89% | 89% | 100% | 60% | 74% |
| family:punk | 59 | 80% | 98% | 96% | 64% | 70% | 96% | 96% | 98% | 100% | 76% |
| family:r&b / soul | 60 | 75% | 100% | 98% | 64% | 51% | 100% | 100% | 98% | 91% | 64% |
| family:reggae | 60 | 55% | 97% | 97% | 18% | 55% | 85% | 88% | 94% | 100% | 77% |
| family:rock | 60 | 88% | 100% | 96% | 68% | 68% | 98% | 98% | 98% | 97% | 83% |
| family:soundtrack | 60 | 35% | 95% | 90% | 52% | 24% | 76% | 86% | 95% | 100% | 64% |
| family:turkish | 60 | 78% | 98% | 89% | 6% | 17% | 87% | 89% | 98% | 100% | 86% |
| family:world | 60 | 45% | 96% | 96% | 37% | 44% | 78% | 85% | 93% | 67% | 82% |
| features | 199 | 57% | 99% | 96% | 20% | 33% | 57% | 61% | 63% | 73% | 50% |
| longtail | 150 | 52% | 96% | 95% | 12% | 17% | 36% | 38% | 53% | — | — |
| region:german | 80 | 49% | 100% | 95% | 28% | 49% | 77% | 85% | 82% | 91% | 42% |
| region:japanese | 80 | 19% | 100% | 100% | 27% | 20% | 73% | 80% | 87% | 100% | 50% |
| region:latin | 79 | 57% | 96% | 96% | 22% | 13% | 69% | 71% | 91% | 80% | 67% |
| region:turkish | 80 | 65% | 100% | 92% | 4% | 13% | 79% | 79% | 98% | 100% | 95% |

End to end, of the whole sample: a date 61 %, a tracklist language 59 %, a genre 50 %.

**Dates are there; versions are the problem.** 98 % of matched songs have a first-release date, and
79 % agree with the catalog within a year. The disagreements (193) split two ways, and the examples
say which is which. Where MusicBrainz is earlier (39 %), the catalog carried a reissue date and
MusicBrainz knows the original: Johnny Cash 2002 against 1967, Ajda Pekkan 2014 against 1977. Where it
is later (61 %, median gap 14 years), the match landed on a later recording of the same title:
Billie Holiday 1956 against 2004, "Whipping Post" 1969 against 2021. The rebuild has to collapse
versions before it takes a year; the same dump ships `canonical_recording_redirect` for that.

**Language comes from the release, not the work.** A work's language is on 39 % of matched songs and
on 2 of 52 Turkish ones. The release's own language field is on 95 %: in the Turkish region 90 % of
those say Turkish (and two Azerbaijani), Latin 84 % Spanish or Portuguese, German 70 % German with
most of the rest English-singing German acts. Japanese reads 27 % Japanese on 15 songs, where the
catalog's own region tag, taken from Spotify genre text, is itself doubtful. It is the language the
titles are written in, not what is sung: near, not the same, and it should be stored as what it is.

**Genre comes from Wikidata, with Discogs beside it.** Wikidata's artist genres cover 79 % of matched
songs, Discogs' master genres 41 % — and only 13-21 % of Turkish and Latin songs and 17 % of 2022 and
later, because the master link is where Discogs is reached from. Together, 81 %. Where both Discogs
and the catalog have a genre they agree 92 % of the time (a deliberately wide mapping of Discogs'
fifteen genres onto our twenty families). Wikidata's labels are free text ("heavy metal music") and
need their own mapping onto the families; artist-level genres are also coarser than the song.

**Matching is the first loss.** 62 % of the sample has a MusicBrainz counterpart: Japanese 19 %,
soundtrack 35 %, classical and lo-fi 40 %, world 45 %, German 49 %, the long tail 52 %. For the
rebuild this changes the question rather than answering it: a catalog built *from* MusicBrainz gives
every song an MBID by construction, so the 62 % is the share of today's catalog that has a
counterpart there — what a listener's history can be carried over to, and which songs today's catalog
would lose unless the matcher learns artist credits, "feat." and fuzzy titles.

A licence note for that matcher: unidecode reproduces MusicBrainz's lookup exactly and is GPL-2.0 or
later. The probe only borrows it (`uv run --with Unidecode`); running it inside a hosted service is
not distribution, but it has to be a decision, and the report already says the image is never to be
published.


## Matching our songs to MusicBrainz recordings, 2026-10-14

A listener's plays, likes and skips are keyed by today's track ids, and they move to the rebuilt
catalog only for the songs that find their MusicBrainz recording. `caracal/matching.py` matches in
one pass over the canonical dump (32.1 M rows, under four minutes for 10,741 songs), in four stages
of falling certainty: **exact** (artist and title fold to the same keys), **credit** (same title, and
the credit leads with our first artist: Queen finds "Queen & David Bowie"), **guest** (same title,
our artist credited further in) and **fuzzy** (rapidfuzz ratio ≥ 92 on the artist or ≥ 90 on the
title). Only exact and credit are carried over without a person looking, and not when our title
named a take the dump cannot check: "live", "demo", "re-recorded" and "edit" are dropped from our
titles like "- 2011 Remaster" is, but they name another recording, and the dump's recording titles
rarely say which. Folding is our own rather than unidecode (GPL-2.0, and it reads kanji as
Chinese): accents dropped, Turkish ı and a few other letters mapped by hand, Cyrillic spelt in Latin
letters, "&" and "and" dropped from names. `scripts/match_catalog.py` runs and measures it; its
output, old id to recording, stays under data/ and is deleted once the migration is verified (launch
review, B-12).

Same stratified sample as the open-sources probe, against its exact key:

| stratum | n | exact key | certain | any stage |
|---|---:|---:|---:|---:|
| ALL (stratified, not catalog-weighted) | 2165 | 62.3% | 70.2% | 73.6% |
| era:1990-2010 | 149 | 71.8% | 75.2% | 78.5% |
| era:2022+ | 150 | 59.3% | 68.0% | 68.0% |
| family:blues | 60 | 85.0% | 86.7% | 91.7% |
| family:chill / lo-fi | 60 | 40.0% | 45.0% | 48.3% |
| family:classical | 60 | 40.0% | 48.3% | 56.7% |
| family:country | 60 | 81.7% | 83.3% | 90.0% |
| family:electronic | 60 | 58.3% | 75.0% | 76.7% |
| family:folk / acoustic | 59 | 72.9% | 79.7% | 83.1% |
| family:funk / disco | 60 | 71.7% | 75.0% | 75.0% |
| family:hip hop | 60 | 60.0% | 81.7% | 85.0% |
| family:indie / alternative | 60 | 81.7% | 83.3% | 85.0% |
| family:jazz | 60 | 85.0% | 86.7% | 90.0% |
| family:latin | 60 | 65.0% | 73.3% | 76.7% |
| family:metal | 60 | 95.0% | 96.7% | 98.3% |
| family:pop | 60 | 58.3% | 73.3% | 76.7% |
| family:punk | 59 | 79.7% | 88.1% | 89.8% |
| family:r&b / soul | 60 | 75.0% | 83.3% | 86.7% |
| family:reggae | 60 | 55.0% | 80.0% | 83.3% |
| family:rock | 60 | 88.3% | 86.7% | 91.7% |
| family:soundtrack | 60 | 35.0% | 53.3% | 53.3% |
| family:turkish | 60 | 78.3% | 81.7% | 81.7% |
| family:world | 60 | 45.0% | 61.7% | 66.7% |
| features | 199 | 57.3% | 61.8% | 65.3% |
| longtail | 150 | 52.0% | 60.7% | 68.7% |
| region:german | 80 | 48.8% | 52.5% | 60.0% |
| region:japanese | 80 | 18.8% | 35.0% | 37.5% |
| region:latin | 79 | 57.0% | 68.4% | 69.6% |
| region:turkish | 80 | 65.0% | 70.0% | 73.8% |

What a listener's history would carry over:

| songs | n | certain | another take | guest | fuzzy | none |
|---|---:|---:|---:|---:|---:|---:|
| shown, played or judged | 8,691 | 89.4% | 0.8% | 0.3% | 0.9% | 8.7% |
| played or judged | 3,228 | 91.4% | 0.4% | 0.2% | 0.8% | 7.2% |

How often the recording's length in MusicBrainz agrees with ours within 7 s, beside how often it
agrees between one match's song and another match's recording (chance). Lanes under 150 matches
were checked in full.

| lane | checked | with a length | agrees | by chance |
|---|---:|---:|---:|---:|
| exact | 150 | 148 | 93.9% | 6.9% |
| credit | 104 | 102 | 96.1% | 7.1% |
| another take | 87 | 87 | 54.0% | 5.0% |
| guest | 36 | 34 | 76.5% | 6.5% |
| fuzzy | 118 | 110 | 69.1% | 3.9% |

**Credits are most of the gain.** 246 songs found over the exact key and none lost. "(feat. X)"
sits in our titles and in MusicBrainz's credits (hip hop 60 → 82 % certain, reggae 55 → 80 %), and
several artists credited together, "&" against "and", fold to one name. Spelling Cyrillic in Latin
letters brought back the one song a plain fold had lost to the exact key (Krovostok, "Юрик Паршев").

**A guest is not the artist.** The first version counted any credited name: credit agreed in
length 84.5 % of the time on 60 checked. Split by position, a credit that leads with our artist
agrees 96.1 % and one that only mentions it 76.5 %. The guests are duets and covers: Eric Clapton's
"Ten Long Years" found B.B. King & Eric Clapton's, Joan Jett's "I Hate Myself for Loving You" found
Dolly Parton's cover with her as guest (now exact on the band's own, "&" being "and").

**Another take is another recording.** Queen's "Live at Wembley Stadium" songs find the studio
recordings by name, and lengths agree 54 % of the time. They go to review rather than being
guessed: 0.4 % of what listeners played or judged. Rock is the one family where the certain share
fell below the exact key's, for this reason.

**What is still missing** is mostly script and works. Japanese is 37.5 %: where one side writes
romaji and the other kana or kanji, the names never meet; MusicBrainz's artist aliases, in the full
dump rather than the canonical one, are the way across. Classical and soundtrack titles are work
titles written many ways ("Nocturne No.1 In B Flat Minor, Op.9 No.1"), and lo-fi is mostly not in
MusicBrainz. Lengths are not used to match because the canonical dump has none; the full dump's
recording lengths would let a take or a guest be decided without a person.

## Splitting MusicBrainz's song groups by version, 2026-10-14

The canonical dump keeps one recording per artist credit and title and redirects the others to it:
7.9 million recordings point to 3.6 million canonical ones. For the songs we matched, 71.0 % of the groups
hold more than one recording and 48.5 % more than one version, live above all: 43.3 % hold a live
take, and Pearl Jam's "Even Flow" gathers 853 recordings. A live and a studio version stay two
records, so `caracal/versions.py` splits each group by version and dates each version by the
earliest release among its recordings, which is what a song's year means.

What a recording is comes from the full MusicBrainz export rather than the canonical dump.
`scripts/extract_mb_recordings.py` streams mbdump.tar.bz2 (export of 2026-10-11, CC0, 7.6 GB)
through bzip2 without writing it to disk, checks it against the published SHA-256, and keeps one row
per recording: 40,532,448 rows, 1.1 GB, 14 minutes. Each row holds the earliest release (any status;
without bootlegs; official only), the release count, the release-group types the recording appears
on and off, its work-link attributes, its length and its disambiguation. Its years equal the ones the
open-sources probe read from the MusicBrainz API for the same 1,326 recordings, every one of them.

A recording's version comes from its disambiguation first ("live, 1991-05-17: …", "demo", "radio
edit"), then the live, partial or medley attribute of its work link, then release groups it is only
ever on (live albums, demos, remixes, DJ mixes). A song takes the version its own title names
(live, demo, edit, re-recorded; `caracal.matching.dropped_version`), the original otherwise.

Years, for the certain matches in the stratified sample with a year on both sides (1,037):

| MusicBrainz year from | agrees with the catalog (±1) | MB earlier | MB later |
|---|---:|---:|---:|
| the canonical recording | 80.2% | 7.5% | 12.2% |
| the song's version | 82.1% | 9.5% | 8.4% |

**"MB later" is the error that can be counted.** The catalog's year is the date of the release
Spotify carried, often a reissue, so it can be late but is rarely early: a MusicBrainz year later
than it is nearly always a late copy or the wrong recording. The version's earliest release cuts
that share from 12.2 % to 8.4 %. Johnny Cash's "Don't Take Your Guns to Town" goes from 1967 to
1958, Marvin Gaye's "If I Should Die Tonight" from 1987 to 1973, Sepultura's "Troops of Doom" from
1990 to 1986. Papa Roach's "Burn" goes from 2017 to 2010: the canonical recording was a 2015 live
take and the studio one was redirected to it. The version's year is earlier than the canonical
recording's for 95 songs. Where it is, the recording that dates it is as long as ours (±7 s) for
77.5 % of the 80 with a length, so it is mostly the same take on an earlier release. "MB earlier"
rising from 7.5 % to 9.5 % is mostly the catalog's reissue dates being found out.

**Three rules came from reading the moves.** Bootleg sleeves are not dates: "Newport Complete,
1963-1965" put "Like a Rolling Stone" in 1963, so bootlegs date a version only when nothing else
does. Official releases are not the only ones: many early releases carry no status at all. And the
work link's instrumental attribute sits on whichever copies of a take an editor linked, so it split
Wes Montgomery's one "The Shadow of Your Smile" in two and dated the half without it 1987, not 1965;
it is no longer read.

**Takes and canonical live recordings.** 89 songs' titles name a take, and their group holds that
version for 55: 47 of 53 live, 8 of 35 edits (an edit mostly has its own title, so its own group).
Where it is found, its recording is as long as ours for 81.5 %, against 55.1 % for the canonical
recording. For 354 plain titles (3.8 %) the canonical recording is not the original at all, usually
a live take. The group holds the original for 237 of them, and taking it raises the length
agreement there from 52.3 % to 67.0 %.

**What is left is mostly credit.** A group never crosses artist credits, and the rest of "MB later"
is mostly the right take under another one. Our "Bold as Love" (251 s) matched the copies credited
to Jimi Hendrix: 208 s long, and dated only by bootlegs. The 1967 album's recording is credited to
The Jimi Hendrix Experience, 250.7 s long, and the matcher never sees it. Prince's "Gett Off"
(273 s) matched a 1992 live take credited to Prince (372 s) at the exact stage, while the single,
credited to Prince & The New Power Generation, waited at the credit stage below it. The first case
needs artists linked across credits (a band and its leader). The second needs the matcher to weigh
length and version across its candidates, the roadmap's "artist + title + duration + version
together".

The probe's Discogs years are no referee here. The probe reached Discogs through the canonical
recording's release group, so its years lean towards that recording's: Papa Roach's "Burn" has 2017
there, the year of the live album.

## Weighing length and version in the matcher, 2026-10-14

The matcher took the first candidate its names found, so an exact credit beat a better one at the
credit stage: Prince's "Gett Off" found a 1992 live take credited to Prince alone, not the single
credited to Prince & The New Power Generation. Now the scan keeps up to eight candidates per song
(15,822 for the 9,428 matched songs) and `caracal.matching.choose` reads their groups: the
recordings the canonical dump folded into each, split by version, with their lengths from the full
export (`caracal.mbdata`). Exact and credit candidates whose group holds the version the title
names come first, those with a recording as long as ours (±7 s) before the rest. Only then does
the stage decide. Such a candidate is certain. When none qualifies, every candidate is ordered by
how well it fits, before its stage, and the best one goes to review. A match is now certain only
when its group holds the version its title names: a plain title whose group holds nothing but live
takes goes to review, and a "- Live" title whose group has a live version no longer does.

**Another candidate for 92 songs (1.0 %)**, 74 of them certain (38 credit, 36 exact) and 18 sent to
review with a better candidate than before. Length cannot referee this, since the choice prefers
it, so the year does. Of the 78 with a year on all three sides, the names-only pick agreed with the
catalog's year 33.3 % of the time and was later than it 52.6 %. The new choice agrees 69.2 % and is
later 23.1 %. Prince's "Kiss", "Raspberry Beret", "Take Me with U" and "Sometimes It Snows in April"
move to Prince and The Revolution, "Gett Off" to Prince & The New Power Generation, George Michael's
"I Knew You Were Waiting (For Me)" from a live take to the duet with Aretha Franklin, and 2Pac's
"Hit 'Em Up" to 2Pac featuring The Outlawz. Pearl Jam's "Faithful" now goes to review with the
studio take, spelt "Faithfull" on the album and found only fuzzily, instead of a live one. Another
245 songs keep their candidate but are given another recording of its group, such as Papa Roach's
"Burn", whose studio take sat behind a live canonical recording.

**Certain shares move both ways.** On the sample, certain goes from 70.2 % by names to 69.5 %.
Rock rises from 86.7 % to 90.0 % as live titles find their live versions. Hip hop falls from
81.7 % to 80.0 % and soundtrack from 53.3 % to 50.0 %, as plain titles whose groups hold only other
versions go to review. Of the songs listeners played or judged, 91.2 % carry over unattended (91.4 %
by names alone), 0.5 % wait as another take, 1.0 % as guest or fuzzy, and 7.2 % have no match.
With the choice in place, the version-split years agree with the catalog's for 82.5 % of the
sample's certain matches, and the countable error, MusicBrainz later than the catalog, is 7.7 %:
12.2 % by names and canonical recordings alone.

| lane | matches | with a length | a recording as long as ours | by chance |
|---|---:|---:|---:|---:|
| exact | 9029 | 8949 | 98.6% | 13.4% |
| credit | 134 | 133 | 97.0% | 6.9% |
| another take | 97 | 94 | 77.7% | 11.1% |
| guest | 39 | 37 | 78.4% | 6.5% |
| fuzzy | 129 | 118 | 77.1% | 4.7% |

This table is not the earlier one. That one compared a single recording's length with ours. This
one asks whether any recording of the version given is as long as ours. A version with many
recordings has many lengths, so chance rises with it: 13.4 % for exact, where groups are largest.

**What review sees** is mostly right and held for a reason a person can settle in a glance.
Daft Punk's Alive 2007 tracks are live recordings whose titles never say so, and their groups hold
only live takes. La Oreja de Van Gogh's "Directo Mexico" says live in Spanish, which the title
rules do not read. Radio edits find groups without an edit. Aphex Twin's "aisatsana [102]" exactly
names a DJ-mix copy, while the studio recording is titled "aisatsana" alone. Band against leader
(The Jimi Hendrix Experience for Jimi Hendrix) is still unseen: those recordings are never
candidates.

## Genres from Wikidata, 2026-10-14

The catalog's families come from Spotify's artist genres and leave with the rebuild.
`scripts/wikidata_genres.py` takes the same kind of thing from Wikidata (CC0): each MusicBrainz
artist's genres (P136), mapped onto the twenty families. A genre's English label goes through the
catalog's own FAMILY_PATTERNS, with a few additions and narrowings for Wikidata's wording, and a
handful of misreadings are set by hand. A genre whose label names no family takes its nearest
ancestors' in the genre graph (P279). Of the 4,661 artists credited on our certain matches, 4,127
have a Wikidata item, 3,590 a genre and 4,020 a country. Their 769 genres include 97 that map to
nothing (324 of 9,417 artist-genre pairs: gospel, Christian, easy listening, new age, experimental)
and 151 placed through an ancestor (dirty south to hip hop, doo-wop to R&B, rockabilly to rock).

91.4 % of the 9,163 certain matches get a family, against 85.3 % with one in the catalog. Where
both have one (7,340), they share one 92.2 % of the time. Judged by Discogs, whose fifteen genres
are given per release and come from neither Spotify nor Wikidata (548 songs with a master in the
probe; the scenes left out, as Discogs files them all under Folk, World, & Country):

| families from | calls | Discogs agrees | blues | classical | electronic | funk / disco | jazz | r&b / soul |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| the catalog (Spotify genres) | 862 | 70.5% | 30.2% | 22.7% | 77.5% | 39.2% | 54.8% | 74.5% |
| Wikidata, every genre | 1,133 | 68.5% | 43.2% | 40.0% | 71.4% | 46.0% | 50.0% | 55.8% |
| Wikidata, the rule | 891 | 76.9% | 55.2% | 66.7% | 85.4% | 65.6% | 60.4% | 66.7% |
| Wikidata, top family only | 669 | 84.6% | 71.4% | 72.7% | 91.2% | 68.8% | 78.8% | 76.0% |

**An artist's every genre is too many.** Wikidata lists the genres of a whole career, and taking
them all makes a third more calls than the catalog did, fewer of them right. The rule keeps a
family when at least half as many of the artist's genres name it as name its most named one. That
makes about as many calls as the catalog (891 against 862), and more of them are right (76.9 %
against 70.5 %). Taking the top family alone is more precise still but makes a quarter fewer calls.

**Scenes come from countries.** Wikidata's genre for a Turkish singer is "pop music", so genres
alone give the turkish family to 16.2 % of the catalog's Turkish songs. The artist's country (P495
country of origin, P27 citizenship) gives it to 97.8 %, and 96.4 % of those calls are in the
catalog's Turkish family too. Latin, from Spain and Latin America, finds 95.3 % of the catalog's
latin songs, with 81.7 % of its calls in that family (from genres alone: 66.6 % and 93.7 %). World
stays with genres, since by country ABBA and Rammstein would be world music. Against the catalog
it agrees poorly (60.0 % of its calls, 16.3 % of the catalog's), but the catalog's world is no
reference: 469 of its world songs are Turkish, put there by the pattern "arab" reading "arabesk".

Against the catalog, family by family:

| family | Wikidata says | catalog says | both | Wikidata's call in the catalog | catalog's call in Wikidata |
|---|---:|---:|---:|---:|---:|
| pop | 2036 | 2354 | 1308 | 64.2% | 55.6% |
| rock | 3629 | 3356 | 2793 | 77.0% | 83.2% |
| metal | 622 | 632 | 476 | 76.5% | 75.3% |
| hip hop | 857 | 661 | 588 | 68.6% | 89.0% |
| r&b / soul | 877 | 499 | 410 | 46.8% | 82.2% |
| electronic | 721 | 447 | 280 | 38.8% | 62.6% |
| jazz | 549 | 610 | 408 | 74.3% | 66.9% |
| blues | 248 | 292 | 178 | 71.8% | 61.0% |
| classical | 151 | 185 | 66 | 43.7% | 35.7% |
| country | 375 | 343 | 292 | 77.9% | 85.1% |
| folk / acoustic | 508 | 715 | 304 | 59.8% | 42.5% |
| indie / alternative | 960 | 752 | 322 | 33.5% | 42.8% |
| punk | 443 | 473 | 268 | 60.5% | 56.7% |
| latin | 520 | 446 | 425 | 81.7% | 95.3% |
| reggae | 111 | 138 | 50 | 45.0% | 36.2% |
| turkish | 881 | 868 | 849 | 96.4% | 97.8% |
| world | 220 | 809 | 132 | 60.0% | 16.3% |
| soundtrack | 42 | 93 | 33 | 78.6% | 35.5% |
| funk / disco | 226 | 289 | 122 | 54.0% | 42.2% |
| chill / lo-fi | 100 | 154 | 66 | 66.0% | 42.9% |

Low agreement here is not always Wikidata's fault. The catalog's reggae family holds reggaeton by
the same substring that put it there ("reggae"); the mapping no longer does.

**The old patterns misread Wikidata's words in a few places**, each now set apart. "Musical" put
rapping in soundtrack through "musical technique", and chanson through "song" and "musical work"
(the walk up now stops at classes that are not genres). "Dance" put forró and mambo in electronic
through "Brazilian dance" and "Latin dance". "Folk-pop" holds "k-pop", "rhythm and blues" holds
"blues", "hardcore hip-hop" holds "hardcore", and "arabesque" holds "arab". Labels are folded
before matching ("forró" meets "forro"). They are read in English, or in Wikidata's
language-neutral "mul" where an item has no English one: punk rock has none.

**What Wikidata leaves out:** the long tail (37.8 % of the sample's long-tail songs get a family),
songs with featured artists (54.6 %), the German region (64.3 %), and the 97 genres with no family.
Which tier these families take in `caracal/genre_policy.py` is the rebuild's to decide; they are
artist-level, as Spotify's were.

## Release languages, 2026-10-14

The extraction from the full MusicBrainz export (`scripts/extract_mb_recordings.py`) now keeps,
for every recording, the language most of its releases give for their tracklist, and the share of
those releases that agree. Releases marked "several languages" (mul) or "no linguistic content"
(zxx) are not counted. It is the language the titles are written in, near what is sung but not the
same. `scripts/measure_languages.py` measures it on the 9,163 certain matches, reading the language
of the recording that stands for each song's version.

96.1 % of them get a language; the catalog's own language column, filled from the cards a model
wrote, covers 4.9 % of the catalog. All of a song's releases agree on the language for 80.7 % of
those songs, and at least four in five agree for 97.9 %. English 77.2 %, Turkish 10.7 %, Spanish
4.7 %, French 1.9 %, German and Portuguese 1.1 % each. In the sample's regions, songs tagged
Turkish come out 90.2 % Turkish, Latin 86.3 % Spanish or Portuguese, German 70.0 % German and
Japanese 53.8 % Japanese.

Where a card named the lyrics' language too (6,306 songs), the two agree 97.8 % of the time:
English 99.5 %, Turkish 97.7 %, Spanish 93.5 %, German 93.8 %, French 91.4 %, Japanese 100 %,
Hindi 78.3 % (the releases say Urdu or Punjabi), Portuguese 75.7 %. Korean is the exception, at 0
of 36: K-pop's tracklists are written in English, and so their release language is English. For
Korean, and in part Japanese, the release language cannot say what is sung.

**The scene families take the language as well as the country.** Of the 7,815 certain matches with
a family in the catalog:

| family | from | calls | in the catalog's | of the catalog's |
|---|---|---:|---:|---:|
| turkish | the artist's country | 880 | 96.4% | 94.3% |
| turkish | the release language (Turkish, Ottoman Turkish) | 824 | 96.7% | 88.7% |
| turkish | either | 901 | 96.3% | 96.6% |
| latin | the artist's country | 458 | 81.9% | 79.8% |
| latin | the release language (Spanish, Portuguese) | 448 | 83.3% | 79.4% |
| latin | either | 533 | 81.6% | 92.6% |

Either source alone misses songs the other finds, at no cost in precision. The mapping in
`scripts/wikidata_genres.py` now gives a song turkish or latin when its artist's country or its
release language says so, alongside the genres. Families now reach 92.3 % of the certain matches
(91.4 % before), turkish 98.1 % of the catalog's Turkish songs at 96.3 % precision, and latin
96.1 % at 80.3 %. Songs by artists from Turkey that are not released in Turkish are few (7: five
English, two German). Latin artists' songs released in English are many more (54 of 58).

## Versions named in titles, 2026-10-15

Two gaps in reading versions showed in the songs held for review. A title can name its take in
another language ("La Niña Que Llora en Tus Fiestas - Directo Mexico", "Primavera (Ao Vivo)",
"Bir Beyaz Orkide (Canlı)"), and cleaning keeps such a suffix, since only English ones are dropped.
And MusicBrainz's own title can name the version ("Mujer amante (en vivo)", "Dios bendiga
(remix)") when no comment or link on the recordings does. Every recording a canonical group folds
together carries the group's title, so a title that names a version gives it to every recording of
the group nothing else gave one (`caracal.versions.title_version`, used by the matcher's choice and
by the catalog build).

In a title the English word "live" counts only where it reads as a take: "(Live)", "- Live at
Wembley Stadium", "(live version)". Muddy Waters' "I Love The Life I Live (I Live The Life I Love)"
has a subtitle there, not a take. A title ending in the word "remix" names one ("Back To Sleep
REMIX"). For our own titles, what cleaning dropped ("- Single Version", "- Mono") names no other
take, as before.

Certain matches went from 9,163 to 9,180: 17 gained (10 remixes, 7 live takes) and none lost. Of the
songs listeners played or judged, 91.4 % carry over unattended, now each to the version it is.

## The rebuilt catalog's sources, 2026-10-15

The rebuild's first build (docs/rebuild.md) adds two sources to the MusicBrainz export.

**ListenBrainz listen counts.** ListenBrainz's popularity endpoint takes a thousand recordings a
request, under a limit of 30 requests in 10 seconds. `fetch_listens.py` asked it for all 32.1
million canonical recordings. Its first attempt crawled at 1.1 requests a second: a new connection
that tried IPv6 first hung for a full minute before falling back. Over IPv4 the rate was 2.44. Who
is counted matters more than the count. On half the recordings, 67 % of those with any listener had
an English tracklist, and the most listened were Nirvana, Radiohead, Oasis and Coldplay. A single
threshold would make a catalog as English as ListenBrainz's listeners: 100 listeners kept 5,522
Turkish, 2,618 Korean and 803 Hindi recordings out of 2.26 million. So the scope keeps each
language's 20,000 most listened (among those with two listeners or more) whatever the threshold,
and popularity is ranked within each language, so that the most listened Turkish song stands where
the most listened English one does. The floor does not help where ListenBrainz's listeners barely
listen at all: of the open-sources sample's Latin-family songs, a third were in scope on half the
data.

**ListenBrainz co-listening.** (Measured on lists the API misattributes; see "ListenBrainz's lists
are misattributed" below.) The labs similar-artists endpoint takes a list of artists in one
request (500 answered in 0.6 s), with the session algorithm the 2026-09-12 probe measured best.
For the 170,920 artists of a rehearsal build, 78,140 have neighbours (1.44 million edges), and 81 %
of its records have at least one artist with them, 74–87 % across the larger languages. A
neighbour shares a genre family with its artist 75.2 % of the time; shuffled, 22.8 %.

**Wikidata**, all at once: 332,374 artists with a MusicBrainz id, in 256 queries split by the id's
first two characters; 137,188 of them have a genre, and the genre graph under them has 5,443
nodes.

**What the rehearsals caught.** The first, on 1.4 million canonical recordings, peaked at 2.3 GB.
The build now works one sixteenth of the canonical MBIDs at a time, and reads languages two million
rows at a time where a filter listing every listened recording held 4.3 GB. Among the most listened
"live" records were studio songs. Kings of Leon's "Taper Jean Girl", on twenty studio and
compilation releases and no live one, carries the live attribute on its work link, so that
attribute now counts only on a recording a live release carries. And a second version that a
history song adds no longer inherits its group's listeners.

## The first full build, 2026-10-15

ListenBrainz answered for all 32.1 million canonical recordings in 32,150 requests: 18,286,905 of
them have at least one listener (median 5, 90th percentile 181). The build
(`build_mb_catalog.py`, defaults) takes 14 minutes and 4.6 GB at its peak.

**Scope.** 2,573,254 canonical recordings have 100 listeners or more. The floor of 20,000 per
language adds 415,369 (Turkish 5,727 → 20,000, Korean 3,224 → 20,000, Chinese 6,108 → 20,000, Hindi
1,264 → 17,572, Italian 17,618 → 20,000), and the history the few of its 9,182 certain songs neither
brings in: 2,989,609 records. For a song nobody here has played, the rule is what decides, and of
the open-sources sample's certain matches it keeps 63.3 %: indie 92 %, rock and jazz 87 %, the
Turkish region 67.9 % (33.9 % without the floor), German 45.2 %, Japanese 40.7 %, the long tail 24.4
%, the Latin region 22.6 %. ListenBrainz knows 90.6 % of those Latin songs, but few of its listeners
play them, and the floor cannot help: Spanish has 59,995 records above the threshold.

| field | rebuilt | old |
|---|---:|---:|
| a year | 98.8 % | 10.2 % |
| a year to the day | 49.9 % | — |
| a language | 97.0 % | 4.9 % |
| a family | 67.9 % | 33.1 % |
| a region tag | 28.2 % | 14.8 % |
| a length | 97.1 % | — |

**How it leans.** The catalog is as ListenBrainz's listeners are. 68.7 % of its records have an
English tracklist, a quarter are rock (26.3 %; the old catalog's cards said 4.9 %), and 42.5 % of
the dated ones are from the 2000s (old 22.5 %). Among the 63,829 records with 10,000 listeners or
more, 52 % are from the 2000s and almost none from the 2020s: Nirvana's "Smells Like Teen Spirit"
has 321,359 listeners, Olivia Rodrigo's "drivers license" 7,818. Popularity is a percentile within
the language, so no language is ranked under another, but within English the counts favour what an
older indie and rock crowd has played for years.

**A lower threshold beside English.** The sample's certain matches the scope would keep, with the
floor of 20,000 in every row (an ad hoc run of `measure_scope.py`'s data):

| English, other languages | records | all | Latin region | German | Japanese | Turkish | long tail | 2022+ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 100, 100 (the build) | 2,988,623 | 63.3 % | 22.6 % | 45.2 % | 40.7 % | 67.9 % | 24.4 % | 54.9 % |
| 100, 50 | 3,223,561 | 67.4 % | 39.6 % | 57.1 % | 44.4 % | 67.9 % | 27.8 % | 70.6 % |
| 100, 25 | 3,555,002 | 70.9 % | 50.9 % | 69.0 % | 44.4 % | 71.4 % | 30.0 % | 77.5 % |
| 100, 10 | 4,226,938 | 75.4 % | 58.5 % | 73.8 % | 59.3 % | 73.2 % | 33.3 % | 86.3 % |
| 50, 25 | 4,343,828 | 74.5 % | 50.9 % | 69.0 % | 55.6 % | 71.4 % | 41.1 % | 78.4 % |

A fifth more records for the languages ListenBrainz under-hears more than doubles the Latin share;
the choice is one of size, and it is open.

**Years from a namesake.** The first full build dated classics by their reissues: Pink Floyd's
"Breathe (in the Air)" 2023 (29,642 listeners), Smashing Pumpkins' "Today" 2023 (40,228; the 1993
one, credited to "The Smashing Pumpkins", has 458), the Beatles' "Let It Be (Remastered 2009)" 2020.
MusicBrainz groups recordings by credit and title, so a reissue under a slightly different one
stands apart, and ListenBrainz may count the song's listeners on it; 33,522 records (1.1 %) were
dated five years or more after a record of the same first artist and base title. A record now takes
the year of an earlier namesake of the same version whose length is within the matcher's seven
seconds, or whose whole title agrees where a length is unknown (`namesake_years`): 13,747 records,
2,309 of them with 1,000 listeners or more, and 570 that had no year. Three seconds missed "Breathe"
(2:48.7 and 2:45.0) and "Let It Be" (4 s). Taylor Swift's "(Taylor's Version)" recordings, which say
what they are only in their titles, are re-recordings now and keep their own year, and acoustic
takes named in other languages ("Deniz Kabuğu - Akustik", "Whisky e Gelo - Acústico") are acoustic:
187 more.

**Co-listening.** (Misattributed; see "ListenBrainz's lists are misattributed" below.) The labs
endpoint answered for 122,478 of the 291,126 artists asked (2.18 million
edges). 80.7 % of the records have an artist with neighbours: 94.6 % of those with 1,000 listeners or
more, 45.9 % of those the floor or the history brought in under 100; Turkish 72.6 %, Korean 71.5 %.

**Search.** `measure_mb_search.py` asks the app's own search for 3,000 of the history's songs, by
artist and cleaned title, in both catalogs. Its first run on the full build found the right record
first for 94.1 % in the rebuilt catalog against 98.7 % in the old: a record whose words hold the
query's scores 100 however many more it has, so "Haram Geceler" beat "Geceler", and a version the
titles do not name could beat the song. With the night's changes to `Catalog.search` (punctuation
and apostrophes, the original first unless the query ends in "live" or "remix", and a title the
query says whole first, judged on the title as the matcher cleans it) the old catalog comes to
99.2 % and the rebuilt one to 96.6 %. In the rebuilt one another version (0.3 %) or a namesake under
another credit (2.2 %: "The Jimi Hendrix Experience" for "Jimi Hendrix") comes first for 2.5 % more,
and 99.8 % are among the first ten (old 100 %). What is left is mostly spelling. A title spelled
otherwise ("Bu Şarkılarda Olmasa" for MusicBrainz's "Bu Şarkılar da Olmasa") is now looked for among
the titles of the artist the query starts or ends with, letter by letter (`fuzz.ratio` ≥ 85: WRatio
gives 90 to one shared word, "Make Me Wanna Holler" and "Fool of Me"), before the typo fallback,
which reads only the 150,000 most popular records. A credit MusicBrainz writes without its join
("Karan AujlaMxrci") is still not found.

**The history**, migrated on a copy of the live database: 7,250 of 7,698 judgements (94.2 %), 6,403
of 6,837 plays (93.7 %) and 115,592 of 119,787 recommendations (96.5 %) move to the new ids; the
rest wait in `legacy_*` tables. 767 iTunes previews move with them.

**Cards.** `plan_cards.py` orders the records of 297 languages by the square-root rule. 200,000
cards would cover 30,605 English records (1.5 %), 5,510 Japanese, 3,029 Turkish and 3,020 Korean
(15 %), at $3.79 on gpt-5-nano or $12.15 on gpt-5.4-nano in batch; 500,000 cards $9.47 or $30.38;
the whole catalog $56.65 or $181.62.

**Not solved here.** K-pop and J-pop tracklists written in English: on the rehearsal, 37 % of the
Korean-region records and 31 % of the Japanese had an English tracklist, so their language says
English where the region says Korean. Songs split across credits keep both records, each with its
own year and listeners: Queen's "Under Pressure" (118,468 listeners, dated 1985) stands beside
Queen & David Bowie's (72,143, 1981), 32 seconds longer; "Jimi Hendrix — Ain't No Telling" is a
2025 auction tape with 12,877 listeners beside the Experience's 1967 song. And the queue's
near-duplicate rule reads audio vectors (docs/rebuild.md).

## The rebuilt catalog's first cards, 2026-10-15

The card writer was chosen again on the rebuilt catalog, since a budget of ten dollars made the
cheaper model tempting. `gpt-5-nano` at its default effort had spent 646 output tokens a song on
reasoning (2026-09-09). At `--effort minimal` it took 58 + 81 tokens a song, cheap enough, but it
called 94 % of the history's songs unknown, where `gpt-5.4-nano` had called 21 % of the same songs
unknown; on 100 little-known records it said "low" 91 % of the time against 72 %. Where both knew a
song their themes seldom met (Jaccard 0.06), and `gpt-5-nano`'s were the weaker: Sagopa Kajmer's
"Beyâban" as love and romance. The cards stay with `gpt-5.4-nano`.

One batch of 100,000 records, the history's 5,073 first and then `plan_cards.py`'s order, came back
in under three hours: 99,742 cards for 5.68 million tokens in and 5.34 million out, $3.90, which is
57 + 53 tokens a song (the 2026-09-09 estimate was 70 + 86). 23.3 % carry knowledge (19 % medium,
4.3 % high). By language, the share the model knew: English 61 %, Turkish 36 %, Spanish 35 %, French
34 %, Portuguese 31 %, Russian 30 %, Japanese and German 28 %, Polish 14 %, records with no language
26 %. The square-root order reaches far down the smaller languages' lists, where the model knows
little; the honest "low" keeps those out of the text index rather than filling it with guesses.

## Co-listening in the scorer, and the scope at 100 / 25, 2026-10-15

The owner chose the lower threshold beside English: records in any language but English, or in
none, now need 25 ListenBrainz listeners (English still 100). The build keeps 3,555,222 records
(3,251,636 above their threshold, 303,366 by the floor), 19.5 minutes and 4.1 GB at its peak.
English falls from 68.7 % of the records to 57.8 %; Spanish rises from 2.0 % to 3.6 %, Japanese from
2.2 % to 4.0 %; 35.4 % carry a region tag (28.2 %). A language is known for 92.6 % (97.0 %), since
the lower threshold also takes in records whose releases name none. 17,195 records take an earlier
namesake's year.

The rebuilt catalog has no audio, so beside what a listener liked the scorer had only genre,
language, era and popularity. Two things now stand in. Each record carries a song key, its first
artist (a leading "the" aside) and its title without brackets or a dash suffix, and a queue takes one
record of a song: the near-duplicate rule compared audio vectors, and the one-per-artist rule sees
"Smashing Pumpkins" and "The Smashing Pumpkins" as two artists. And a co-listening term
(`W_COLISTEN`) lifts the artists ListenBrainz's listeners play beside the ones a listener likes, each
by its edge over that artist's best, and a request that names songs lifts the neighbours of their
artists as `W_SEED_SIM` lifts what sounds like them. The edges between the catalog's artists are
written beside it: 2,131,564 among 308,672 artists, after 43,723 artists the new scope added were
asked.

(The edges below were misattributed; see "ListenBrainz's lists are misattributed".) Replaying the
play log through the scorer on the rebuilt catalog (`eval_next_item.py`, with the
history migrated to the new ids; 1,087 first-time songs from 33 listeners):

| W_COLISTEN | recall@10 in pool | recall@100 of the catalog | MRR | median rank | Turkish answers, recall@10 |
|---:|---:|---:|---:|---:|---:|
| 0 | 0.203 | 0.0046 | 0.00072 | 378,339 | 0.255 |
| 0.25 | 0.219 | 0.0101 | 0.00071 | 339,704 | 0.298 |
| 0.5 | 0.236 | 0.0101 | 0.00043 | 320,692 | 0.346 |
| 1 | 0.260 | 0.0074 | 0.00033 | 274,208 | 0.394 |

Every weight helps on the sampled pool, and the whole catalog's top hundred is best at 0.25 and 0.5;
above 0.5 the neighbours crowd the very top. 0.5 is kept. None of these differences is separated
from zero: the log is 33 listeners, and 78.2 % of the first-time songs had been queued by the old
recommender, whose scorer is not this one.

## The ask suite and the play log on the rebuilt catalog, 2026-10-15

Both backends side by side the same evening, the same planner and cache: the old catalog on 8010,
the rebuilt one (3,555,222 records, 99,842 cards, co-listening) on 8011 with the history migrated
to its ids.

| kind | old catalog | rebuilt, first run | rebuilt, after the fixes |
|---|---:|---:|---:|
| theme | 50 % | 50 % | 30 %, then 50 % and 50 % |
| list | 70 % | 60 % | 40 %, then 60 % and 50 % |
| negative | 80 % | 70 % | 80 % |
| occasion | 80 % | 90 % | 90 % |
| memory | 80 % | 80 % | 80 % |
| seed | 90 % | 100 % | 100 % |
| language | 90 % | 90 % | 90 % |
| record | 100 % | 88 % | 100 % |
| sound, mood, era, activity, control | 100 % | 100 % | 100 % |
| **all** | **88 %** (112/128) | **87 %** (111) | **85 %** (109) |

Theme and list read the cards and the model's shortlist and move most between runs (two
re-runs of those twenty scenarios scored 50 % and 50 % on theme, 60 % and 50 % on list), so the
rebuilt catalog understands requests as well as the old one, within the noise. Two of its first
run's failures were its own and are fixed: "Bohemian Rhapsody canlı versiyonu" played Faye Wong's,
because search broke ties on popularity within the record's language and read "canlı versiyonu" as
words of the title (it now breaks them on the percentile over all listeners, reads the version
asked for, and shows a version that is not the original in the title, "Bohemian Rhapsody (live)");
and "pop, explicit olmasın" came back empty, because no record there has a known explicit flag (a
rule the catalog cannot check now matches everything and is said).

The play log tells a different story, and it is not one this log can settle. Replayed through each
scorer (`eval_next_item.py`, first-time songs):

| | recall@10 in pool | recall@100 of the catalog | MRR | median rank |
|---|---:|---:|---:|---:|
| old catalog, old scorer (n = 1,270) | 0.657 | 0.2197 | 0.02739 | 860 |
| rebuilt, with co-listening (n = 1,087) | 0.236 | 0.0101 | 0.00043 | 320,692 |
| popularity alone, rebuilt | 0.167 | 0.0000 | 0.00001 | 515,554 |

78 % of those songs had been queued by the old recommender before they were played, so the old
scorer is largely finding its own choices again; on the songs never shown (11 and 10) both score
zero. Part of the gap is real all the same: the old scorer compared a listener's songs by their
audio, and the rebuilt one knows only which artists are played together. A song-level stand-in,
ListenBrainz's similar recordings or the card vectors, is the next thing the scorer needs.

## Songs played in the same sessions, 2026-10-15

(Everything below was measured on lists the API misattributes; see "ListenBrainz's lists are
misattributed" below for what holds.)

Artist co-listening cannot tell one of an artist's songs from another, and the old scorer had
compared a listener's songs by their audio. ListenBrainz's labs API also answers which recordings
are played in the same sessions as a given one. Of its algorithms, a pilot on 1,087 records
stratified by listeners and language chose the nine-thousand-day one:

| algorithm | records answered | neighbours that are ours | sharing a family (shuffled) |
|---|---:|---:|---:|
| 9,000 days | **16.4 %** | 94.2 % | **85.9 %** (46.7 %) |
| 7,500 days, top 1,000 listeners | 12.8 % | 93.3 % | 87.2 % (48.8 %) |
| 1,500 days, top 1,000 listeners | 4.7 % | 94.6 % | 89.7 % (58.8 %) |
| by listens | 0.5 % | 96.7 % | 92.6 % (62.6 %) |

Answers follow listeners: 74 % of records with 10,000 or more, 15 % from 1,000, 2 to 5 % below,
and 4 % of Turkish records, where artist co-listening (72.6 %) keeps carrying them.
`fetch_similar_recordings.py` asks the records with 1,000 listeners or more, most listened first,
500 a request; the most listened answer slowly (about 42 seconds a request at first, 19 by the
twenty-thousandth record). The 63,829 records with 10,000 listeners came first: 49,709 of them
(76 %) have neighbours, 1,073,896 edges between the catalog's records.

The scorer reads them in three places: a listener's liked, finished and onboarding songs lift
their neighbours (`W_SONGSIM`); a request that names songs lifts theirs, by the stronger of this
and artist co-listening, so that the named song stays first; and a played song is followed by the
songs played with it. A listener with liked songs is no longer cold where the catalog has no audio
to make a taste vector from: every listener of the rebuilt catalog had been, and popularity counted
twice for all of them.

Replaying the play log (`eval_next_item.py`, 1,087 first-time songs from 33 listeners):

| W_SONGSIM | recall@10 in pool | recall@100 of the catalog | MRR | median rank |
|---:|---:|---:|---:|---:|
| 0 | 0.255 | 0.0083 | 0.00033 | 318,688 |
| 0.5 | 0.264 | 0.0101 | 0.00153 | 315,371 |
| 1 | 0.267 | 0.0110 | 0.00188 | 312,620 |
| 2 | 0.269 | 0.0156 | 0.00187 | 311,663 |

The listener no longer counted cold took first-time recall from 0.236 to 0.255 by itself, and
Turkish answers from 0.346 to 0.471. The song-level term moves the very top: MRR five and a half
times higher at 1. Turkish is unchanged, having almost no song-level edges. 1 is kept, W_SIM's
weight in the old scorer: 2 measures no better at the top, and above 1 the songs played with a
listener's likes could outweigh what they ask for, which a replay of profiles without requests
cannot measure. The old scorer's own replay stays far ahead (0.657, MRR 0.027), for the
closed-loop reason above.

## ListenBrainz's lists are misattributed, 2026-10-15

The labs endpoints for similar artists and similar recordings take a list of references and answer
for all of them in one response, each row naming the reference it belongs to. That naming is wrong
for a list. A hundred popular artists asked together came back as 9,857 rows naming only 1,507
distinct artist-neighbour pairs, 2,217 of the rows on one artist; asked one at a time, the same
artists gave the same 9,857 rows as 9,857 pairs, a hundred each. Recordings likewise: a hundred of
the most listened gave 9,753 rows in every case, but 2,436 distinct pairs in one list, 4,431 in lists
of 25, 7,617 in lists of five. Everything fetched in lists of 500 that day is void, and so is what
was measured on it: the co-listening coverage and purity in "The rebuilt catalog's sources" and "The
first full build", the `W_COLISTEN` table in "Co-listening in the scorer" and everything in "Songs
played in the same sessions" except the choice of algorithm. The data is kept aside in
`batched-misattributed/`. Both fetchers now ask one reference a request, four at a time, about
sixteen a second, and keep only rows that name the reference asked.

Asked that way, the 63,829 records with 10,000 listeners have 51,125 answered (80.1 %), 1,868,640
edges between the catalog's records, a median of 28 a record; 87.4 % of the edges join records
sharing a family (47.4 % shuffled), close to what the lists had shown. Replayed with artist
co-listening off, since its edges are being fetched again:

| W_SONGSIM | recall@10 in pool | recall@100 of the catalog | MRR | median rank |
|---:|---:|---:|---:|---:|
| 0 | 0.198 | 0.0055 | 0.00160 | 382,390 |
| 0.5 | 0.205 | 0.0083 | 0.00231 | 373,206 |
| 1 | 0.209 | 0.0147 | 0.00256 | 364,814 |
| 2 | 0.215 | 0.0138 | 0.00226 | 364,814 |

1 is kept: the catalog's top hundred holds the next song 2.7 times as often as without the term,
and MRR is 1.6 times as high. Turkish answers stay at 0.308 at every weight, without song-level
edges; the lists' artist edges, wrong as they were, had carried them to 0.471, which is what the
artist edges asked one at a time have to answer to.
