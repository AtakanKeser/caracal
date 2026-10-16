"""Playable links from MusicBrainz: the YouTube videos and Apple Music pages its editors attached.

Full playback has two lawful paths in Caracal: YouTube's embedded player for everyone and, for its
subscribers, Apple Music. YouTube's Data API charges a search 100 units of a 10,000-unit day, so a
catalog resolved by searching runs dry after a hundred songs a day; a video already known needs
only videos.list, one unit for up to fifty, to check that it is still public, embeddable and not
made for kids. MusicBrainz's editors attach such links to recordings ("free streaming",
"streaming") and to releases. This streams the core export (CC0), as extract_mb_recordings.py does,
nothing stored, and keeps the links to youtube.com and youtu.be, and to music.apple.com and
itunes.apple.com:

  data/raw/musicbrainz/recording_links.parquet   recording_mbid, site, key, link_type, url
  data/raw/musicbrainz/release_links.parquet     release_mbid, site, key, link_type, url

key: a YouTube video id; for Apple, "song:<id>" where the link names a song, else "album:<id>".

The export's tables come in alphabetical order, so the link tables arrive before the recordings,
releases and URLs they name, and only those are kept of the tens of millions.

Usage: uv run python scripts/extract_mb_links.py [--export 20261011-143401 | --path mbdump.tar.bz2]
"""

from __future__ import annotations

import argparse
import io
import json
import re
import tarfile
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from extract_mb_recordings import EXPORTS, OUT, UA, _Forward, published_sha256, read_table, stream_export

TABLES: dict[str, dict[str, tuple[int, str]]] = {
    "l_recording_url": {"link": (1, "int"), "entity0": (2, "int"), "entity1": (3, "int")},
    "l_release_url": {"link": (1, "int"), "entity0": (2, "int"), "entity1": (3, "int")},
    "link": {"id": (0, "int"), "link_type": (1, "int")},
    "link_type": {"id": (0, "int"), "name": (6, "str")},
    "recording": {"id": (0, "int"), "gid": (1, "str")},
    "release": {"id": (0, "int"), "gid": (1, "str")},
    "url": {"id": (0, "int"), "url": (2, "str")},
}
LINKS = ("l_recording_url", "l_release_url")
YOUTUBE = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#]*&)?v=|embed/|shorts/|v/)|youtu\.be/)([\w-]{11})")
APPLE = re.compile(r"(?:music|itunes)\.apple\.com/.*?/(album|song)/(?:[^/?#]*/)?(?:id)?(\d+)(?:\?(?:[^#]*&)?i=(\d+))?")
SITE_HOSTS = re.compile(r"youtube\.com|youtu\.be|music\.apple\.com|itunes\.apple\.com")


def site_and_key(url: str) -> tuple[str, str] | None:
    """("youtube", video id) or ("apple_music", "song:<id>" / "album:<id>"), or None for anything else
    (a channel, a playlist, a page of another site)."""
    if m := YOUTUBE.search(url):
        return "youtube", m.group(1)
    if m := APPLE.search(url):
        kind, number, song = m.groups()
        if song:
            return "apple_music", f"song:{song}"
        return "apple_music", f"{kind}:{number}"
    return None


