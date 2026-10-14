"""Every MusicBrainz artist Wikidata knows, with its genres and countries, and the genre graph.

scripts/wikidata_genres.py asks Wikidata about the artists one measurement needs. The rebuilt
catalog needs every artist it may hold, so this asks for all items with a MusicBrainz artist id
(P434) at once, 256 queries split by the id's first two characters, and keeps their genres (P136)
and countries (P495 country of origin, P27 citizenship). Then it reads the genre graph (labels and
P279 parents) for every genre seen, so that wikidata_genres can map them offline.

Answers go through wikidata_genres.Sparql's cache (data/raw/wikidata/sparql.jsonl), so a run that
stops resumes for free. Output: data/raw/wikidata/artists.parquet (artist_mbid, genres, countries;
QIDs) and genres.parquet (qid, label, parents).

Usage: uv run python scripts/fetch_wikidata.py
"""

from __future__ import annotations

import time

import pyarrow as pa
import pyarrow.parquet as pq
from wikidata_genres import CACHE, Artist, Sparql, _qid, genre_graph

OUT = CACHE.parent
HEX = "0123456789abcdef"


def artists_with_prefix(sparql: Sparql, prefix: str) -> dict[str, Artist]:
    rows = sparql.select(
        "SELECT ?mbid ?genre ?country WHERE { ?artist wdt:P434 ?mbid . "
        f'FILTER(STRSTARTS(?mbid, "{prefix}")) '
        "OPTIONAL { ?artist wdt:P136 ?genre } "
        "OPTIONAL { { ?artist wdt:P495 ?country } UNION { ?artist wdt:P27 ?country } } }"
    )
    out: dict[str, Artist] = {}
    for b in rows:
        got = out.setdefault(b["mbid"]["value"], Artist())
        if "genre" in b:
            got.genres.add(_qid(b["genre"]["value"]))
        if "country" in b:
            got.countries.add(_qid(b["country"]["value"]))
    return out


def all_artists(sparql: Sparql, log=print) -> dict[str, Artist]:
    known: dict[str, Artist] = {}
    t0 = time.time()
    for a in HEX:
        for b in HEX:
            try:
                known |= artists_with_prefix(sparql, a + b)
            except Exception:  # noqa: BLE001 - a prefix too big for one answer is asked in sixteen
                for c in HEX:
                    known |= artists_with_prefix(sparql, a + b + c)
        log(f"  {a}x: {len(known):,} artists, {time.time() - t0:.0f}s")
    return known


def main() -> int:
    sparql = Sparql()
    known = all_artists(sparql, log=lambda s: print(s, flush=True))
    mbids = sorted(known)
    pq.write_table(
        pa.table(
            {
                "artist_mbid": mbids,
                "genres": [sorted(known[m].genres) for m in mbids],
                "countries": [sorted(known[m].countries) for m in mbids],
            }
        ),
        OUT / "artists.parquet",
        compression="zstd",
    )
    used = {q for a in known.values() for q in a.genres}
    print(
        f"{len(known):,} artists, {sum(bool(a.genres) for a in known.values()):,} with a genre; reading {len(used):,} genres",
        flush=True,
    )
    graph = genre_graph(sparql, used)
    qids = sorted(graph.parents)
    pq.write_table(
        pa.table({"qid": qids, "label": [graph.labels.get(q, "") for q in qids], "parents": [graph.parents[q] for q in qids]}),
        OUT / "genres.parquet",
        compression="zstd",
    )
    print(f"{len(qids):,} genres and ancestors written", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
