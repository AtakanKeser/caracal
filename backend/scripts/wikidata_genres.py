"""Genres from Wikidata, mapped onto our twenty families.

The catalog's families came from Spotify's artist genres run through FAMILY_PATTERNS
(scripts/build_catalog.py), and they leave with the rebuild (docs/roadmap.md). Wikidata (CC0) says
the same kind of thing: an artist's genres (P136), each an item in a graph of genres (P279, subclass
of). This module reads both for MusicBrainz artists (P434) and maps every genre onto the families:

  1. its English label, accents dropped, through FAMILY_PATTERNS, with the few patterns Wikidata's
     wording needs added (WIKIDATA_PATTERNS: "rhythm and blues", "world music", "Anatolian rock")
     and two that it misreads narrowed (DROPPED: "musical" and "dance" name too much there)
  2. a label the patterns misread is set by name instead (OVERRIDES: arabesque is Turkish, not Arab;
     rhythm and blues is R&B, not blues)
  3. a genre whose label names no family takes its nearest ancestors': the parents that name one,
     else the grandparents, up to MAX_DEPTH steps up. The walk stops at classes that are not genres
     ("song", "musical work"): through them chanson reached soundtrack by the word "musical".

An artist lists every genre of a career, so not all of them are kept: a family stays when at least
half as many of the artist's genres name it as name its most named one. On 2026-10-14, judged by
Discogs' genres for the same releases, that made 891 calls on 548 songs at 76.9 % agreement, where
every genre made 1,133 at 68.5 % and the old catalog's Spotify genres 862 at 70.5 %.

Two scene families are not genres in Wikidata (a Turkish singer's genre is "pop music") and come
from where the artist is from (P495 country of origin, P27 citizenship) or from the language the
song's releases are written in (scripts/extract_mb_recordings.py), whichever says so: Turkey or
Turkish is turkish, Spain, Latin America, Spanish or Portuguese latin. Either alone misses songs
the other finds (scripts/measure_languages.py). World comes from genres alone: by country it would
make ABBA and Rammstein world music, and the old family's own world held Turkish arabesk through
"arab".

A song's families are the union of its credited artists', as the old catalog's were. Labels are
read in English, or in Wikidata's language-neutral "mul" where an item has none in English (punk
rock has none).

Run as a script, it fetches what the matched songs need (cached in data/raw/wikidata/, so a rerun
asks nothing twice) and measures the families against the catalog's: how many songs get any, and,
family by family, how often each side's call is the other's.

Usage: uv run python scripts/wikidata_genres.py
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from build_catalog import FAMILY_PATTERNS

from caracal.mbdata import FACTS

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
CACHE = DATA / "raw" / "wikidata" / "sparql.jsonl"
OUT = DATA / "probe" / "wikidata-genres"
WDQS = "https://query.wikidata.org/sparql"
UA = "Caracal/0.1 ( https://github.com/AtakanKeser/caracal )"
BATCH = 200
PACE_S = 1.0
MAX_DEPTH = 3

WIKIDATA_PATTERNS: dict[str, list[str]] = {
    "r&b / soul": [r"rhythm and blues"],
    "turkish": [r"anatolian", r"ottoman", r"t[uü]rk[uü]\b"],
    "world": [r"world music", r"ghazal", r"bhangra", r"\bra[iï]\b", r"bhajan", r"highlife", r"qawwali", r"soukous"],
    "latin": [r"mexican", r"norte[nñ]o", r"ranchera", r"tejano", r"brasil", r"sertanej"],
    "reggae": [r"rocksteady"],
    "electronic": [r"dance music", r"dance-pop", r"dance-punk"],
    "soundtrack": [r"film score", r"video game music", r"musical theat(?:re|er)", r"musical film", r"^musicals?$"],
    "classical": [r"concerto"],
}
# labels the patterns misread, by their lowercased English label
OVERRIDES: dict[str, frozenset[str]] = {
    "rhythm and blues": frozenset({"r&b / soul"}),  # not blues
    "urban contemporary": frozenset({"r&b / soul"}),
    "arabesque": frozenset({"turkish"}),  # Turkish arabesk, not Arab music
    "arabesque music": frozenset({"turkish"}),
    "arabesk": frozenset({"turkish"}),
    "garage rock": frozenset({"rock"}),  # not UK garage
    "trip hop": frozenset({"electronic"}),
    "hardcore hip-hop": frozenset({"hip hop"}),  # not hardcore punk
    "folk-pop": frozenset({"folk / acoustic", "pop"}),  # "folk-pop" holds "k-pop"
    "reggaeton": frozenset({"latin"}),  # holds "reggae"
}
# classes a genre's ancestors reach that are not genres: the walk up stops there
_NOT_GENRE = re.compile(
    r"^(?:song|music|genre|style|work|music genre|art genre|creative work)\b|musical (?:work|composition|form)|literary work"
)
TURKEY = "Q43"
SCENE_LANGUAGES = {"tur": "turkish", "ota": "turkish", "spa": "latin", "por": "latin"}  # ISO 639-3
LATIN = frozenset(
    "Q29 Q96 Q414 Q739 Q155 Q298 Q419 Q717 Q241 Q1183 Q786 Q77 Q733 Q750 Q736 Q774 Q783 Q792 Q811 Q800 Q804".split()
)  # Spain, Mexico, Argentina, Colombia, Brazil, Chile, Peru, Venezuela, Cuba, Puerto Rico, Dominican Republic,
# Uruguay, Paraguay, Bolivia, Ecuador, Guatemala, Honduras, El Salvador, Nicaragua, Costa Rica, Panama
# FAMILY_PATTERNS entries Wikidata's wording misreads, each replaced by narrower WIKIDATA_PATTERNS:
# "musical" names soundtracks in Spotify's genres and half of Wikidata's classes ("musical technique"
# put rapping in soundtrack), and "dance" names dance music there and every dance here (forró and
# mambo reached electronic through "Brazilian dance" and "Latin dance")
DROPPED = {"soundtrack": {r"musical"}, "electronic": {r"\bdance\b"}}
_PATTERNS = {
    fam: re.compile(
        "|".join([x for x in FAMILY_PATTERNS.get(fam, []) if x not in DROPPED.get(fam, set())] + WIKIDATA_PATTERNS.get(fam, []))
    )
    for fam in dict.fromkeys([*FAMILY_PATTERNS, *WIKIDATA_PATTERNS])
}


def _plain(text: str) -> str:
    """Lowercased, accents dropped ("Forró" meets "forro"), other scripts kept."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c)).strip()