class Linker:
    """The link tables kept whole (three integers a row), then of the rest only what they name."""

    def __init__(self) -> None:
        self.links: dict[str, list[pd.DataFrame]] = {t: [] for t in LINKS}
        self.link_type: dict[int, int] = {}
        self.type_name: dict[int, str] = {}
        self.gid: dict[str, pd.Series] = {}
        self.urls: pd.Series | None = None
        self.done: set[str] = set()
        self.rows: dict[str, int] = {}

    def needed(self, table: str) -> np.ndarray:
        if table == "link":
            frames = [f["link"] for t in LINKS for f in self.links[t]]
        elif table == "url":
            frames = [f["entity1"] for t in LINKS for f in self.links[t]]
        else:
            frames = [f["entity0"] for f in self.links["l_recording_url" if table == "recording" else "l_release_url"]]
        return np.unique(np.concatenate([f.to_numpy() for f in frames])) if frames else np.zeros(0, dtype=np.int64)

    def feed(self, table: str, fh, progress=None) -> None:
        if table not in LINKS and not set(LINKS) <= self.done:
            raise SystemExit(f"{table} came before the link tables: the export's order is alphabetical")
        keep = None if table in LINKS or table == "link_type" else self.needed(table)
        kept: list[pd.DataFrame] = []
        n = 0
        for chunk in read_table(fh, table, tables=TABLES):
            n += len(chunk)
            if keep is not None:
                chunk = chunk[np.isin(chunk.iloc[:, 0].to_numpy(), keep)]
            if table == "url":
                chunk = chunk[chunk["url"].str.contains(SITE_HOSTS, na=False)]
            kept.append(chunk)
            if progress and n % 5_000_000 < len(chunk):
                progress(table, n)
        self.rows[table] = n
        df = pd.concat(kept, ignore_index=True) if kept else pd.DataFrame(columns=list(TABLES[table]))
        if table in LINKS:
            self.links[table].append(df)
        elif table == "link":
            self.link_type = dict(zip(df["id"], df["link_type"], strict=True))
        elif table == "link_type":
            self.type_name = dict(zip(df["id"], df["name"], strict=True))
        elif table in ("recording", "release"):
            self.gid[table] = df.set_index("id")["gid"]
        elif table == "url":
            self.urls = df.set_index("id")["url"]
        self.done.add(table)

    def table_of(self, links: str, entity: str) -> pd.DataFrame:
        empty = pd.DataFrame(columns=["link", "entity0", "entity1"])
        df = pd.concat(self.links[links], ignore_index=True) if self.links[links] else empty
        urls = self.urls if self.urls is not None else pd.Series(dtype=object)
        df = df.assign(url=df["entity1"].map(urls)).dropna(subset=["url"])
        parsed = df["url"].map(site_and_key)
        df = df[parsed.notna()].assign(site=parsed[parsed.notna()].str[0], key=parsed[parsed.notna()].str[1])
        df[f"{entity}_mbid"] = df["entity0"].map(self.gid.get(entity, pd.Series(dtype=object)))
        df["link_type"] = df["link"].map(self.link_type).map(self.type_name).fillna("")
        df = df.dropna(subset=[f"{entity}_mbid"]).drop_duplicates([f"{entity}_mbid", "site", "key"])
        return df[[f"{entity}_mbid", "site", "key", "link_type", "url"]].reset_index(drop=True)


def reduce_tar(stream, linker: Linker, log=print) -> None:
    t0 = time.time()
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for member in tar:
            name = member.name.split("/", 1)[-1] if member.name.startswith("mbdump/") else member.name
            if member.isfile() and member.name.startswith("mbdump/") and name in TABLES:
                fh = io.BufferedReader(_Forward(tar.extractfile(member)), buffer_size=1 << 20)
                linker.feed(name, fh, lambda t, n: log(f"  {t}: {n:,} rows, {time.time() - t0:.0f}s"))
                log(f"{name}: {linker.rows[name]:,} rows, {time.time() - t0:.0f}s")
    missing = set(TABLES) - linker.done
    if missing:
        raise SystemExit(f"the export is missing {sorted(missing)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--path", type=Path, help="a local mbdump.tar.bz2 (or an uncompressed .tar)")
    ap.add_argument("--export", help="an export directory such as 20261011-143401 (default: LATEST)")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    url, expected = None, ""
    if args.path is None:
        directory = args.export or httpx.get(f"{EXPORTS}/LATEST", headers={"User-Agent": UA}, timeout=60).text.strip()
        url = f"{EXPORTS}/{directory}/mbdump.tar.bz2"
        expected = published_sha256(directory)
        print(f"streaming {url}\nexpected SHA-256 {expected}", flush=True)
    t0 = time.time()
    linker = Linker()
    stream, finish = stream_export(url, args.path)
    reduce_tar(stream, linker, log=lambda s: print(s, flush=True))
    digest = finish()
    if expected and digest != expected:
        raise SystemExit(f"checksum mismatch: got {digest}, expected {expected}; nothing written")
    args.out.mkdir(parents=True, exist_ok=True)
    counts = {}
    for links, entity in (("l_recording_url", "recording"), ("l_release_url", "release")):
        df = linker.table_of(links, entity)
        df.to_parquet(args.out / f"{entity}_links.parquet", index=False, compression="zstd")
        counts[entity] = {site: int(n) for site, n in df["site"].value_counts().items()}
        counts[entity]["types"] = {t: int(n) for t, n in df["link_type"].value_counts().head(8).items()}
    manifest = {
        "source": url or str(args.path),
        "sha256": digest,
        "extracted": datetime.now(UTC).strftime("%Y-%m-%d"),
        "seconds": round(time.time() - t0),
        "rows": linker.rows,
        "links": counts,
    }
    (args.out / "links.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
