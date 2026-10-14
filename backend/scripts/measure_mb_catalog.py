"""The rebuilt catalog beside the one in use: what it holds, how full its fields are, how it leans.

Reads data/mb/catalog.parquet (scripts/build_mb_catalog.py) and data/catalog.parquet and reports:
field coverage; the shares of languages, regions, families and decades in each; the most listened
records, as a sanity check; and, for the open-sources sample's certain matches, how many of them
the new catalog holds, stratum by stratum.

Writes data/probe/mb-catalog/report.md.

Usage: uv run python scripts/measure_mb_catalog.py [--mb data/mb]
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = DATA / "probe" / "mb-catalog"


def pct(x: float) -> str:
    return f"{100 * x:.1f}%" if x == x else "—"


def family_shares(bits: pd.Series, families: list[str]) -> dict[str, float]:
    b = bits.to_numpy(dtype=np.int64)
    return {f: float(((b >> i) & 1).mean()) for i, f in enumerate(families)}


def side_by_side(title: str, new: dict[str, float], old: dict[str, float], top: int = 20) -> list[str]:
    keys = sorted(set(new) | set(old), key=lambda k: -max(new.get(k, 0), old.get(k, 0)))[:top]
    lines = ["", f"## {title}", "", "| | new | old |", "|---|---:|---:|"]
    lines += [f"| {k or '(none)'} | {pct(new.get(k, 0))} | {pct(old.get(k, 0))} |" for k in keys]
    return lines


def shares(values: pd.Series) -> dict[str, float]:
    return {str(k): v for k, v in values.value_counts(normalize=True).items()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mb", type=Path, default=DATA / "mb")
    args = ap.parse_args()
    families = json.loads((DATA / "catalog_meta.json").read_text())["families"]
    cols = ["id", "name", "primary_artist", "year", "language", "family_bits", "region", "duration_ms", "version", "listeners"]
    new = pd.read_parquet(args.mb / "catalog.parquet", columns=[*cols, "date_precision", "known", "pop_known"])
    old = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "year", "family_bits", "region", "language"])
    lines = [
        f"## Size and fields\n\nrecords {len(new):,} (old catalog {len(old):,})",
        "",
        "| field | new | old |",
        "|---|---:|---:|",
        f"| a year | {pct((new['year'] > 0).mean())} | {pct((old['year'] > 0).mean())} |",
        f"| a year to the day | {pct((new['date_precision'] == 'day').mean())} | — |",
        f"| a language | {pct((new['language'] != '').mean())} | {pct((old['language'] != '').mean())} |",
        f"| a family | {pct((new['family_bits'] > 0).mean())} | {pct((old['family_bits'] > 0).mean())} |",
        f"| a region tag | {pct((new['region'] != '').mean())} | {pct((old['region'] != '').mean())} |",
        f"| a length | {pct((new['duration_ms'] > 0).mean())} | — |",
        f"| listeners known | {pct(new['pop_known'].mean())} | — |",
        "",
        "versions: " + ", ".join(f"{k} {pct(v)}" for k, v in shares(new["version"]).items()),
    ]
    facts_meta = DATA / "raw" / "musicbrainz" / "recording_facts.json"
    names = (
        {c: v["name"] for c, v in json.loads(facts_meta.read_text()).get("languages", {}).items()} if facts_meta.exists() else {}
    )
    lines += side_by_side(
        "Languages (new: release language; old: model cards)",
        shares(new["language"].map(lambda c: names.get(c, c))),
        shares(old["language"]),
    )
    lines += side_by_side("Region tags", shares(new["region"]), shares(old["region"]))
    lines += side_by_side("Families", family_shares(new["family_bits"], families), family_shares(old["family_bits"], families))
    decade = lambda y: (y[y > 0] // 10 * 10).astype(str)  # noqa: E731
    lines += side_by_side("Decades (of records with a year)", shares(decade(new["year"])), shares(decade(old["year"])))

    lines += ["", "## The most listened", "", "| listeners | song | year | language | version |", "|---:|---|---:|---|---|"]
    for r in new.nlargest(15, "listeners").itertuples():
        lines.append(f"| {r.listeners:,} | {r.primary_artist} — {r.name} | {r.year} | {r.language} | {r.version} |")

    remap = pd.read_parquet(args.mb / "id_remap.parquet")
    sample = pd.read_csv(DATA / "probe" / "open-sources" / "sample.csv").set_index("id")
    s = remap[remap["track_id"].isin(sample.index)].copy()
    s["stratum"] = s["track_id"].map(sample["stratum"])
    lines += [
        "",
        "## The sample's certain matches in the new catalog",
        "",
        f"history songs with a certain match: {len(remap):,}, in the new catalog {pct(remap['in_catalog'].mean())}",
        "",
        "| stratum | certain matches | in the new catalog |",
        "|---|---:|---:|",
    ]
    for name, g in [("ALL", s), *s.groupby("stratum")]:
        lines.append(f"| {name} | {len(g)} | {pct(g['in_catalog'].mean())} |")
    langs = Counter(new.loc[new["language"] != "", "language"])
    lines += ["", f"languages with at least 1,000 records: {sum(n >= 1000 for n in langs.values())}"]
    OUT.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines)
    (OUT / "report.md").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
