"""What do the open sources know about our songs? A coverage probe before the catalog is rebuilt.

The catalog is to be re-sourced from MusicBrainz, Discogs, Wikidata and ListenBrainz (docs/roadmap.md),
because what it carries now is Spotify-derived. Before building on that, this measures what each
source can actually say about the songs we have, on the same stratified sample the ListenBrainz probe
used (seed 7: twenty genre families from the known slice, 2022 and later, 1990-2010, four regions,
the long tail, and songs with the nine dataset features):

  MusicBrainz  the recording's first release date, and the language of the work it performs
  Discogs      genres and styles of the master release (reached through MusicBrainz's link to it)
  Wikidata     the artist's genres and country

Matching goes through the MusicBrainz canonical dump's combined_lookup, which is unidecode(artist +
title), lowercased, alphanumerics only; NFKD is not the same rule (Turkish dotless i, CJK) and the
first probe undercounted those strata because of it. MusicBrainz genre *tags* are not read: they are
supplementary data under a non-commercial licence, and nothing built for this product may lean on them.

Every response is cached (data/probe/open-sources/cache.jsonl), so a run that stops picks up where it
left off. The requests are paced to each service's published limit: MusicBrainz one a second, Discogs
25 a minute without a key, Wikidata a batched query at a time.

Usage (with data/raw/musicbrainz/canonical_musicbrainz_data.csv in place):
  uv run --with Unidecode python scripts/probe_open_sources.py
"""

from __future__ import annotations

import csv
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from caracal.youtube import clean_name  # "Heavy Metal Thunder - 2009 Remastered Version" -> the song

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
MB_CSV = DATA / "raw" / "musicbrainz" / "canonical_musicbrainz_data.csv"
OUT = DATA / "probe" / "open-sources"
UA = "Caracal/0.1 ( https://github.com/AtakanKeser/caracal )"
PACE = {"musicbrainz.org": 1.05, "api.discogs.com": 2.5, "query.wikidata.org": 1.0}
MB = "https://musicbrainz.org/ws/2"
SKIP_SECONDARY = {"Compilation", "Live", "DJ-mix", "Mixtape/Street", "Remix"}

# Discogs' fifteen genres onto our twenty families, deliberately wide: this only asks whether the two
# disagree outright, not whether they agree in detail.
DISCOGS_FAMILIES = {
    "Rock": {"rock", "metal", "punk", "indie / alternative"},
    "Electronic": {"electronic", "chill / lo-fi"},
    "Pop": {"pop"},
    "Hip Hop": {"hip hop"},
    "Jazz": {"jazz"},
    "Funk / Soul": {"r&b / soul", "funk / disco"},
    "Classical": {"classical"},
    "Reggae": {"reggae"},
    "Latin": {"latin"},
    "Blues": {"blues"},
    "Folk, World, & Country": {"folk / acoustic", "world", "country", "turkish"},
    "Stage & Screen": {"soundtrack"},
}
REGION_LANGS = {"turkish": {"tur"}, "latin": {"spa", "por"}, "japanese": {"jpn"}, "german": {"deu"}}


def key(artist: str, title: str) -> str:
    try:
        from unidecode import unidecode
    except ImportError:
        sys.exit("needs unidecode: uv run --with Unidecode python scripts/probe_open_sources.py")
    return "".join(c for c in unidecode(f"{artist}{title}").lower() if c.isalnum())


# ----------------------------------------------------------------------------- sample and match


def sample() -> pd.DataFrame:
    """The ListenBrainz probe's stratified sample, rebuilt from the same seed."""
    path = OUT / "sample.csv"
    if path.exists():
        return pd.read_csv(path)
    families = json.loads((DATA / "catalog_meta.json").read_text())["families"]
    cols = ["id", "name", "primary_artist", "year", "popularity", "pop_known", "region", "family_bits", "has_features"]
    c = pd.read_parquet(DATA / "catalog.parquet", columns=cols)
    bits = c["family_bits"].to_numpy(dtype="int64")
    rng = np.random.default_rng(7)
    parts = []

    def take(mask, n, stratum):
        idx = np.flatnonzero(mask)
        if len(idx):
            chosen = rng.choice(idx, size=min(n, len(idx)), replace=False)
            d = c.iloc[chosen][["id", "name", "primary_artist", "year", "region"]].copy()
            d["stratum"] = stratum
            parts.append(d)

    for i, f in enumerate(families):
        take(((bits >> i) & 1).astype(bool) & c["pop_known"].to_numpy(dtype=bool), 60, f"family:{f}")
    year = c["year"].to_numpy()
    take(year >= 2022, 150, "era:2022+")
    take((year >= 1990) & (year <= 2010), 150, "era:1990-2010")
    region = c["region"].fillna("").to_numpy()
    for r in ("turkish", "latin", "japanese", "german"):
        take(region == r, 80, f"region:{r}")
    take((c["popularity"].to_numpy() <= 0) & (bits == 0), 150, "longtail")
    take(c["has_features"].to_numpy(dtype=bool), 200, "features")  # was mislabelled "has_clap" in the first probe
    s = pd.concat(parts).drop_duplicates("id").reset_index(drop=True)
    OUT.mkdir(parents=True, exist_ok=True)
    s.to_csv(path, index=False)
    return s


