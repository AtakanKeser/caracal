"""Split our songs' MusicBrainz groups by version, and measure what it does to their years.

For every song the matcher found (scripts/match_catalog.py, data/probe/matching/matches.csv), the
canonical recording's group is read from the canonical dump's redirect table and split by version
with the facts from the full export (scripts/extract_mb_recordings.py, caracal.versions). A song
takes the version its own title names: "live" for "- Live at Wembley", "original" otherwise. Then:

  years     on the open-sources probe's stratified sample, the catalog's year against the canonical
            recording's own first release (what the probe measured) and against the version's; where
            the version's is earlier, whether the recording that dates it is as long as ours. (The
            probe's Discogs years are no referee here: it reached Discogs through the canonical
            recording, so they lean towards its year.)
  versions  how often a group holds more than one version, and how often the canonical recording
            itself is not the original
  takes     the songs whose title names a take: how many find that version in their group, and
            whether its length agrees with ours

Writes data/probe/versions/report.md and songs.csv (gitignored).

Usage: uv run python scripts/measure_versions.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from caracal.versions import Facts, Version, split_group, year

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
MB = DATA / "raw" / "musicbrainz"
FACTS = MB / "recording_facts.parquet"
ARCHIVE = MB / "musicbrainz-canonical-dump-20260917-080002.tar.zst"
REDIRECT = "musicbrainz-canonical-dump-20260917-080002/canonical/canonical_recording_redirect.csv"
MATCHES = DATA / "probe" / "matching" / "matches.csv"
PROBE = DATA / "probe" / "open-sources"
OUT = DATA / "probe" / "versions"
LENGTH_S = 7
# the take a title names (caracal.matching.dropped_version) as a version
TAKE = {"live": "live", "demo": "demo", "edit": "edit", "re-recorded": "re-recording", "rerecorded": "re-recording"}


def redirect_members(canonical: set[str]) -> dict[str, list[str]]:
    """The recordings the canonical dump redirects to each of these."""
    out: dict[str, list[str]] = {}
    with subprocess.Popen(["tar", "-xOf", str(ARCHIVE), REDIRECT], stdout=subprocess.PIPE) as proc:
        for chunk in pd.read_csv(proc.stdout, chunksize=1_000_000, dtype=str):
            hit = chunk[chunk["canonical_recording_mbid"].isin(canonical)]
            for member, canon in zip(hit["recording_mbid"], hit["canonical_recording_mbid"], strict=True):
                out.setdefault(canon, []).append(member)
    return out


def load_facts(mbids: set[str]) -> dict[str, Facts]:
    table = pq.read_table(FACTS, filters=[("recording_mbid", "in", sorted(mbids))])
    df = table.to_pandas()
    return {
        r.recording_mbid: Facts(
            first_date=int(r.first_date),
            first_release=int(r.first_release),
            first_official=int(r.first_official),
            releases=int(r.releases),
            official=int(r.official),
            rg_flags=int(r.rg_flags),
            work_flags=int(r.work_flags),
            length_ms=int(r.length_ms),
            comment=r.comment,
        )
        for r in df.itertuples()
    }


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def agree(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a - b).abs() <= 1


def choose(versions: list[Version], wanted: str) -> tuple[Version | None, bool]:
    """(the version a song takes, whether its group held the one its title names)."""
    if not versions:
        return None, False
    for v in versions:
        if v.version == wanted:
            return v, True
    return versions[0], False


def main() -> int:
    m = pd.read_csv(MATCHES).fillna("")
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "name", "primary_artist", "year", "duration_ms"])
    cat = cat[cat["id"].isin(set(m["track_id"]))].set_index("id")
    canonical = set(m["recording_mbid"])
    print(f"{len(m):,} matched songs, {len(canonical):,} canonical recordings; reading their groups", flush=True)
    members = redirect_members(canonical)
    wanted_ids = canonical | {x for v in members.values() for x in v}
    print(f"{sum(map(len, members.values())):,} redirected recordings; reading their facts", flush=True)
    facts = load_facts(wanted_ids)
    print(f"facts for {len(facts):,} of {len(wanted_ids):,}", flush=True)

    rows = []
    for r in m.itertuples():
        versions = split_group(r.recording_mbid, members.get(r.recording_mbid, []), facts)
        wanted = TAKE.get(r.version, "original")
        chosen, found = choose(versions, wanted)
        own = facts.get(r.recording_mbid)
        ours_s = cat.loc[r.track_id, "duration_ms"] / 1000
        rows.append(
            {
                "track_id": r.track_id,
                "stage": r.stage,
                "take": r.version,
                "certain": r.certain,
                "group": 1 + len(members.get(r.recording_mbid, [])),
                "versions": " ".join(v.version for v in versions),
                "own_version": own.version if own else "",
                "wanted": wanted,
                "found": found,
                "chosen": chosen.version if chosen else "",
                "representative": chosen.representative if chosen else "",
                "catalog_year": int(cat.loc[r.track_id, "year"]) or np.nan,
                "own_year": (year(own.first_release or own.first_date) or np.nan) if own else np.nan,
                "version_year": (year(chosen.first_date) or np.nan) if chosen else np.nan,
                "dated_len_ok": (
                    abs(facts[chosen.dated_by].length_ms / 1000 - ours_s) <= LENGTH_S
                    if chosen and chosen.dated_by and facts[chosen.dated_by].length_ms
                    else np.nan
                ),
                "own_len_ok": abs(own.length_ms / 1000 - ours_s) <= LENGTH_S if own and own.length_ms else np.nan,
                "chosen_len_ok": abs(chosen.length_ms / 1000 - ours_s) <= LENGTH_S if chosen and chosen.length_ms else np.nan,
            }
        )
    s = pd.DataFrame(rows)
    # numpy's booleans add as "or", so an object column of them averages wrong once it holds no NaN
    for col in ("own_len_ok", "chosen_len_ok", "dated_len_ok"):
        s[col] = s[col].astype(float)
    OUT.mkdir(parents=True, exist_ok=True)
    s.to_csv(OUT / "songs.csv", index=False)

    lines = ["## Years, on the stratified sample", ""]
    sample = pd.read_csv(PROBE / "sample.csv")
    y = s[s["track_id"].isin(set(sample["id"])) & s["certain"]]
    both = y.dropna(subset=["catalog_year", "own_year", "version_year"])
    lines += [
        f"certain matches in the sample with a year on both sides: {len(both):,}",
        "",
        "| MusicBrainz year from | agrees with the catalog (±1) | MB earlier | MB later |",
        "|---|---:|---:|---:|",
    ]
    for label, col in (("the canonical recording", "own_year"), ("the song's version", "version_year")):
        off = both[~agree(both[col], both["catalog_year"])]
        lines.append(
            f"| {label} | {pct(agree(both[col], both['catalog_year']).mean())} "
            f"| {pct((off[col] < off['catalog_year']).sum() / len(both))} "
            f"| {pct((off[col] > off['catalog_year']).sum() / len(both))} |"
        )
    earlier = both[both["version_year"] < both["own_year"]]
    later = both[both["version_year"] > both["own_year"]]
    lines += [
        "",
        f"the version's year is earlier than the canonical recording's for {len(earlier):,} songs and later for {len(later):,}",
        f"where earlier, the recording that dates it is as long as ours (±{LENGTH_S} s): "
        f"{pct(earlier['dated_len_ok'].mean())} of {int(earlier['dated_len_ok'].notna().sum())} with a length",
    ]
    ex = pd.concat([earlier, later]).merge(cat[["name", "primary_artist"]], left_on="track_id", right_index=True)
    lines += ["", "Examples where the version moved the year:"]
    lines += [
        f"- {e.primary_artist} — {e.name}: catalog {e.catalog_year:.0f}, canonical {e.own_year:.0f}, "
        f"version {e.version_year:.0f} ({e.chosen})"
        for e in ex.head(14).itertuples()
    ]

    lines += ["", "## Versions, every matched song", ""]
    lines += [
        f"songs {len(s):,}; group holds more than one recording {pct((s['group'] > 1).mean())}, "
        f"more than one version {pct(s['versions'].str.contains(' ').mean())}",
        "canonical recording's own version: "
        + ", ".join(f"{k} {pct(v)}" for k, v in s["own_version"].value_counts(normalize=True).items()),
        "versions held, share of groups: "
        + ", ".join(
            f"{k} {pct(s['versions'].str.split().map(lambda xs, k=k: k in xs).mean())}"
            for k in ("original", "live", "demo", "remix", "edit", "acoustic", "instrumental", "re-recording")
        ),
    ]
    plain = s[s["wanted"] == "original"]
    swapped = plain[plain["own_version"] != "original"]
    lines += [
        f"plain titles whose canonical recording is not the original: {len(swapped):,} "
        f"({pct(len(swapped) / max(len(plain), 1))}); the group holds an original for {int(swapped['found'].sum()):,}",
        f"  length agrees with ours: canonical {pct(swapped['own_len_ok'].mean())}, "
        f"the original chosen instead {pct(swapped.loc[swapped['found'], 'chosen_len_ok'].mean())}",
        f"plain titles, length agrees: canonical {pct(plain['own_len_ok'].mean())}, "
        f"version chosen {pct(plain['chosen_len_ok'].mean())}",
    ]

    takes = s[s["wanted"] != "original"]
    lines += ["", "## Titles that name a take", ""]
    if len(takes):
        lines += [
            f"songs {len(takes):,}: the group holds that version for {int(takes['found'].sum()):,} "
            f"({pct(takes['found'].mean())})",
            f"length agrees with ours: canonical {pct(takes['own_len_ok'].mean())}, "
            f"the version found {pct(takes.loc[takes['found'], 'chosen_len_ok'].mean())}",
        ]
        for k, g in takes.groupby("wanted"):
            lines.append(f"- {k}: {len(g)} songs, found {int(g['found'].sum())}")
    text = "\n".join(lines)
    (OUT / "report.md").write_text(text + "\n")
    print("\n" + text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