def label_families(label: str) -> frozenset[str]:
    """The families a genre's own label names (OVERRIDES first)."""
    text = _plain(label)
    if text in OVERRIDES:
        return OVERRIDES[text]
    return frozenset(fam for fam, rx in _PATTERNS.items() if rx.search(text))


@dataclass
class Graph:
    """The genres seen and what is known of each: its English label and its parents (P279)."""

    labels: dict[str, str] = field(default_factory=dict)
    parents: dict[str, list[str]] = field(default_factory=dict)

    def families(self, qid: str, max_depth: int = MAX_DEPTH) -> tuple[frozenset[str], int]:
        """(the genre's families, how many steps up they were found; -1 when none)."""
        level, seen = [qid], {qid}
        for depth in range(max_depth + 1):
            found = frozenset().union(*(label_families(self.labels.get(q, "")) for q in level))
            if found:
                return found, depth
            up = [p for q in level for p in self.parents.get(q, []) if p not in seen]
            seen.update(up)
            level = [p for p in up if not _NOT_GENRE.search(self.labels.get(p, "").lower())]
            if not level:
                break
        return frozenset(), -1


class Sparql:
    """POSTs queries to the Wikidata Query Service, one a second, and keeps every answer."""

    def __init__(self, path: Path = CACHE):
        self.path = path
        self.cache: dict[str, dict] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    e = json.loads(line)
                    self.cache[e["key"]] = e["body"]
        self.http = httpx.Client(  # IPv4 only: new connections that tried IPv6 first hung for a minute
            timeout=httpx.Timeout(90.0, connect=10.0),
            transport=httpx.HTTPTransport(local_address="0.0.0.0", retries=2),
            headers={"User-Agent": UA, "Accept": "application/sparql-results+json"},
        )
        self.last = 0.0

    def select(self, query: str) -> list[dict]:
        key = hashlib.sha256(query.encode()).hexdigest()
        if key not in self.cache:
            body = None
            for attempt in range(6):
                time.sleep(max(0.0, PACE_S - (time.time() - self.last)))
                self.last = time.time()
                try:
                    r = self.http.post(WDQS, data={"query": query})
                except httpx.HTTPError:
                    time.sleep(5 * (attempt + 1))
                    continue
                if r.status_code in (429, 500, 502, 503, 504):
                    time.sleep(float(r.headers.get("Retry-After", 0) or 0) or 10 * (attempt + 1))
                    continue
                r.raise_for_status()
                body = r.json()
                break
            if body is None:
                raise RuntimeError("the Wikidata Query Service did not answer")
            self.cache[key] = body
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as fh:
                fh.write(json.dumps({"key": key, "body": body}) + "\n")
        return self.cache[key]["results"]["bindings"]


