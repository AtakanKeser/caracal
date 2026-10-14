"""How well MusicBrainz's release languages cover our songs, and what they do for the Turkish scene.

The language most of a recording's releases give for their tracklist (scripts/extract_mb_recordings.py)
is what its titles are written in: near what is sung, not the same. Measured on the songs the
matcher found with certainty (data/probe/matching/matches.csv), for the recording that stands for
each song's version:

  coverage   how many songs get a language, and how many of their releases agree on it
  regions    what the open-sources sample's region tags (Turkish, Latin, German, Japanese) get
  cards      where a model's card named the lyrics' language (the catalog's language column), how
             often the release language is the same one
  scene      the turkish and latin families from the artist's country (Wikidata, scripts/wikidata_genres.py),
             from the language, from either and from both, each against the catalog's own

Writes data/probe/languages/report.md and songs.csv (gitignored).

Usage: uv run python scripts/measure_languages.py
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from wikidata_genres import LATIN, TURKEY, Sparql, artists

from caracal.mbdata import FACTS

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "probe" / "languages"
REGION_LANGS = {"turkish": "tur ota", "latin": "spa por", "german": "deu", "japanese": "jpn"}
TURKISH = {"tur", "ota"}  # Ottoman Turkish is how some releases of Turkish art music say it


def pct(x: float) -> str:
    return f"{100 * x:.1f}%" if x == x else "—"


def main() -> int:
    families = json.loads((DATA / "catalog_meta.json").read_text())["families"]
    names = {code: v["name"] for code, v in json.loads(FACTS.with_suffix(".json").read_text())["languages"].items()}
    m = pd.read_csv(DATA / "probe" / "matching" / "matches.csv").fillna("")
    m = m[m["certain"]].copy()
    m["recording"] = m["representative"].where(m["representative"] != "", m["recording_mbid"])
    facts = pq.read_table(
        FACTS,
        columns=["recording_mbid", "language", "language_share"],
        filters=[("recording_mbid", "in", sorted(set(m["recording"])))],
    ).to_pandas()
    m = m.merge(facts, left_on="recording", right_on="recording_mbid", how="left", suffixes=("", "_f"))
    m["language"] = m["language"].fillna("")
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "language", "family_bits"]).set_index("id")
    m["card"] = m["track_id"].map(cat["language"]).fillna("")
    bits = m["track_id"].map(cat["family_bits"]).fillna(0).astype(int)
    m["ours_any"] = bits > 0
    m["ours_turkish"] = bits.map(lambda b: bool((b >> families.index("turkish")) & 1))
    sample = pd.read_csv(DATA / "probe" / "open-sources" / "sample.csv").set_index("id")
    m["stratum"] = m["track_id"].map(sample["stratum"])
    m["region"] = m["track_id"].map(sample["region"]).fillna("")

    said = m["language"] != ""
    share = m.loc[said, "language_share"]
    lines = [
        "## Coverage, certain matches",
        "",
        f"songs {len(m):,}: a release language {pct(said.mean())}; of those, all their releases with a language agree "
        f"{pct((share == 100).mean())}, at least four in five {pct((share >= 80).mean())}",
        "",
        "most common: "
        + ", ".join(f"{names.get(c, c)} {pct(n / said.sum())}" for c, n in Counter(m.loc[said, "language"]).most_common(10)),
    ]

    lines += [
        "",
        "## Sample regions (certain matches)",
        "",
        "| region | songs | a language | the region's own |",
        "|---|---:|---:|---:|",
    ]
    for region, codes in REGION_LANGS.items():
        g = m[m["stratum"] == f"region:{region}"]
        if len(g):
            g_said = g[g["language"] != ""]
            own = g_said["language"].isin(codes.split()).mean() if len(g_said) else np.nan
            lines.append(f"| {region} | {len(g)} | {pct((g['language'] != '').mean())} | {pct(own)} |")

    cards = m[said & ~m["card"].isin(["", "Instrumental", "Unknown"])]
    same = cards["language"].map(lambda c: names.get(c, c).lower()) == cards["card"].str.lower()
    lines += [
        "",
        "## Against the cards' lyric languages",
        "",
        f"songs with both: {len(cards):,}; the same language {pct(same.mean())}",
        "",
        "| card says | songs | release says the same | release says instead |",
        "|---|---:|---:|---|",
    ]
    for card, g in cards.groupby("card"):
        if len(g) < 15:
            continue
        hit = g["language"].map(lambda c: names.get(c, c).lower()) == card.lower()
        other = Counter(names.get(c, c) for c in g.loc[~hit, "language"]).most_common(3)
        lines.append(f"| {card} | {len(g)} | {pct(hit.mean())} | {', '.join(f'{k} {n}' for k, n in other)} |")

    known = artists(Sparql(), {a for xs in m["artist_mbids"].str.split() for a in xs})
    credited = m["artist_mbids"].str.split()
    m = m.assign(bits=m["track_id"].map(cat["family_bits"]).fillna(0).astype(int))
    with_family = m[m["bits"] > 0]
    lines += ["", f"## Scene families against the catalog's (the {len(with_family):,} songs with a family there)"]
    for family, countries, languages in (("turkish", {TURKEY}, TURKISH), ("latin", LATIN, {"spa", "por"})):
        g = with_family
        ours = g["bits"].map(lambda b, f=family: bool((b >> families.index(f)) & 1))
        country = pd.Series(
            [any(known[a].countries & countries for a in xs if a in known) for xs in credited[g.index]], index=g.index
        )
        language = g["language"].isin(languages)
        lines += ["", f"### {family}", "", "| from | calls | in the catalog's | of the catalog's |", "|---|---:|---:|---:|"]
        for label, call in (
            ("the artist's country", country),
            ("the release language", language),
            ("either", country | language),
            ("both", country & language),
        ):
            hit = (call & ours).sum()
            lines.append(
                f"| {label} | {int(call.sum())} | {pct(hit / call.sum() if call.sum() else np.nan)} | {pct(hit / ours.sum())} |"
            )
        odd = g[country & ~language & (g["language"] != "")]
        lines.append(
            f"\nfrom there but not in its languages ({len(odd):,}): "
            + ", ".join(f"{names.get(c, c)} {n}" for c, n in Counter(odd["language"]).most_common(5))
        )

    OUT.mkdir(parents=True, exist_ok=True)
    m.drop(columns=["recording_mbid_f"], errors="ignore").to_csv(OUT / "songs.csv", index=False)
    text = "\n".join(lines)
    (OUT / "report.md").write_text(text + "\n")
    print(text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
