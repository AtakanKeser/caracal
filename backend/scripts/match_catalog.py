"""Match the songs we have to MusicBrainz recordings, and measure how well it went.

Two sets, matched together in one pass over the canonical dump (caracal.matching):

  sample   the open-sources probe's stratified sample (data/probe/open-sources/sample.csv), so the
           result sits beside the exact-key baseline measured there: 62.3 %
  history  every song a listener has been shown, played or judged (recommendations, plays,
           feedback): what can be carried over to the rebuilt catalog. The ones actually played or
           judged carry the listener's taste and are reported apart.

The scan keeps each song's best few candidates by name. Each candidate's group is then read
(caracal.mbdata: the dump's redirect table and the full export's facts) and `choose` weighs length
and version with the names; the report sets the choice beside the names-only first pick.

Lengths come from the facts, for every match: a lane's agreement is the share whose version has a
recording within 7 s of ours, beside the same test against another song's version in the lane
(chance). The choice itself prefers a candidate as long as ours, so where it overrules the names the
length cannot referee it; the year can. For those songs the report gives how often each pick's year
agrees with the catalog's, and how often it is later, the error the catalog's reissue dates cannot
explain.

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

from caracal.matching import LENGTH_TOLERANCE_MS, Match, Song, choose, match_candidates
from caracal.mbdata import FACTS, load_groups
from caracal.versions import Version, year

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
DUMP = DATA / "raw" / "musicbrainz" / "canonical_musicbrainz_data.csv"
SAMPLE = DATA / "probe" / "open-sources" / "sample.csv"
BASELINE = DATA / "probe" / "open-sources" / "match-clean-name.csv"  # unidecode + combined_lookup, 62.3 %
OUT = DATA / "probe" / "matching"
SEP = "\x1f"
LANES = ("exact", "credit", "another take", "guest", "fuzzy")


def lane(m: Match) -> str:
    """Where a match is counted: its stage, except that an exact or credit match that is not certain,
    its group lacking the version the title names, goes to review as another take."""
    if m.stage in ("exact", "credit"):
        return m.stage if m.certain else "another take"
    return m.stage


def given(m: Match, groups: dict[str, list[Version]]) -> Version | None:
    """The version of its group a match was given."""
    return next((v for v in groups.get(m.recording_mbid, ()) if v.version == m.record_version), None)


def history_ids(db: Path) -> tuple[set[str], set[str]]:
    """(every song shown, played or judged; the ones played or judged)."""
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as con:
        shown = {r[0] for r in con.execute("SELECT DISTINCT track_id FROM recommendations")}
        heard = {r[0] for t in ("plays", "feedback") for r in con.execute(f"SELECT DISTINCT track_id FROM {t}")}
    return shown | heard, heard


def lengths(matches: dict[str, Match], groups, length_of: dict[str, int]) -> dict[str, dict]:
    """Per lane: how often the version given has a recording as long as ours, and how often another
    song's version in the lane would."""
    rng, out = random.Random(7), {}
    for name in LANES:
        pairs = [(length_of[m.track_id], given(m, groups)) for m in matches.values() if lane(m) == name]
        pairs = [(n, v) for n, v in pairs if n > 0 and v is not None and v.lengths_ms]
        if len(pairs) < 2:
            continue
        agree = sum(bool(v.as_long_as(n, LENGTH_TOLERANCE_MS)) for n, v in pairs) / len(pairs)
        crossed = []
        for _ in range(5):
            order = list(range(len(pairs)))
            rng.shuffle(order)
            crossed += [
                bool(pairs[order[k - 1]][1].as_long_as(pairs[order[k]][0], LENGTH_TOLERANCE_MS)) for k in range(len(order))
            ]
        out[name] = {"matches": sum(lane(m) == name for m in matches.values()), "with_length": len(pairs), "agree": agree}
        out[name]["chance"] = sum(crossed) / len(crossed)
    return out


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def report(sample, every, heard, chosen, first, named_first, groups, length_of, year_of, names) -> str:
    lane_of = {tid: lane(m) for tid, m in chosen.items()}
    named = {tid: m.certain for tid, m in named_first.items()}  # names alone: the first pick, its group unread
    base = pd.read_csv(BASELINE).fillna("")
    base_hit = set(base.loc[base["rec_mbid"] != "", "id"])
    s = sample.assign(
        lane=sample["id"].map(lane_of).fillna(""),
        baseline=sample["id"].isin(base_hit),
        named=sample["id"].map(named).fillna(False).astype(bool),
    )
    s["certain"] = s["lane"].isin(["exact", "credit"])
    s["any"] = s["lane"] != ""
    lines = [
        f"## Sample ({len(s):,} songs, stratified)",
        "",
        f"baseline (unidecode, exact key): {pct(s['baseline'].mean())}",
        f"this matcher: {pct(s['any'].mean())} — certain by names {pct(s['named'].mean())}, "
        f"by names, length and version {pct(s['certain'].mean())}; "
        + ", ".join(f"{name} {pct((s['lane'] == name).mean())}" for name in LANES),
        f"gained over the baseline: {int((s['any'] & ~s['baseline']).sum())}; lost: {int((~s['any'] & s['baseline']).sum())}",
        "",
        "| stratum | n | baseline | certain by names | certain with groups | any |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, g in [("ALL", s), *s.groupby("stratum")]:
        lines.append(
            f"| {name} | {len(g)} | {pct(g['baseline'].mean())} | {pct(g['named'].mean())} | {pct(g['certain'].mean())} "
            f"| {pct(g['any'].mean())} |"
        )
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

    moved = [tid for tid, m in chosen.items() if m.recording_mbid != first[tid].recording_mbid]
    regiven = [tid for tid, m in chosen.items() if tid not in moved and m.representative and m.representative != m.recording_mbid]
    lines += [
        "",
        "## Where length and version overrule the names",
        "",
        f"another candidate chosen: {len(moved):,} songs ({pct(len(moved) / max(len(chosen), 1))}); "
        f"same candidate, another recording of its group standing for the song: {len(regiven):,}",
    ]
    rows = []
    for tid in moved:
        a, b = first[tid], chosen[tid]
        va, vb = given(a, groups), given(b, groups)
        rows.append(
            {
                "catalog": year_of.get(tid, 0),
                "first": year(va.first_date) if va else 0,
                "chosen": year(vb.first_date) if vb else 0,
                "first_len": a.length_ok,
                "chosen_len": b.length_ok,
            }
        )
    if rows:
        y = pd.DataFrame(rows)
        dated = y[(y["catalog"] > 0) & (y["first"] > 0) & (y["chosen"] > 0)]
        if len(dated):
            for col, label in (("first", "names-only pick"), ("chosen", "chosen")):
                agree = ((dated[col] - dated["catalog"]).abs() <= 1).mean()
                later = (dated[col] > dated["catalog"] + 1).mean()
                lines.append(
                    f"- {label}: year agrees with the catalog {pct(agree)}, later than it {pct(later)} ({len(dated)} dated)"
                )
        for col, label in (("first_len", "names-only pick"), ("chosen_len", "chosen")):
            known = y[col].dropna()
            lines.append(f"- {label}: a recording as long as ours {pct(known.astype(bool).mean())} of {len(known)}")
    lines += ["", "Examples:"]
    for tid in moved[:12]:
        a, b = first[tid], chosen[tid]
        lines.append(
            f"- ours: {names[tid][1]} — {names[tid][0]} ({length_of.get(tid, 0) / 1000:.0f} s): "
            f"{a.mb_artist} [{a.stage}, {a.record_version or '?'}] → {b.mb_artist} [{b.stage}, {b.record_version}]"
        )

    lines += [
        "",
        f"## Lengths (a recording of the version given within {LENGTH_TOLERANCE_MS // 1000} s of ours)",
        "",
        "| lane | matches | with a length | agrees | by chance |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, p in lengths(chosen, groups, length_of).items():
        lines.append(f"| {name} | {p['matches']} | {p['with_length']} | {pct(p['agree'])} | {pct(p['chance'])} |")

    for name in ("another take", "guest", "fuzzy"):
        ex = [m for m in chosen.values() if lane(m) == name][:8]
        if ex:
            lines += ["", f"Examples, {name}:"]
            lines += [
                f"- ours: {names[m.track_id][1]} — {names[m.track_id][0]}  →  MB: {m.mb_title} — {m.mb_artist}"
                f" [{m.record_version or '?'}]" + (f"  ({m.similarity:.0f})" if m.stage == "fuzzy" else "")
                for m in ex
            ]
    return "\n".join(lines)


def main() -> int:
    for path, how in ((DUMP, "download the MusicBrainz canonical dump"), (FACTS, "run scripts/extract_mb_recordings.py")):
        if not path.exists():
            sys.exit(f"missing {path}: {how} first")
    sample = pd.read_csv(SAMPLE)
    every, heard = history_ids(DATA / "caracal.sqlite3")
    want = set(sample["id"]) | every
    cols = ["id", "name", "primary_artist", "artists", "duration_ms", "year"]
    cat = pd.read_parquet(DATA / "catalog.parquet", columns=cols)
    cat = cat[cat["id"].isin(want)]
    songs = [
        Song(r.id, str(r.name), str(r.primary_artist), tuple(a for a in str(r.artists).split(SEP) if a), int(r.duration_ms))
        for r in cat.itertuples()
    ]
    length_of = {s.track_id: s.length_ms for s in songs}
    print(f"{len(songs):,} songs: {len(sample):,} in the sample, {len(every):,} in the history ({len(heard):,} played or judged)")
    t0 = time.time()
    candidates = match_candidates(
        DUMP, songs, progress=lambda n, k: print(f"  {n:,} rows, {time.time() - t0:.0f}s, matched {k:,}", flush=True)
    )
    print(f"matched {len(candidates):,} of {len(songs):,} in {time.time() - t0:.0f}s", flush=True)

    recordings = {m.recording_mbid for found in candidates.values() for m in found}
    print(f"reading the groups of {len(recordings):,} candidate recordings", flush=True)
    groups = load_groups(recordings)
    first = {tid: choose(found[:1], groups, length_of[tid]) for tid, found in candidates.items()}
    chosen = {tid: choose(found, groups, length_of[tid]) for tid, found in candidates.items()}
    first_named = {tid: found[0] for tid, found in candidates.items()}  # neither groups nor lengths read

    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        [
            {
                "track_id": m.track_id,
                "recording_mbid": m.recording_mbid,
                "representative": m.representative,
                "record_version": m.record_version,
                "artist_mbids": " ".join(m.artist_mbids),
                "release_mbid": m.release_mbid,
                "stage": m.stage,
                "version": m.version,
                "certain": m.certain,
                "length_ok": m.length_ok,
                "first_pick": first[m.track_id].recording_mbid,
                "candidates": len(candidates[m.track_id]),
                "similarity": m.similarity,
                "mb_artist": m.mb_artist,
                "mb_title": m.mb_title,
                "score": m.score,
            }
            for m in chosen.values()
        ]
    ).to_csv(OUT / "matches.csv", index=False)

    names = {r.id: (str(r.name), str(r.primary_artist)) for r in cat.itertuples()}
    year_of = {r.id: int(r.year) for r in cat.itertuples()}
    text = report(sample, every, heard, chosen, first, first_named, groups, length_of, year_of, names)
    (OUT / "report.md").write_text(text + "\n")
    print("\n" + text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
