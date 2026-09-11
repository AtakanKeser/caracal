"""Build the genre tier file: every song's families as sourced, strong or weak, under caracal/genre_policy.py.

The catalog carries the datasets' genres; track_facts holds what a store called some songs; genre_labels
holds what a model guessed (and, later, what neighbours sound like and what an artist plays elsewhere).
This script weighs all of it under the policy and writes data/genre_tiers.npz, three bitsets in catalog
row order, with a list of the songs where the sources disagree beside it. The catalog loads the file at
startup when it matches the catalog's bytes and the policy, and otherwise runs as if there were none.

The rules, in order: a sourced family beats every guess on the same song; a better prompt version
replaces the one it names on every song it answered; two strong guesses from different sources that
share no family both fall to weak; and an artist's families are inherited only where nothing else is
known.

Run it after scripts/build_catalog.py, after every `enrich_genres.py --collect`, and after every edit to a
build-time setting in caracal/genre_policy.py, then restart the backend to load the result. No catalog
rebuild is needed. The database is only ever opened read-only.

Usage:
  uv run --directory backend python scripts/build_genre_tiers.py --dry-run
  uv run --directory backend python scripts/build_genre_tiers.py [--data DIR] [--db PATH] [--out PATH]
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from build_catalog import SEP, STORE_MAPPING_VERSION, store_family_bits

from caracal import genre_policy
from caracal.catalog import family_bits_of, gap_mask, genres_are_store_label
from caracal.genre_policy import STRONG, UNUSED, WEAK
from caracal.genre_tiers import FORMAT, TIERS_FILE, catalog_fingerprint, save_tiers

ROOT = Path(__file__).resolve().parents[2]
GAP_POPULARITY = 40  # the gap the summary reports on, as enrich_genres.py selects it
LABEL_COLUMNS = ["track_id", "family", "source", "version", "confidence", "score"]


def read_query(db: Path, sql: str) -> pd.DataFrame | None:
    """One query on a read-only connection; None when the database or the table is not there."""
    if not db.exists():
        return None
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        try:
            return pd.read_sql_query(sql, conn)
        except pd.errors.DatabaseError:
            return None


def read_catalog(parquet: Path) -> pd.DataFrame:
    """The columns the tiers need, whichever shape the parquet has: family bits or family lists, and the
    optional has_features / pop_known / region columns only when present."""
    names = set(pq.read_schema(parquet).names)
    columns = ["id", "family_bits" if "family_bits" in names else "families", "genres", "popularity"]
    columns += [c for c in ("has_features", "pop_known", "region") if c in names]
    return pd.read_parquet(parquet, columns=columns)


def _labels_in(value: object) -> list[str]:
    if isinstance(value, list | tuple | np.ndarray):
        return [str(x) for x in value if str(x).strip()]
    if isinstance(value, str):
        return [p for p in value.split(SEP) if p.strip()]
    return []


def _or_by_row(rows: np.ndarray, bits: np.ndarray, n: int) -> np.ndarray:
    out = np.zeros(n, dtype="int32")
    np.bitwise_or.at(out, rows, bits)
    return out


def build(data: Path, db: Path, out: Path, dry_run: bool = False) -> int:
    t0 = time.time()
    parquet = data / "catalog.parquet"
    if not parquet.exists():
        print(f"{parquet} not found. Build it with: uv run python scripts/build_catalog.py")
        return 1
    families: list[str] = json.loads((data / "catalog_meta.json").read_text())["families"]
    problems = genre_policy.validate(families, STORE_MAPPING_VERSION)
    if problems:
        print("caracal/genre_policy.py cannot be built under:")
        for problem in problems:
            print(f"  - {problem}")
        return 1

    df = read_catalog(parquet)
    n = len(df)
    fam_index = {fam: k for k, fam in enumerate(families)}
    has_features = df["has_features"].to_numpy(dtype=bool) if "has_features" in df.columns else np.ones(n, dtype=bool)
    id_to_row = pd.Series(np.arange(n, dtype="int64"), index=df["id"].astype(str))

    def names(bits: int) -> str:
        return "|".join(fam for k, fam in enumerate(families) if bits >> k & 1)

    # ---- the datasets' own families
    dataset = family_bits_of(df, families).astype("int32")

    # ---- the stores' labels: sourced, mapped with itunes-v2
    facts = read_query(db, "SELECT track_id, genre FROM track_facts WHERE source = 'itunes' AND genre <> ''")
    by_track = facts.drop_duplicates("track_id").set_index("track_id")["genre"] if facts is not None else pd.Series(dtype=object)
    label = df["id"].map(by_track)
    store = np.zeros(n, dtype="int32")
    store_labels, deliberately_unmapped, no_family = Counter(), Counter(), Counter()
    review: list[tuple[int, str, str]] = []  # (row, kind, what the guesses or the store said)
    sourced = dataset.copy()
    if genre_policy.STORE_SOURCED:
        labelled = np.flatnonzero(label.notna().to_numpy())
        chart = np.flatnonzero(~has_features)
        for rows, values in ((labelled, label.iloc[labelled]), (chart, df["genres"].iloc[chart])):
            bits, unmapped, nothing = store_family_bits(values, families)
            store[rows] |= bits
            deliberately_unmapped += unmapped
            no_family += nothing
            store_labels.update(x for v in values.tolist() for x in _labels_in(v))
        # where a song's genres are the store label itself (chart songs, and songs a rebuild filled from
        # track_facts) the datasets' bits are an older mapping of that same label: the new families add to them
        store_row = ~has_features | genres_are_store_label(df, label)
        sourced[store_row] |= store[store_row]
        fill = ~store_row & (dataset == 0) & (store != 0)
        sourced[fill] = store[fill]
        disagree = ~store_row & (dataset != 0) & (store != 0) & ((dataset & store) == 0)
        review += [
            (int(r), "store-disagrees-with-dataset", f"store/{STORE_MAPPING_VERSION}:{names(int(store[r]))}")
            for r in np.flatnonzero(disagree)
        ]
    mapped = sum(store_labels.values()) - sum(deliberately_unmapped.values()) - sum(no_family.values())

    # ---- guesses
    gl = read_query(db, f"SELECT {', '.join(LABEL_COLUMNS)} FROM genre_labels")
    if gl is None:
        gl = pd.DataFrame(columns=LABEL_COLUMNS)
    gl["family"] = gl["family"].fillna("").astype(str)
    replaced: Counter = Counter()
    for new, gate in genre_policy.LLM_GATES.items():
        if not gate.replaces:
            continue
        llm = gl["source"] == "llm"
        answered = set(gl.loc[llm & (gl["version"] == new), "track_id"])  # a "" row is an answer too
        drop = llm & gl["version"].isin(list(gate.replaces)) & gl["track_id"].isin(answered)
        for old, k in gl.loc[drop, "version"].value_counts().items():
            replaced[f"{old} -> {new}"] += int(k)
        gl = gl[~drop]
    skipped: Counter = Counter()
    empty = gl["family"] == ""
    skipped["asked, nothing usable"] = int(empty.sum())
    gl = gl[~empty]
    gl = gl.assign(row=gl["track_id"].astype(str).map(id_to_row))
    gone = gl["row"].isna()
    skipped["song not in this catalog"] = int(gone.sum())
    gl = gl[~gone]
    foreign = ~gl["family"].isin(families)
    skipped["family not in this catalog"] = int(foreign.sum())
    gl = gl[~foreign]
    # a gate may count a family as strong only where the song's own region tag agrees (prompt v3's turkish)
    region_of = (
        df["region"].fillna("").astype(str).to_numpy(dtype=object) if "region" in df.columns else np.full(n, "", dtype=object)
    )
    label_region = region_of[gl["row"].to_numpy(dtype="int64")]
    tiers = [
        genre_policy.tier_for(
            str(s), str(v), None if pd.isna(c) else str(c), f, None if pd.isna(sc) else float(sc), region=str(rg)
        )
        for s, v, c, f, sc, rg in zip(
            gl["source"], gl["version"], gl["confidence"], gl["family"], gl["score"], label_region, strict=True
        )
    ]
    gl = gl.assign(tier=tiers)
    unused: Counter = Counter()
    for (s, v, c), k in gl[gl["tier"] == UNUSED].groupby(["source", "version", gl["confidence"].fillna("-")]).size().items():
        unused[f"{s} {v} {c}"] = int(k)
    used = gl[gl["tier"] != UNUSED].copy()
    used["row"] = used["row"].astype("int64")
    used["bit"] = np.left_shift(1, used["family"].map(fam_index).to_numpy(dtype="int64")).astype("int32")
    rows, bits = used["row"].to_numpy(), used["bit"].to_numpy()

    is_strong = (used["tier"] == STRONG).to_numpy()
    strong = np.zeros(n, dtype="int32")
    n_sources = np.zeros(n, dtype="int32")
    agree = np.full(n, -1, dtype="int32")  # AND over the strong sources of a song; -1 is every bit
    source_of = (used["source"] + ":" + used["version"]).to_numpy()
    for src in sorted(set(source_of[is_strong])):
        pick = is_strong & (source_of == src)
        mine = _or_by_row(rows[pick], bits[pick], n)
        has = mine != 0
        strong |= mine
        n_sources += has
        agree[has] &= mine[has]
    is_weak = (used["tier"] == WEAK).to_numpy()
    by_artist = (used["source"] == "artist").to_numpy()
    weak = _or_by_row(rows[is_weak & ~by_artist], bits[is_weak & ~by_artist], n)
    inherit = _or_by_row(rows[is_weak & by_artist], bits[is_weak & by_artist], n)

    # a sourced family beats every guess on the same song; a confident guess that shares nothing with it is worth a look
    has_sourced = sourced != 0
    confident = is_strong | ((used["source"] == "llm") & (used["confidence"] == "high")).to_numpy()
    guessed = _or_by_row(rows[confident], bits[confident], n)
    contradicted = has_sourced & (guessed != 0) & ((guessed & sourced) == 0)
    strong[has_sourced] = 0
    weak[has_sourced] = 0
    inherit[has_sourced] = 0

    # two strong guesses from different sources that share no family: neither is trusted to filter
    split = ~has_sourced & (n_sources >= 2) & (agree == 0)
    weak[split] |= strong[split]
    strong[split] = 0
    weak &= ~strong
    only = ~has_sourced & (strong == 0) & (weak == 0)
    weak[only] = inherit[only]

    assert ((sourced & dataset) == dataset).all(), "a sourced family was lost"
    assert not (strong & weak).any(), "a family sits in two tiers"
    assert not (strong | weak)[has_sourced].any(), "a guess survived on a song with a sourced family"

    flagged = np.flatnonzero(contradicted | split)
    detail: dict[int, str] = {}
    if len(flagged):
        mine = used[used["row"].isin(flagged)]
        for (row, s, v, c), group in mine.groupby(["row", "source", "version", mine["confidence"].fillna("")]):
            text = f"{s}/{v}/{c}:{'|'.join(group['family'])}"
            detail[int(row)] = f"{detail[int(row)]}; {text}" if int(row) in detail else text
    review += [(int(r), "guess-disagrees-with-sourced", detail.get(int(r), "")) for r in np.flatnonzero(contradicted)]
    review += [(int(r), "strong-guesses-disagree", detail.get(int(r), "")) for r in np.flatnonzero(split)]

    # ---- what went in, and what came out
    snapshot = read_query(db, "SELECT COUNT(*) AS n, MAX(fetched_at) AS latest FROM track_facts")
    per_version = read_query(
        db,
        "SELECT source, version, COUNT(*) AS n, COUNT(DISTINCT track_id) AS tracks, MAX(created_at) AS latest "
        "FROM genre_labels GROUP BY source, version",
    )
    inputs: dict = {"track_facts": {"rows": 0, "latest": None}, "genre_labels": {}}
    if snapshot is not None and len(snapshot):
        inputs["track_facts"] = {"rows": int(snapshot["n"].iloc[0]), "latest": snapshot["latest"].iloc[0]}
    if per_version is not None:
        for r in per_version.itertuples():
            inputs["genre_labels"][f"{r.source}:{r.version}"] = {"rows": int(r.n), "tracks": int(r.tracks), "latest": r.latest}
    counts = {
        tier: {fam: int(((arr >> k) & 1).sum()) for k, fam in enumerate(families)}
        for tier, arr in (("sourced", sourced), ("strong", strong), ("weak", weak))
    }
    meta = {
        "format": FORMAT,
        "fingerprint": catalog_fingerprint(data),
        "rows": n,
        "families": families,
        "policy_hash": genre_policy.policy_hash(),
        "policy": genre_policy.describe(),
        "store_mapping": STORE_MAPPING_VERSION,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "inputs": inputs,
        "replaced": dict(replaced),
        "counts": counts,
        "unmapped_store_labels": dict(no_family.most_common()),
        "deliberately_unmapped_store_labels": dict(deliberately_unmapped.most_common()),
        "review_rows": len(review),
    }

    print(f"genre tiers for {n:,} songs, policy {meta['policy_hash'][:12]} ({time.time() - t0:.1f}s)")
    print(f"  {'family':<22}{'sourced':>10}{'strong':>10}{'weak':>10}")
    for fam in families:
        print(f"  {fam:<22}{counts['sourced'][fam]:>10,}{counts['strong'][fam]:>10,}{counts['weak'][fam]:>10,}")
    gap = gap_mask(df, label, GAP_POPULARITY)
    best = np.select([sourced != 0, strong != 0, weak != 0], ["sourced", "strong", "weak"], "unknown")[gap]
    tally = Counter(best.tolist())
    print(f"the gap (popularity {GAP_POPULARITY}+, no genre of the datasets' own): {int(gap.sum()):,} songs")
    print("  best tier: " + " · ".join(f"{t} {tally.get(t, 0):,}" for t in ("sourced", "strong", "weak", "unknown")))
    print(f"labels: {len(used):,} used, {sum(unused.values()):,} unused, {sum(replaced.values()):,} replaced")
    for key, k in sorted(unused.items()):
        print(f"  unused: {key}: {k:,}")
    for key, k in sorted(replaced.items()):
        print(f"  replaced: {key}: {k:,}")
    for key, k in skipped.items():
        if k:
            print(f"  skipped ({key}): {k:,}")
    if genre_policy.STORE_SOURCED:
        print(
            f"store labels ({STORE_MAPPING_VERSION}): {mapped:,} mapped · {sum(deliberately_unmapped.values()):,} deliberately "
            f"unmapped · {sum(no_family.values()):,} mapping to no family"
        )
        if deliberately_unmapped:
            print("  deliberately unmapped: " + ", ".join(f"{lab} {k:,}" for lab, k in deliberately_unmapped.most_common()))
        if no_family:
            print("  mapping to no family: " + ", ".join(f"{lab} {k:,}" for lab, k in no_family.most_common()))
    else:
        print("store labels: not used (genre_policy.STORE_SOURCED is off)")

    review_path = out.with_name(out.stem + "_review.csv")
    print(f"review rows: {len(review):,}")
    if dry_run:
        print("dry run: nothing written")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    save_tiers(out, sourced, strong, weak, meta)
    with review_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["track_id", "kind", "sourced", "guesses"])
        for row, kind, guesses in sorted(review, key=lambda x: (x[1], x[0])):
            writer.writerow([df["id"].iat[row], kind, names(int(sourced[row])), guesses])
    print(f"wrote {out} and {review_path.name}; restart the backend to load them")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build data/genre_tiers.npz under caracal/genre_policy.py.")
    ap.add_argument("--data", type=Path, default=ROOT / "data", help="the catalog's directory")
    ap.add_argument("--db", type=Path, default=None, help="defaults to <data>/caracal.sqlite3; opened read-only")
    ap.add_argument("--out", type=Path, default=None, help=f"defaults to <data>/{TIERS_FILE}")
    ap.add_argument("--dry-run", action="store_true", help="work everything out and print it; write nothing")
    args = ap.parse_args(argv)
    return build(args.data, args.db or args.data / "caracal.sqlite3", args.out or args.data / TIERS_FILE, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