def match(s: pd.DataFrame) -> pd.DataFrame:
    """Each sampled song's canonical recording, by combined_lookup, lowest score winning."""
    path = OUT / "match-clean-name.csv"  # the first run matched raw titles: 59.6 % against 62.3 %
    if path.exists():
        return pd.read_csv(path).fillna("")
    if not MB_CSV.exists():
        sys.exit(f"missing {MB_CSV}: download the MusicBrainz canonical dump first")
    want = defaultdict(list)
    for i, r in s.iterrows():
        want[key(str(r["primary_artist"]), clean_name(str(r["name"])))].append(i)
    best: dict[str, tuple] = {}
    csv.field_size_limit(10**9)
    t0 = time.time()
    with MB_CSV.open(newline="", encoding="utf-8", errors="replace") as fh:
        rd = csv.reader(fh)
        ci = {c: i for i, c in enumerate(next(rd))}
        for n, row in enumerate(rd):
            if n and n % 10_000_000 == 0:
                print(f"  {n:,} rows, {time.time() - t0:.0f}s, matched {len(best):,}", flush=True)
            k = row[ci["combined_lookup"]]
            if k in want:
                try:
                    score = int(row[ci["score"]])
                except ValueError:
                    continue
                if k not in best or score < best[k][0]:
                    artists = " ".join(re.split(r"[,\s]+", row[ci["artist_mbids"]].strip()))
                    best[k] = (score, row[ci["recording_mbid"]], artists, row[ci["release_mbid"]])
    rows = []
    for _, r in s.iterrows():
        b = best.get(key(str(r["primary_artist"]), clean_name(str(r["name"]))))
        rec, artists, release = (b[1], b[2], b[3]) if b else ("", "", "")
        rows.append({"id": r["id"], "rec_mbid": rec, "artist_mbids": artists, "release_mbid": release})
    m = pd.DataFrame(rows)
    m.to_csv(path, index=False)
    print(f"match: {int((m['rec_mbid'] != '').sum()):,} of {len(m):,} in {time.time() - t0:.0f}s", flush=True)
    return m


# ----------------------------------------------------------------------------- cached, paced requests


class Fetcher:
    def __init__(self) -> None:
        self.path = OUT / "cache.jsonl"
        self.cache: dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                if line.strip():
                    e = json.loads(line)
                    self.cache[e["url"]] = e
        self.http = httpx.Client(timeout=40.0, headers={"User-Agent": UA}, follow_redirects=True)
        self.last: dict[str, float] = defaultdict(float)

    def get(self, url: str, params: dict | None = None, accept: str = "application/json") -> dict | None:
        full = str(httpx.URL(url, params=params)) if params else url
        if full in self.cache:
            return self.cache[full]["body"]
        host = httpx.URL(full).host
        for attempt in range(6):
            wait = PACE.get(host, 1.0) - (time.time() - self.last[host])
            if wait > 0:
                time.sleep(wait)
            self.last[host] = time.time()
            try:
                r = self.http.get(full, headers={"Accept": accept})
            except httpx.HTTPError:
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code in (429, 503):
                time.sleep(float(r.headers.get("Retry-After", 0) or 0) or 5 * (attempt + 1))
                continue
            body = r.json() if r.status_code == 200 else None
            self.cache[full] = {"url": full, "status": r.status_code, "body": body}
            with self.path.open("a") as fh:
                fh.write(json.dumps(self.cache[full]) + "\n")
            return body
        return None  # not cached: a later run asks again


def pick_release_group(rec: dict) -> str | None:
    """The earliest studio release group carrying the recording: an album, single or EP that is not a
    compilation or a live record, whose Discogs master is the song's home."""
    groups = {}
    for rel in rec.get("releases") or []:
        rg = rel.get("release-group") or {}
        if not rg.get("id") or set(rg.get("secondary-types") or []) & SKIP_SECONDARY:
            continue
        if rg.get("primary-type") in ("Album", "Single", "EP"):
            groups[rg["id"]] = rg.get("first-release-date") or "9999"
    return min(groups, key=groups.get) if groups else None