def _qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


@dataclass
class Artist:
    genres: set[str] = field(default_factory=set)  # P136
    countries: set[str] = field(default_factory=set)  # P495 and P27


def artists(sparql: Sparql, mbids: Iterable[str]) -> dict[str, Artist]:
    """Per MusicBrainz artist with a Wikidata item, its genres and countries (QIDs, maybe none)."""
    mbids = sorted(set(mbids))
    out: dict[str, Artist] = {}
    for i in range(0, len(mbids), BATCH):
        values = " ".join(f'"{m}"' for m in mbids[i : i + BATCH])
        rows = sparql.select(
            "SELECT ?mbid ?genre ?country WHERE { VALUES ?mbid { " + values + " } ?artist wdt:P434 ?mbid . "
            "OPTIONAL { ?artist wdt:P136 ?genre } OPTIONAL { { ?artist wdt:P495 ?country } UNION { ?artist wdt:P27 ?country } } }"
        )
        for b in rows:
            got = out.setdefault(b["mbid"]["value"], Artist())
            if "genre" in b:
                got.genres.add(_qid(b["genre"]["value"]))
            if "country" in b:
                got.countries.add(_qid(b["country"]["value"]))
    return out


def scene(countries: set[str]) -> frozenset[str]:
    """The scene families an artist's countries make: turkish for Turkey, latin for Spain and Latin
    America."""
    out = set()
    if TURKEY in countries:
        out.add("turkish")
    if countries & LATIN:
        out.add("latin")
    return frozenset(out)


KEEP = {
    "half": lambda n, top: n * 2 >= top,  # the rule
    "every": lambda n, top: True,  # what the rule was measured against
    "top": lambda n, top: n == top,
}


def artist_families(artist: Artist, graph: Graph, keep: str = "half", scenes: bool = True) -> frozenset[str]:
    """The families an artist's genres name at least half as often as its most named one, and its
    scene (`keep` and `scenes` are there to measure the rule against others)."""
    named = Counter(f for q in artist.genres for f in graph.families(q)[0])
    top = max(named.values(), default=0)
    kept = frozenset(f for f, n in named.items() if KEEP[keep](n, top))
    return kept | scene(artist.countries) if scenes else kept


def genre_graph(sparql: Sparql, qids: Iterable[str], max_depth: int = MAX_DEPTH) -> Graph:
    """Labels and parents of these genres and of their ancestors, max_depth steps up."""
    graph, frontier = Graph(), sorted(set(qids))
    for _ in range(max_depth + 1):
        if not frontier:
            break
        for i in range(0, len(frontier), BATCH):
            values = " ".join(f"wd:{q}" for q in frontier[i : i + BATCH])
            rows = sparql.select(
                "SELECT ?genre ?label ?parent WHERE { VALUES ?genre { " + values + " } "
                'OPTIONAL { ?genre rdfs:label ?label FILTER(LANG(?label) IN ("en", "mul")) } '
                "OPTIONAL { ?genre wdt:P279 ?parent } }"
            )
            for b in rows:
                q = _qid(b["genre"]["value"])
                graph.parents.setdefault(q, [])
                if "label" in b and (b["label"].get("xml:lang") == "en" or q not in graph.labels):
                    graph.labels[q] = b["label"]["value"]
                if "parent" in b and _qid(b["parent"]["value"]) not in graph.parents[q]:
                    graph.parents[q].append(_qid(b["parent"]["value"]))
        frontier = sorted({p for q in frontier for p in graph.parents.get(q, [])} - graph.parents.keys())
    return graph


