"""Match the songs we have to MusicBrainz recordings, and measure how well it went.

Two sets, matched together in one pass over the canonical dump (caracal.matching):

  sample   the open-sources probe's stratified sample (data/probe/open-sources/sample.csv), so the
           result sits beside the exact-key baseline measured there: 62.3 %
  history  every song a listener has been shown, played or judged (recommendations, plays,
           feedback): what can be carried over to the rebuilt catalog. The ones actually played or
           judged carry the listener's taste and are reported apart.

Precision is read from durations, because the dump has none and a wrong recording rarely has the
right length. For up to PRECISION_N matches per stage, the recording's length in MusicBrainz is
compared with ours: the share within PRECISION_S seconds, beside the same share over every pairing
of one match's song with another match's recording, which is how often lengths agree by chance.

The output is a private migration cross-reference (old track id -> recording MBID), kept under
data/ and never committed: the launch review (question B-12) asks that it be deleted once the
migration is verified.

Usage: uv run python scripts/match_catalog.py
"""

from __future__ import annotations

import random
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

import pandas as pd

from caracal.matching import Match, Song, match_recordings

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DUMP = DATA / "raw" / "musicbrainz" / "canonical_musicbrainz_data.csv"
SAMPLE = DATA / "probe" / "open-sources" / "sample.csv"
BASELINE = DATA / "probe" / "open-sources" / "match-clean-name.csv"  # unidecode + combined_lookup, 62.3 %
OUT = DATA / "probe" / "matching"
PRECISION_N, PRECISION_S = 150, 7
SEP = "\x1f"
LANES = ("exact", "credit", "another take", "guest", "fuzzy")


def lane(m: Match) -> str:
    """Where a match is counted: its stage, except that an exact or credit match whose title names
    another take (live, demo, edit) goes to review as one."""
    return "another take" if m.version and m.stage in ("exact", "credit") else m.stage


def history_ids(db: Path) -> tuple[set[str], set[str]]:
    """(every song shown, played or judged; the ones played or judged)."""
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        shown = {r[0] for r in con.execute("SELECT DISTINCT track_id FROM recommendations")}
        heard = {r[0] for t in ("plays", "feedback") for r in con.execute(f"SELECT DISTINCT track_id FROM {t}")}
    return shown | heard, heard