def wikidata(f: Fetcher, mbids: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {m: {"genres": set(), "countries": set()} for m in mbids}
    for i in range(0, len(mbids), 100):
        values = " ".join(f'"{m}"' for m in mbids[i : i + 100])
        q = (
            "SELECT ?mbid ?genreLabel ?countryLabel WHERE { VALUES ?mbid { " + values + " } ?a wdt:P434 ?mbid . "
            "OPTIONAL { ?a wdt:P136 ?genre } OPTIONAL { { ?a wdt:P495 ?country } UNION { ?a wdt:P27 ?country } } "
            'SERVICE wikibase:label { bd:serviceParam wikibase:language "en". } }'
        )
        body = f.get("https://query.wikidata.org/sparql", {"query": q, "format": "json"}, "application/sparql-results+json")
        for b in (body or {}).get("results", {}).get("bindings", []):
            m = b["mbid"]["value"]
            if "genreLabel" in b:
                out[m]["genres"].add(b["genreLabel"]["value"])
            if "countryLabel" in b:
                out[m]["countries"].add(b["countryLabel"]["value"])
    return out


# ----------------------------------------------------------------------------- the run


def main() -> int:
    s = sample()
    m = match(s)
    df = s.merge(m, on="id", how="left").fillna({"rec_mbid": "", "artist_mbids": "", "release_mbid": ""})
    f = Fetcher()
    todo = df[df["rec_mbid"] != ""]
    print(f"sample {len(df):,}, matched {len(todo):,}; MusicBrainz lookups: about {2 * len(todo) / 60:.0f} min", flush=True)

    rec_info: dict[str, dict] = {}
    for n, mbid in enumerate(todo["rec_mbid"].unique()):
        rec = f.get(f"{MB}/recording/{mbid}", {"inc": "releases+release-groups+work-rels", "fmt": "json"}) or {}
        langs = set()
        for rel in rec.get("relations") or []:
            work = rel.get("work") or {}
            langs |= set(work.get("languages") or ([work["language"]] if work.get("language") else []))
        # The release's own language field (the language its titles are written in) is filled far more
        # often than the work's: 94 % of matched songs against 37 % on the first run, 92 % of the Turkish
        # region against 4 %. It says what the tracklist is written in, not what is sung — close, not same.
        rel_langs: dict[str, int] = defaultdict(int)
        for release in rec.get("releases") or []:
            lang = (release.get("text-representation") or {}).get("language")
            if lang and lang not in ("mul", "zxx"):
                rel_langs[lang] += 1
        rg = pick_release_group(rec)
        master = None
        if rg:
            g = f.get(f"{MB}/release-group/{rg}", {"inc": "url-rels", "fmt": "json"}) or {}
            for rel in g.get("relations") or []:
                hit = re.search(r"discogs\.com/master/(\d+)", (rel.get("url") or {}).get("resource", ""))
                if hit:
                    master = hit.group(1)
                    break
        rec_info[mbid] = {
            "date": rec.get("first-release-date") or "",
            "langs": sorted(langs),
            "rel_lang": max(rel_langs, key=rel_langs.get) if rel_langs else "",
            "master": master,
        }
        if n % 100 == 0:
            print(f"  musicbrainz {n:,}/{todo['rec_mbid'].nunique():,}", flush=True)

    masters = sorted({i["master"] for i in rec_info.values() if i["master"]})
    print(f"Discogs masters to read: {len(masters):,} (about {len(masters) * 2.5 / 60:.0f} min uncached)", flush=True)
    discogs: dict[str, dict] = {}
    for n, mid in enumerate(masters):
        body = f.get(f"https://api.discogs.com/masters/{mid}") or {}
        discogs[mid] = {"genres": body.get("genres") or [], "styles": body.get("styles") or [], "year": body.get("year")}
        if n % 100 == 0:
            print(f"  discogs {n:,}/{len(masters):,}", flush=True)

    artists = sorted({a for v in todo["artist_mbids"] for a in str(v).split() if a})
    print(f"Wikidata: {len(artists):,} artists", flush=True)
    wd = wikidata(f, artists)

    families = json.loads((DATA / "catalog_meta.json").read_text())["families"]
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "family_bits"]).set_index("id")["family_bits"]
    rows = []
    for _, r in df.iterrows():
        info = rec_info.get(r["rec_mbid"], {})
        d = discogs.get(info.get("master") or "", {})
        arts = [a for a in str(r["artist_mbids"]).split() if a]
        wd_genres = set().union(*(wd.get(a, {}).get("genres", set()) for a in arts)) if arts else set()
        wd_countries = set().union(*(wd.get(a, {}).get("countries", set()) for a in arts)) if arts else set()
        ours = {families[i] for i in range(len(families)) if (int(cat.get(r["id"], 0)) >> i) & 1}
        mapped = set().union(*(DISCOGS_FAMILIES.get(g, set()) for g in d.get("genres", []))) if d.get("genres") else set()
        date = info.get("date", "")
        rows.append(
            {
                "id": r["id"],
                "stratum": r["stratum"],
                "region": r["region"] if isinstance(r["region"], str) else "",
                "catalog_year": int(r["year"]) if r["year"] and r["year"] > 0 else None,
                "matched": bool(r["rec_mbid"]),
                "mb_year": int(date[:4]) if date[:4].isdigit() else None,
                "langs": " ".join(info.get("langs", [])),
                "rel_lang": info.get("rel_lang", ""),
                "discogs_master": info.get("master") or "",
                "discogs_genres": "|".join(d.get("genres", [])),
                "discogs_styles": "|".join(d.get("styles", [])),
                "wd_genres": "|".join(sorted(wd_genres)),
                "wd_countries": "|".join(sorted(wd_countries)),
                "ours": "|".join(sorted(ours)),
                "discogs_agrees": (bool(mapped & ours) if mapped and ours else None),
            }
        )
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "results.csv", index=False)
    report(res)
    return 0