def song_families(
    credited: Iterable[str], known: Mapping[str, Artist], graph: Graph, language: str = "", **how
) -> frozenset[str]:
    """The union of the song's credited artists' families, and the scene its release language makes."""
    found = frozenset().union(*(artist_families(known[a], graph, **how) for a in credited if a in known))
    scene_of_language = SCENE_LANGUAGES.get(language) if how.get("scenes", True) else None
    return found | {scene_of_language} if scene_of_language else found


# ----------------------------------------------------------------------------- the measurement


def pct(x: float) -> str:
    return f"{100 * x:.1f}%" if x == x else "—"


def agreement(rows: pd.DataFrame, families: list[str], col: str) -> list[str]:
    """Per family, how often the column's call is the catalog's and the catalog's is the column's."""
    both = rows[rows[col].map(bool) & rows["ours"].map(bool)]
    out = []
    for fam in families:
        w = both[col].map(lambda x, f=fam: f in x)
        o = both["ours"].map(lambda x, f=fam: f in x)
        hit = int((w & o).sum())
        out.append(
            f"| {fam} | {int(w.sum())} | {int(o.sum())} | {hit} | {pct(hit / w.sum() if w.sum() else np.nan)} "
            f"| {pct(hit / o.sum() if o.sum() else np.nan)} |"
        )
    return out


def discogs_referee(rows: pd.DataFrame, families: list[str], cols: dict[str, str]) -> list[str]:
    """How often Discogs' genres for the same release hold each source's calls, where the probe found a
    Discogs master: a coarse referee (fifteen genres; Rock holds metal, punk and indie) that is
    neither Spotify nor Wikidata. Scenes are left out: Discogs files them under Folk, World, & Country."""
    from probe_open_sources import DISCOGS_FAMILIES

    holds = {f: {g for g, fs in DISCOGS_FAMILIES.items() if f in fs} for f in families}
    judged = [f for f in families if holds[f] and f not in ("turkish", "latin", "world")]
    out = [
        "| families from | calls | Discogs agrees | " + " | ".join(judged) + " |",
        "|---|---:|---:|" + "---:|" * len(judged),
    ]
    for label, col in cols.items():
        calls, hits = Counter(), Counter()
        for got, d in zip(rows[col], rows["discogs"], strict=True):
            for f in got:
                if f in judged:
                    calls[f] += 1
                    hits[f] += bool(holds[f] & d)
        n = sum(calls.values())
        out.append(
            f"| {label} | {n} | {pct(sum(hits.values()) / n if n else np.nan)} | "
            + " | ".join(pct(hits[f] / calls[f]) if calls[f] else "—" for f in judged)
            + " |"
        )
    return out