def check_precision(matches: dict[str, Match], duration_ms: dict[str, int]) -> dict[str, dict]:
    """Per lane: how often the recording's length agrees with ours, and how often it would by chance."""
    from probe_open_sources import MB, Fetcher  # the probe's cache: recordings it already read are not asked again

    fetcher, rng, out = Fetcher(), random.Random(7), {}
    for name in LANES:
        picked = sorted((m for m in matches.values() if lane(m) == name), key=lambda m: m.track_id)
        rng.shuffle(picked)
        pairs = []
        for m in picked[:PRECISION_N]:
            params = {"inc": "releases+release-groups+work-rels", "fmt": "json"}
            body = fetcher.get(f"{MB}/recording/{m.recording_mbid}", params) or {}
            if body.get("length"):
                pairs.append((duration_ms[m.track_id] / 1000, body["length"] / 1000))
        if len(pairs) < 2:
            continue
        agree = sum(abs(a - b) <= PRECISION_S for a, b in pairs) / len(pairs)
        crossed = [abs(pairs[i][0] - pairs[j][1]) <= PRECISION_S for i in range(len(pairs)) for j in range(len(pairs)) if i != j]
        out[name] = {
            "checked": min(len(picked), PRECISION_N),
            "with_length": len(pairs),
            "agree": agree,
            "chance": sum(crossed) / len(crossed),
        }
    return out


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def report(sample, every, heard, matches, precision, names) -> str:
    lane_of = {tid: lane(m) for tid, m in matches.items()}
    base = pd.read_csv(BASELINE).fillna("")
    base_hit = set(base.loc[base["rec_mbid"] != "", "id"])
    s = sample.assign(
        lane=sample["id"].map(lane_of).fillna(""),
        baseline=sample["id"].isin(base_hit),
    )
    s["certain"] = s["lane"].isin(["exact", "credit"])
    s["any"] = s["lane"] != ""
    lines = [
        f"## Sample ({len(s):,} songs, stratified)",
        "",
        f"baseline (unidecode, exact key): {pct(s['baseline'].mean())}",
        f"this matcher: {pct(s['any'].mean())} — certain (exact + credit) {pct(s['certain'].mean())}, "
        + ", ".join(f"{name} {pct((s['lane'] == name).mean())}" for name in LANES),
        f"gained over the baseline: {int((s['any'] & ~s['baseline']).sum())}; lost: {int((~s['any'] & s['baseline']).sum())}",
        "",
        "| stratum | n | baseline | certain | any |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, g in [("ALL", s), *s.groupby("stratum")]:
        lines.append(f"| {name} | {len(g)} | {pct(g['baseline'].mean())} | {pct(g['certain'].mean())} | {pct(g['any'].mean())} |")
    lost = s[~s["any"] & s["baseline"]]
    if len(lost):
        lines += ["", "Lost against the baseline (first 12):"]
        lines += [f"- {names.get(t, ('?', '?'))[1]} — {names.get(t, ('?', '?'))[0]}" for t in lost["id"].head(12)]

    lines += [
        "",
        "## History",
        "",
        "| set | songs | certain | another take | guest | fuzzy | none |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, ids in (("shown, played or judged", every), ("played or judged", heard)):
        lanes = [lane_of.get(t, "") for t in ids]
        n = max(len(lanes), 1)
        share = {name: sum(x == name for x in lanes) / n for name in (*LANES, "")}
        lines.append(
            f"| {label} | {len(lanes):,} | {pct(share['exact'] + share['credit'])} | {pct(share['another take'])} "
            f"| {pct(share['guest'])} | {pct(share['fuzzy'])} | {pct(share[''])} |"
        )

    lines += [
        "",
        f"## Precision (length within {PRECISION_S} s)",
        "",
        "| lane | checked | with a length | agree | by chance |",
        "|---|---:|---:|---:|---:|",
    ]
    for name in LANES:
        p = precision.get(name)
        if p:
            lines.append(f"| {name} | {p['checked']} | {p['with_length']} | {pct(p['agree'])} | {pct(p['chance'])} |")

    for name in ("credit", "another take", "guest", "fuzzy"):
        ex = [m for m in matches.values() if lane(m) == name][:8]
        if ex:
            lines += ["", f"Examples, {name}:"]
            lines += [
                f"- ours: {names[m.track_id][1]} — {names[m.track_id][0]}  →  MB: {m.mb_title} — {m.mb_artist}"
                + (f"  ({m.similarity:.0f})" if m.stage == "fuzzy" else "")
                for m in ex
            ]
    return "\n".join(lines)


def main() -> int:
    if not DUMP.exists():
        sys.exit(f"missing {DUMP}: download the MusicBrainz canonical dump first")
    sample = pd.read_csv(SAMPLE)
    every, heard = history_ids(DATA / "caracal.sqlite3")
    want = set(sample["id"]) | every
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "name", "primary_artist", "artists", "duration_ms"])
    cat = cat[cat["id"].isin(want)]
    songs = [
        Song(r.id, str(r.name), str(r.primary_artist), tuple(a for a in str(r.artists).split(SEP) if a)) for r in cat.itertuples()
    ]
    print(f"{len(songs):,} songs: {len(sample):,} in the sample, {len(every):,} in the history ({len(heard):,} played or judged)")
    t0 = time.time()
    matches = match_recordings(
        DUMP, songs, progress=lambda n, k: print(f"  {n:,} rows, {time.time() - t0:.0f}s, matched {k:,}", flush=True)
    )
    print(f"matched {len(matches):,} of {len(songs):,} in {time.time() - t0:.0f}s", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        [
            {
                "track_id": m.track_id,
                "recording_mbid": m.recording_mbid,
                "artist_mbids": " ".join(m.artist_mbids),
                "release_mbid": m.release_mbid,
                "stage": m.stage,
                "version": m.version,
                "certain": m.certain,
                "similarity": m.similarity,
                "mb_artist": m.mb_artist,
                "mb_title": m.mb_title,
                "score": m.score,
            }
            for m in matches.values()
        ]
    ).to_csv(OUT / "matches.csv", index=False)

    print("checking lengths against MusicBrainz (cached where the probe already read them)", flush=True)
    precision = check_precision(matches, dict(zip(cat["id"], cat["duration_ms"], strict=True)))
    names = {r.id: (str(r.name), str(r.primary_artist)) for r in cat.itertuples()}
    text = report(sample, every, heard, matches, precision, names)
    (OUT / "report.md").write_text(text + "\n")
    print("\n" + text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
