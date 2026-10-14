"""The MusicBrainz data the catalog rebuild reads, and loaders for the parts of it a step needs.

  canonical dump    data/raw/musicbrainz/canonical_musicbrainz_data.csv, one row per canonical
                    recording, and the archive it came in, which also holds
                    canonical_recording_redirect.csv: the recordings folded into each canonical one
  recording facts   data/raw/musicbrainz/recording_facts.parquet, one row per recording of the full
                    export (scripts/extract_mb_recordings.py)

All of it is under data/, which is never committed.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from caracal.config import ROOT
from caracal.versions import Facts, Version, split_group

MB_DIR = ROOT / "data" / "raw" / "musicbrainz"
DUMP = MB_DIR / "canonical_musicbrainz_data.csv"
ARCHIVE = MB_DIR / "musicbrainz-canonical-dump-20260917-080002.tar.zst"
REDIRECT = "musicbrainz-canonical-dump-20260917-080002/canonical/canonical_recording_redirect.csv"
FACTS = MB_DIR / "recording_facts.parquet"


def redirect_frame(canonical: Iterable[str], archive: Path = ARCHIVE, member: str = REDIRECT) -> pd.DataFrame:
    """(canonical, recording_mbid) for the recordings the canonical dump folds into each of these,
    read straight from its archive; a frame, which holds millions of them where lists could not."""
    wanted = set(canonical)
    parts = []
    with subprocess.Popen(["tar", "-xOf", str(archive), member], stdout=subprocess.PIPE) as proc:
        for chunk in pd.read_csv(
            proc.stdout, chunksize=1_000_000, dtype=str, usecols=["recording_mbid", "canonical_recording_mbid"]
        ):
            parts.append(chunk[chunk["canonical_recording_mbid"].isin(wanted)])
    if proc.returncode:
        raise RuntimeError(f"could not read {member} from {archive}")
    found = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["recording_mbid", "canonical_recording_mbid"])
    return found.rename(columns={"canonical_recording_mbid": "canonical"})[["canonical", "recording_mbid"]]


def redirect_members(canonical: Iterable[str], archive: Path = ARCHIVE, member: str = REDIRECT) -> dict[str, list[str]]:
    """The recordings the canonical dump folds into each of these, read straight from its archive."""
    out: dict[str, list[str]] = {}
    for canon, rec in redirect_frame(canonical, archive, member).itertuples(index=False):
        out.setdefault(canon, []).append(rec)
    return out


def load_facts(mbids: Iterable[str], path: Path = FACTS) -> dict[str, Facts]:
    df = pq.read_table(path, filters=[("recording_mbid", "in", sorted(set(mbids)))]).to_pandas()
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
            language=getattr(r, "language", "") or "",
            language_share=int(getattr(r, "language_share", 0) or 0),
        )
        for r in df.itertuples()
    }


def load_groups(canonical: Iterable[str]) -> dict[str, list[Version]]:
    """Each canonical recording's group, split by version (caracal.versions.split_group)."""
    canonical = set(canonical)
    members = redirect_members(canonical)
    facts = load_facts(canonical | {m for ms in members.values() for m in ms})
    return {c: split_group(c, members.get(c, []), facts) for c in canonical}