def main() -> int:
    families = json.loads((DATA / "catalog_meta.json").read_text())["families"]
    m = pd.read_csv(DATA / "probe" / "matching" / "matches.csv").fillna("")
    m = m[m["certain"]].copy()
    m["credited"] = m["artist_mbids"].str.split()
    m["recording"] = m["representative"].where(m["representative"] != "", m["recording_mbid"])
    lang = pq.read_table(
        FACTS, columns=["recording_mbid", "language"], filters=[("recording_mbid", "in", sorted(set(m["recording"])))]
    ).to_pandas()
    m["language"] = m["recording"].map(lang.set_index("recording_mbid")["language"]).fillna("")
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "family_bits"]).set_index("id")["family_bits"]
    sample = pd.read_csv(DATA / "probe" / "open-sources" / "sample.csv").set_index("id")
    probe = pd.read_csv(DATA / "probe" / "open-sources" / "results.csv").fillna("")
    discogs = {r.id: {g for g in str(r.discogs_genres).split("|") if g} for r in probe.itertuples() if r.discogs_genres}

    sparql = Sparql()
    credited = {a for xs in m["credited"] for a in xs}
    print(f"{len(m):,} certain matches, {len(credited):,} credited artists; asking Wikidata", flush=True)
    known = artists(sparql, credited)
    used = {q for a in known.values() for q in a.genres}
    print(
        f"{len(known):,} artists have an item, {sum(bool(a.genres) for a in known.values()):,} a genre, "
        f"{sum(bool(a.countries) for a in known.values()):,} a country; {len(used):,} genres; reading the genre graph",
        flush=True,
    )
    graph = genre_graph(sparql, used)

    variants = {
        "wd": {},
        "every": {"keep": "every"},
        "top": {"keep": "top"},
        "no_scene": {"scenes": False},
    }
    rows = []
    for r in m.itertuples():
        row = {
            "track_id": r.track_id,
            "ours": {families[i] for i in range(len(families)) if (int(cat.get(r.track_id, 0)) >> i) & 1},
            "item": any(a in known for a in r.credited),
            "discogs": discogs.get(r.track_id, set()),
        }
        row |= {col: set(song_families(r.credited, known, graph, r.language, **how)) for col, how in variants.items()}
        rows.append(row)
    s = pd.DataFrame(rows)
    s["stratum"] = s["track_id"].map(sample["stratum"])
    s["shared"] = [bool(w & o) for w, o in zip(s["wd"], s["ours"], strict=True)]
    has_wd, has_ours = s["wd"].map(bool), s["ours"].map(bool)
    both = s[has_wd & has_ours]
    lines = [
        "## Coverage, certain matches",
        "",
        f"songs {len(s):,}: an artist with a Wikidata item {pct(s['item'].mean())}, a family from Wikidata "
        f"{pct(has_wd.mean())}, a family in the catalog {pct(has_ours.mean())}; where both have one "
        f"({len(both):,}), they share one {pct(both['shared'].mean())}",
        "",
        "## Judged by Discogs",
        "",
        f"songs with a Discogs master: {int(s['discogs'].map(bool).sum()):,}",
        "",
        *discogs_referee(
            s[s["discogs"].map(bool)],
            families,
            {
                "the catalog (Spotify genres)": "ours",
                "Wikidata, every genre": "every",
                "Wikidata, the rule": "wd",
                "Wikidata, top family only": "top",
            },
        ),
    ]
    head = (
        "| family | Wikidata says | catalog says | both | Wikidata's call in the catalog | catalog's call in Wikidata |\n"
        "|---|---:|---:|---:|---:|---:|"
    )
    lines += ["", "## Against the catalog, family by family", "", head, *agreement(s, families, "wd")]
    lines += ["", "Scenes from genres alone, without countries or languages:", "", head]
    lines += [x for x in agreement(s, families, "no_scene") if x.split(" | ")[0][2:] in ("turkish", "latin", "world")]

    st = s.dropna(subset=["stratum"])
    lines += [
        "",
        "## By stratum (sample, certain matches)",
        "",
        "| stratum | n | a family from Wikidata | shares one with the catalog |",
        "|---|---:|---:|---:|",
    ]
    for name, g in [("ALL", st), *st.groupby("stratum")]:
        b = g[g["wd"].map(bool) & g["ours"].map(bool)]
        lines.append(f"| {name} | {len(g)} | {pct(g['wd'].map(bool).mean())} | {pct(b['shared'].mean() if len(b) else np.nan)} |")

    counts = Counter(q for a in known.values() for q in a.genres)
    lines += [
        "",
        "## The most common genres and where they land",
        "",
        "| genre | artists | families | steps up |",
        "|---|---:|---|---:|",
    ]
    for q, n in counts.most_common(80):
        fams, depth = graph.families(q)
        lines.append(f"| {graph.labels.get(q, q)} | {n} | {', '.join(sorted(fams)) or '—'} | {depth if depth >= 0 else '—'} |")
    unmapped = [(q, n) for q, n in counts.most_common() if not graph.families(q)[0]]
    lines += [
        "",
        f"genres with no family: {len(unmapped):,} of {len(counts):,}, carried by "
        f"{sum(n for _, n in unmapped):,} of {sum(counts.values()):,} artist-genre pairs; the most common:",
    ]
    lines += [f"- {graph.labels.get(q, q)} ({n})" for q, n in unmapped[:25]]
    deep = [(q, n) for q, n in counts.most_common() if graph.families(q)[1] > 0]
    lines += ["", f"genres placed through an ancestor: {len(deep):,}; the most common:"]
    lines += [f"- {graph.labels.get(q, q)} ({n}) → {', '.join(sorted(graph.families(q)[0]))}" for q, n in deep[:25]]

    OUT.mkdir(parents=True, exist_ok=True)
    out = s.copy()
    for col in ("ours", "discogs", *variants):
        out[col] = out[col].map(lambda x: "|".join(sorted(x)))
    out.to_csv(OUT / "songs.csv", index=False)
    text = "\n".join(lines)
    (OUT / "report.md").write_text(text + "\n")
    print("\n" + text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