def report(res: pd.DataFrame) -> None:
    def pct(x: float) -> str:
        return f"{100 * x:.0f}%" if x == x else "—"  # NaN-safe

    def rate(mask: pd.Series) -> float:
        return float(mask.mean()) if len(mask) else float("nan")

    def genre(g: pd.DataFrame) -> pd.Series:
        return (g["discogs_genres"] != "") | (g["wd_genres"] != "")

    lines = [
        "| stratum | n | matched | date | tracklist language | work language | Discogs genre | Wikidata genre"
        " | any genre | country | Discogs agrees | year agrees |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    groups = [("ALL (stratified, not catalog-weighted)", res), *res.groupby("stratum")]
    for name, g in groups:
        mt = g[g["matched"]]
        both = mt.dropna(subset=["catalog_year", "mb_year"])
        cells = [
            rate(g["matched"]),
            rate(mt["mb_year"].notna()),
            rate(mt["rel_lang"] != ""),
            rate(mt["langs"] != ""),
            rate(mt["discogs_genres"] != ""),
            rate(mt["wd_genres"] != ""),
            rate(genre(mt)),
            rate(mt["wd_countries"] != ""),
            rate(mt["discogs_agrees"].dropna().astype(bool)),
            rate((both["catalog_year"] - both["mb_year"]).abs() <= 1),
        ]
        lines.append(f"| {name} | {len(g)} | " + " | ".join(pct(c) for c in cells) + " |")
    mt = res[res["matched"]]
    lines += [
        "",
        "Coverage columns are shares of the *matched* songs; 'matched' is the share of the sample.",
        f"End to end, of the whole sample: a date {pct(rate(res['mb_year'].notna()))}, a tracklist language"
        f" {pct(rate(res['rel_lang'] != ''))}, a genre {pct(rate(genre(res)))}.",
    ]
    both = mt.dropna(subset=["catalog_year", "mb_year"])
    off = both[(both["catalog_year"] - both["mb_year"]).abs() > 1]
    if len(off):
        lines.append(
            f"Where the years disagree ({len(off)} songs), MusicBrainz's is the earlier one"
            f" {pct(rate(off['mb_year'] < off['catalog_year']))} of the time and the later one otherwise:"
            " earlier is usually the catalog carrying a reissue date, later the match landing on a later"
            " recording of the same title (docs/evals.md, 2026-09-18)."
        )
    for region, langs in REGION_LANGS.items():
        g = mt[mt["stratum"] == f"region:{region}"]
        for column, what in (("rel_lang", "tracklist"), ("langs", "work")):
            tagged = g[g[column] != ""]
            if len(tagged):
                hit = rate(tagged[column].apply(lambda s, want=langs: bool(set(s.split()) & want)))
                lines.append(
                    f"- region:{region}: {len(tagged)} of {len(g)} matched songs carry a {what} language;"
                    f" {pct(hit)} of those are {'/'.join(sorted(langs))}"
                )
    text = "\n".join(lines)
    (OUT / "report.md").write_text(text + "\n")
    print("\n" + text, flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
