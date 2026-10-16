"""The rebuilt catalog's records with the playable links MusicBrainz knows for them.

scripts/extract_mb_links.py keeps the YouTube videos and Apple Music pages MusicBrainz's editors
attached to recordings and releases. A record is a canonical group's version (build_mb_catalog.py),
and a link on any of the group's recordings belongs to the record only when that recording is the
same version: a live video stays off the studio record. The version is read as the build reads it,
from the recording's comment, work link and release groups (caracal.versions.version_of), and from
the group's title where that names one. A release's links go to the records whose representative
release it is.

Output: data/mb/record_links.parquet (id, site, key, link_type, via) beside the catalog, and a
report of how many records, and how many of the most listened, have a YouTube video or an Apple
Music song to start from.

Usage: uv run python scripts/map_record_links.py [--mb data/mb]
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
from build_mb_catalog import classify, record_id

from caracal.mbdata import FACTS, redirect_frame
from caracal.versions import title_version

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RAW = DATA / "raw" / "musicbrainz"


def record_links(catalog: pd.DataFrame, groups: pd.DataFrame, facts: pd.DataFrame, links: pd.DataFrame) -> pd.DataFrame:
    """Recording links (recording_mbid, site, key, link_type) as the records they play.

    catalog: id, canonical_mbid, name; groups: canonical, recording_mbid (every member, the
    canonical included); facts: recording_mbid, comment, work_flags, rg_flags."""
    linked = links.merge(groups, on="recording_mbid", how="inner")
    linked = linked.merge(facts[["recording_mbid", "comment", "work_flags", "rg_flags"]], on="recording_mbid", how="left")
    linked[["work_flags", "rg_flags"]] = linked[["work_flags", "rg_flags"]].fillna(0)
    linked["comment"] = linked["comment"].fillna("")
    linked["version"] = classify(linked)
    # the group's title names a version for every recording nothing else gave one (versions_table)
    titles = catalog.drop_duplicates("canonical_mbid").set_index("canonical_mbid")["name"]
    named = linked["canonical"].map(titles).fillna("").map(title_version)
    linked["version"] = linked["version"].where((linked["version"] != "original") | (named == "original"), named)
    linked["id"] = [record_id(c, v) for c, v in zip(linked["canonical"], linked["version"], strict=True)]
    linked = linked[linked["id"].isin(set(catalog["id"]))]
    return linked.assign(via="recording")[["id", "site", "key", "link_type", "via"]].drop_duplicates(["id", "site", "key"])


def release_links(catalog: pd.DataFrame, links: pd.DataFrame) -> pd.DataFrame:
    """Release links as the records whose representative release they are on."""
    joined = catalog[["id", "release_mbid"]].merge(links, on="release_mbid", how="inner")
    return joined.assign(via="release")[["id", "site", "key", "link_type", "via"]].drop_duplicates(["id", "site", "key"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mb", type=Path, default=DATA / "mb")
    args = ap.parse_args()
    catalog = pd.read_parquet(args.mb / "catalog.parquet", columns=["id", "canonical_mbid", "name", "release_mbid", "listeners"])
    rec = pd.read_parquet(RAW / "recording_links.parquet", columns=["recording_mbid", "site", "key", "link_type"])
    canon = set(catalog["canonical_mbid"])
    members = redirect_frame(canon)  # canonical, recording_mbid
    groups = pd.concat([pd.DataFrame({"canonical": list(canon), "recording_mbid": list(canon)}), members], ignore_index=True)
    groups = groups[groups["recording_mbid"].isin(set(rec["recording_mbid"]))]
    facts = pq.read_table(
        FACTS,
        columns=["recording_mbid", "comment", "work_flags", "rg_flags"],
        filters=[("recording_mbid", "in", sorted(set(groups["recording_mbid"])))],
    ).to_pandas()
    by_recording = record_links(catalog, groups, facts, rec)
    rel = pd.read_parquet(RAW / "release_links.parquet", columns=["release_mbid", "site", "key", "link_type"])
    by_release = release_links(catalog, rel)
    out = pd.concat([by_recording, by_release], ignore_index=True).drop_duplicates(["id", "site", "key"])
    out.to_parquet(args.mb / "record_links.parquet", index=False, compression="zstd")

    def share(site: str, frame: pd.DataFrame, top: int | None = None) -> str:
        pool = catalog.nlargest(top, "listeners") if top else catalog
        have = set(frame.loc[frame["site"] == site, "id"])
        return f"{pool['id'].isin(have).mean():.1%}"

    print(f"{len(out):,} links for {out['id'].nunique():,} of {len(catalog):,} records -> {args.mb / 'record_links.parquet'}")
    songs = out[(out["site"] == "apple_music") & out["key"].str.startswith("song:")]
    for label, top in (("all records", None), ("the 100,000 most listened", 100_000), ("the 10,000 most listened", 10_000)):
        own = share("youtube", by_recording, top)
        print(
            f"  {label}: a YouTube video {share('youtube', out, top)} (on its own recordings {own}), "
            f"an Apple Music song {share('apple_music', songs, top)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
