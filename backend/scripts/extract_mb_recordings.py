"""Reduce the MusicBrainz core export to one row of facts per recording.

The canonical dump says which recording stands for each song, but it carries no dates, lengths or
version notes. Those are in the full database export, mbdump.tar.bz2 (CC0, 7.6 GB on 2026-10-11).
This reads the export as a stream, so the archive never sits on disk: curl downloads it, a thread
hashes the bytes on their way to bzip2, and the tables are reduced as they come out. The result is
written only if the archive's SHA-256 matches the one MetaBrainz publishes beside it.

Output, data/raw/musicbrainz/recording_facts.parquet, one row per recording:

  recording_mbid   its MBID
  first_date       the earliest release it appears on, any status (yyyymmdd, 00 for an unknown
                   month or day; 0 when no release has a date)
  first_release    the same without bootlegs and cancelled or expunged releases: a bootleg is dated
                   as its sleeve says, and "Newport Complete, 1963-1965" put "Like a Rolling Stone"
                   in 1963. Releases without a status count, as many early ones have none.
  first_official   the same over official releases
  releases         how many release tracks it appears on, capped at 65535
  official         how many of those are on official releases
  rg_flags         the release-group secondary types it appears on and off (caracal.versions.rg_bit)
  work_flags       attributes of its recording-of-work links (caracal.versions.work_bit)
  length_ms        its length, 0 when unknown
  comment          its disambiguation, "" when it has none
  video            whether it is a video
  language         the language most of its releases' tracklists are written in (ISO 639-3), "" when
                   no release says; "mul" (several) and "zxx" (none) do not count. It is what the
                   titles are written in: near what is sung, not the same. On a tie, the lower id.
  language_share   the share of its releases with a language that say that one, in percent

and recording_facts.json beside it: the export it came from, its checksum and row counts. Only
core tables are read. The derived export (tags, ratings, annotations) is CC BY-NC-SA and is never
downloaded.

Usage:
  uv run python scripts/extract_mb_recordings.py                       # the latest export
  uv run python scripts/extract_mb_recordings.py --path mbdump.tar.bz2  # a local copy, or a .tar
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
import tarfile
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from caracal.versions import RG_TYPES, WORK_ATTRS, rg_bit, work_bit

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "raw" / "musicbrainz"
EXPORTS = "https://data.metabrainz.org/pub/musicbrainz/data/fullexport"
UA = "Caracal/0.1 ( https://github.com/AtakanKeser/caracal )"
CHUNK = 1_000_000
CAP = np.iinfo(np.uint16).max
NOT_RELEASED = {"bootleg", "cancelled", "expunged"}  # release statuses whose date is no first release

# The columns read from each table, by position in admin/sql/CreateTables.sql of musicbrainz-server:
# "int" is NOT NULL, "nint" may be NULL (\N), "str" is text.
TABLES: dict[str, dict[str, tuple[int, str]]] = {
    "l_recording_work": {"link": (1, "int"), "recording": (2, "int")},
    "link_attribute": {"link": (0, "int"), "attribute_type": (1, "int")},
    "link_attribute_type": {"id": (0, "int"), "name": (5, "str")},
    "medium": {"id": (0, "int"), "release": (1, "int")},
    "recording": {"id": (0, "int"), "gid": (1, "str"), "length": (4, "nint"), "comment": (5, "str"), "video": (8, "str")},
    "release": {"id": (0, "int"), "release_group": (4, "int"), "status": (5, "nint"), "language": (7, "nint")},
    "language": {"id": (0, "int"), "name": (4, "str"), "iso_code_3": (6, "str")},
    "release_country": {"release": (0, "int"), "year": (2, "nint"), "month": (3, "nint"), "day": (4, "nint")},
    "release_group_secondary_type": {"id": (0, "int"), "name": (1, "str")},
    "release_group_secondary_type_join": {"release_group": (0, "int"), "secondary_type": (1, "int")},
    "release_status": {"id": (0, "int"), "name": (1, "str")},
    "release_unknown_country": {"release": (0, "int"), "year": (1, "nint"), "month": (2, "nint"), "day": (3, "nint")},
    "track": {"recording": (2, "int"), "medium": (3, "int")},
}
# what a track needs before it can be reduced; the export's alphabetical order brings all of it first
TRACK_NEEDS = set(TABLES) - {"track", "l_recording_work", "link_attribute", "link_attribute_type", "recording", "language"}
NO_LANGUAGE = {"mul", "zxx"}  # several languages, no linguistic content: neither says which one
_ESCAPE = re.compile(r"\\(.)")
_UNESCAPED = {"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}


def read_table(fh, table: str, chunksize: int = CHUNK, tables: dict | None = None):
    """A table of the export (PostgreSQL COPY text: tab-separated, \\N for NULL) in named chunks;
    `tables` gives the columns to read (TABLES by default)."""
    order = sorted((tables or TABLES)[table].items(), key=lambda kv: kv[1][0])
    dtype = {pos: {"int": np.int64, "nint": np.float64, "str": object}[kind] for _, (pos, kind) in order}
    try:
        reader = pd.read_csv(
            fh,
            sep="\t",
            header=None,
            usecols=[pos for _, (pos, _) in order],
            dtype=dtype,
            quoting=csv.QUOTE_NONE,
            na_values=["\\N"],
            keep_default_na=False,
            chunksize=chunksize,
            encoding="utf-8",
            encoding_errors="replace",
        )
    except pd.errors.EmptyDataError:
        return
    for chunk in reader:
        chunk.columns = [name for name, _ in order]
        yield chunk


class _Forward(io.RawIOBase):
    """A member of a streamed tar as a plain readable stream: pandas asks whether it can seek, and
    tarfile's stream objects cannot answer."""

    def __init__(self, fh):
        self.fh = fh

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        data = self.fh.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


def unescape(text: str) -> str:
    return _ESCAPE.sub(lambda m: _UNESCAPED.get(m.group(1), m.group(1)), text) if "\\" in text else text


def as_date(year: pd.Series, month: pd.Series, day: pd.Series) -> np.ndarray:
    """yyyymmdd with 00 for an unknown month or day, 0 for an unknown year."""
    y, m, d = (s.fillna(0).to_numpy(np.int64) for s in (year, month, day))
    return np.where(y > 0, y * 10000 + m * 100 + d, 0).astype(np.int32)


def min_into(target: np.ndarray, idx: np.ndarray, values: np.ndarray) -> None:
    """target[i] = the smallest non-zero value for i, among what it holds and what is offered."""
    keep = values > 0
    if not keep.any():
        return
    s = pd.Series(values[keep]).groupby(idx[keep]).min()
    at, new = s.index.to_numpy(), s.to_numpy()
    held = target[at]
    target[at] = np.where((held == 0) | (new < held), new, held)


def count_into(target: np.ndarray, idx: np.ndarray) -> None:
    at, n = np.unique(idx, return_counts=True)
    target[at] = np.minimum(target[at].astype(np.int64) + n, CAP)


class Reducer:
    """Takes the export's tables in whatever order they come and keeps only what the facts need."""

    def __init__(self, tmp: Path):
        self.rows: Counter[str] = Counter()
        self.done: set[str] = set()
        self.parts: dict[str, list[tuple[np.ndarray, ...]]] = defaultdict(list)
        self.names: dict[str, dict[int, str]] = defaultdict(dict)
        self.tmp = tmp
        self.writer: pq.ParquetWriter | None = None
        self.size = 0  # per-recording arrays cover ids below this
        self.first_date = np.zeros(0, np.int32)
        self.first_release = np.zeros(0, np.int32)
        self.first_official = np.zeros(0, np.int32)
        self.releases = np.zeros(0, np.uint16)
        self.official = np.zeros(0, np.uint16)
        self.rg_flags = np.zeros(0, np.uint16)
        self.work_flags = np.zeros(0, np.uint8)
        self.lookups: dict[str, np.ndarray] | None = None
        self.deferred: list[tuple[np.ndarray, np.ndarray]] = []

    def feed(self, table: str, fh, progress=None) -> None:
        for chunk in read_table(fh, table):
            self.rows[table] += len(chunk)
            getattr(self, f"_{table}")(chunk)
            if progress:
                progress(table, self.rows[table])
        self.done.add(table)

    # tables kept as id pairs until what they join with has arrived
    def _l_recording_work(self, c):
        self.parts["rec_link"].append((c["recording"].to_numpy(np.int32), c["link"].to_numpy(np.int32)))

    def _link_attribute(self, c):
        self.parts["link_attr"].append((c["link"].to_numpy(np.int32), c["attribute_type"].to_numpy(np.int32)))

    def _medium(self, c):
        self.parts["medium"].append((c["id"].to_numpy(np.int32), c["release"].to_numpy(np.int32)))

    def _release(self, c):
        status = c["status"].fillna(0).to_numpy(np.int32)
        language = c["language"].fillna(0).to_numpy(np.int32)
        self.parts["release"].append((c["id"].to_numpy(np.int32), c["release_group"].to_numpy(np.int32), status, language))

    def _release_country(self, c):
        self.parts["date"].append((c["release"].to_numpy(np.int32), as_date(c["year"], c["month"], c["day"])))

    _release_unknown_country = _release_country

    def _release_group_secondary_type_join(self, c):
        self.parts["rg_type"].append((c["release_group"].to_numpy(np.int32), c["secondary_type"].to_numpy(np.int32)))

    # small vocabularies
    def _link_attribute_type(self, c):
        self.names["attr"].update(zip(c["id"].tolist(), c["name"].str.lower().tolist(), strict=True))

    def _release_group_secondary_type(self, c):
        self.names["rg_type"].update(zip(c["id"].tolist(), c["name"].str.lower().tolist(), strict=True))

    def _language(self, c):
        codes = c["iso_code_3"].fillna("").str.strip().tolist()
        self.names["language"].update(zip(c["id"].tolist(), codes, strict=True))
        self.names["language_name"].update(zip(codes, c["name"].fillna("").tolist(), strict=True))

    def _release_status(self, c):
        self.names["status"].update(zip(c["id"].tolist(), c["name"].str.lower().tolist(), strict=True))

    def _recording(self, c):
        ids = c["id"].to_numpy(np.int32)
        self.grow(int(ids.max()) + 1)
        batch = pa.table(
            {
                "id": ids,
                "recording_mbid": c["gid"].astype(str).to_numpy(),
                "length_ms": c["length"].fillna(0).to_numpy(np.int32),
                "comment": c["comment"].fillna("").map(unescape).to_numpy(),
                "video": (c["video"] == "t").to_numpy(),
            }
        )
        if self.writer is None:
            self.writer = pq.ParquetWriter(self.tmp, batch.schema, compression="zstd")
        self.writer.write_table(batch)

    def _track(self, c):
        rec, med = c["recording"].to_numpy(np.int32), c["medium"].to_numpy(np.int32)
        if TRACK_NEEDS <= self.done:
            self.reduce_tracks(rec, med)
        else:
            self.deferred.append((rec, med))

    def grow(self, size: int) -> None:
        if size <= self.size:
            return
        size = max(size, self.size + self.size // 4)  # ids arrive rising: grow by a quarter, not per chunk
        for name in ("first_date", "first_release", "first_official", "releases", "official", "rg_flags", "work_flags"):
            old = getattr(self, name)
            new = np.zeros(size, old.dtype)
            new[: len(old)] = old
            setattr(self, name, new)
        self.size = size

    def build_lookups(self) -> dict[str, np.ndarray]:
        """Per medium its release; per release its earliest date, whether it is official, and its
        release group's secondary types as on/off bits."""
        med_id, med_rel = (np.concatenate(x) for x in zip(*self.parts.pop("medium", []), strict=True))
        rel_id, rel_rg, rel_status, rel_lang = (np.concatenate(x) for x in zip(*self.parts.pop("release", []), strict=True))
        n_rel = int(rel_id.max()) + 1
        medium_release = np.zeros(int(med_id.max()) + 1, np.int32)
        medium_release[med_id] = med_rel

        date = np.zeros(n_rel, np.int32)
        if self.parts.get("date"):
            d_rel, d_val = (np.concatenate(x) for x in zip(*self.parts.pop("date"), strict=True))
            inside = d_rel < n_rel
            min_into(date, d_rel[inside], d_val[inside])

        official_ids = [i for i, n in self.names["status"].items() if n == "official"]
        official = np.zeros(n_rel, bool)
        official[rel_id] = np.isin(rel_status, official_ids)
        unreleased_ids = [i for i, n in self.names["status"].items() if n in NOT_RELEASED]
        released = np.zeros(n_rel, bool)
        released[rel_id] = ~np.isin(rel_status, unreleased_ids)

        has_type = np.zeros(int(rel_rg.max()) + 1, np.uint16)  # per release group, bit k: has RG_TYPES[k]
        if self.parts.get("rg_type"):
            rg, typ = (np.concatenate(x) for x in zip(*self.parts.pop("rg_type"), strict=True))
            for tid, name in self.names["rg_type"].items():
                if name in RG_TYPES:
                    hit = (typ == tid) & (rg < len(has_type))
                    np.bitwise_or.at(has_type, rg[hit], np.uint16(1 << RG_TYPES.index(name)))
        present = has_type[rel_rg]
        flags = np.zeros(len(rel_id), np.uint16)
        for k, kind in enumerate(RG_TYPES):
            on = ((present >> k) & 1).astype(bool)
            flags |= np.where(on, rg_bit(kind), rg_bit(kind, on=False)).astype(np.uint16)
        rg_flags = np.zeros(n_rel, np.uint16)
        rg_flags[rel_id] = flags
        language = np.zeros(n_rel, np.uint16)
        language[rel_id] = rel_lang
        return {
            "medium_release": medium_release,
            "date": date,
            "official": official,
            "released": released,
            "rg_flags": rg_flags,
            "language": language,
        }

    def reduce_tracks(self, rec: np.ndarray, med: np.ndarray) -> None:
        if self.lookups is None:
            self.lookups = self.build_lookups()
        lk = self.lookups
        self.grow(int(rec.max()) + 1)
        known = med < len(lk["medium_release"])
        rel = np.where(known, lk["medium_release"][np.where(known, med, 0)], 0)
        inside = rel < len(lk["date"])
        rel = np.where(inside, rel, 0)
        date, off, out, flags = lk["date"][rel], lk["official"][rel], lk["released"][rel], lk["rg_flags"][rel]
        min_into(self.first_date, rec, date)
        min_into(self.first_release, rec[out], date[out])
        min_into(self.first_official, rec[off], date[off])
        count_into(self.releases, rec)
        count_into(self.official, rec[off])
        np.bitwise_or.at(self.rg_flags, rec, flags)
        lang = lk["language"][rel]
        said = lang > 0
        self.parts["rec_lang"].append((rec[said], lang[said]))

    def languages(self) -> tuple[np.ndarray, np.ndarray]:
        """Per recording id, the language most of its releases say (an id into the language table)
        and the share of its releases with a language that say it, in percent."""
        language, share = np.zeros(self.size, np.uint16), np.zeros(self.size, np.uint8)
        if not self.parts.get("rec_lang"):
            return language, share
        rec, lang = (np.concatenate(x) for x in zip(*self.parts.pop("rec_lang"), strict=True))
        counted = ~np.isin(lang, [i for i, code in self.names["language"].items() if code in NO_LANGUAGE])
        keys, counts = np.unique((rec[counted].astype(np.int64) << 16) | lang[counted], return_counts=True)
        del rec, lang, counted
        if not len(keys):
            return language, share
        recs, langs = (keys >> 16).astype(np.int64), (keys & 0xFFFF).astype(np.uint16)
        starts = np.flatnonzero(np.r_[True, recs[1:] != recs[:-1]])  # keys sort by recording, then language
        group = np.repeat(np.arange(len(starts)), np.diff(np.r_[starts, len(recs)]))
        top = np.flatnonzero(counts == np.maximum.reduceat(counts, starts)[group])
        pick = top[np.unique(group[top], return_index=True)[1]]  # each recording's first most counted
        language[recs[pick]] = langs[pick]
        share[recs[pick]] = np.round(100 * counts[pick] / np.add.reduceat(counts, starts)).astype(np.uint8)
        return language, share

    def finish(self, out: Path) -> int:
        """Reduce what had to wait, add the work-link attributes and write the facts. Returns rows."""
        for rec, med in self.deferred:
            self.reduce_tracks(rec, med)
        self.deferred.clear()
        if self.parts.get("rec_link") and self.parts.get("link_attr"):
            rec, link = (np.concatenate(x) for x in zip(*self.parts.pop("rec_link"), strict=True))
            la_link, la_type = (np.concatenate(x) for x in zip(*self.parts.pop("link_attr"), strict=True))
            link_bits = np.zeros(int(max(link.max(), la_link.max())) + 1, np.uint8)
            for tid, name in self.names["attr"].items():
                if name in WORK_ATTRS:
                    np.bitwise_or.at(link_bits, la_link[la_type == tid], np.uint8(work_bit(name)))
            self.grow(int(rec.max()) + 1)
            np.bitwise_or.at(self.work_flags, rec, link_bits[link])
        if self.writer is None:
            raise SystemExit("the export held no recording table")
        self.writer.close()
        language, share = self.languages()
        code_of = np.full(max(self.names["language"], default=0) + 1, "", dtype=object)
        for i, code in self.names["language"].items():
            code_of[i] = code
        self.language_counts: Counter[str] = Counter()
        written = 0
        with pq.ParquetWriter(out, self.schema(), compression="zstd") as w:
            for batch in pq.ParquetFile(self.tmp).iter_batches(batch_size=CHUNK):
                ids = batch.column("id").to_numpy()
                codes = code_of[language[ids]]
                self.language_counts.update(codes[codes != ""].tolist())
                w.write_table(
                    pa.table(
                        {
                            "recording_mbid": batch.column("recording_mbid"),
                            "first_date": self.first_date[ids],
                            "first_release": self.first_release[ids],
                            "first_official": self.first_official[ids],
                            "releases": self.releases[ids],
                            "official": self.official[ids],
                            "rg_flags": self.rg_flags[ids],
                            "work_flags": self.work_flags[ids],
                            "length_ms": batch.column("length_ms"),
                            "comment": batch.column("comment"),
                            "video": batch.column("video"),
                            "language": pa.array(codes, type=pa.string()),
                            "language_share": share[ids],
                        },
                        schema=self.schema(),
                    )
                )
                written += len(ids)
        self.tmp.unlink()
        return written

    @staticmethod
    def schema() -> pa.Schema:
        return pa.schema(
            [
                ("recording_mbid", pa.string()),
                ("first_date", pa.int32()),
                ("first_release", pa.int32()),
                ("first_official", pa.int32()),
                ("releases", pa.uint16()),
                ("official", pa.uint16()),
                ("rg_flags", pa.uint16()),
                ("work_flags", pa.uint8()),
                ("length_ms", pa.int32()),
                ("comment", pa.string()),
                ("video", pa.bool_()),
                ("language", pa.string()),
                ("language_share", pa.uint8()),
            ]
        )


def reduce_tar(stream, reducer: Reducer, log=print) -> dict[str, str]:
    """Feed every table the facts need from an uncompressed tar stream; returns the export's notes
    (TIMESTAMP, SCHEMA_SEQUENCE...)."""
    notes: dict[str, str] = {}
    t0 = time.time()

    def progress(table, n):
        log(f"  {table}: {n:,} rows, {time.time() - t0:.0f}s")

    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for member in tar:
            if not member.isfile():
                continue
            name = member.name.split("/", 1)[-1] if member.name.startswith("mbdump/") else member.name
            fh = tar.extractfile(member)
            if member.name.startswith("mbdump/") and name in TABLES:
                reducer.feed(name, io.BufferedReader(_Forward(fh), buffer_size=1 << 20), progress)
                log(f"{name}: {reducer.rows[name]:,} rows, {time.time() - t0:.0f}s")
            elif "/" not in member.name and member.size < 4096:
                notes[member.name] = fh.read().decode("utf-8", "replace").strip()
    missing = set(TABLES) - reducer.done
    if missing:
        raise SystemExit(f"the export is missing {sorted(missing)}")
    return notes


def published_sha256(directory: str) -> str:
    text = httpx.get(f"{EXPORTS}/{directory}/SHA256SUMS", headers={"User-Agent": UA}, timeout=60).text
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == "mbdump.tar.bz2":
            return parts[0].lower()
    raise SystemExit("SHA256SUMS has no line for mbdump.tar.bz2")


def stream_export(url: str | None, path: Path | None):
    """(an uncompressed tar stream, a function that returns the compressed bytes' SHA-256 once the
    stream has been read to its end). bzip2 runs in its own process and the download in another."""
    sha = hashlib.sha256()
    if path is not None and path.suffix != ".bz2":
        fh = path.open("rb")
        return fh, lambda: (fh.close(), "")[1]
    source = (
        subprocess.Popen(["curl", "-sS", "-f", "-A", UA, url], stdout=subprocess.PIPE)
        if url
        else subprocess.Popen(["cat", str(path)], stdout=subprocess.PIPE)
    )
    bunzip = subprocess.Popen(["bzip2", "-dc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def pump():
        while block := source.stdout.read(1 << 20):
            sha.update(block)
            bunzip.stdin.write(block)
        bunzip.stdin.close()

    pumping = threading.Thread(target=pump, daemon=True)
    pumping.start()

    def finish() -> str:
        while bunzip.stdout.read(1 << 20):  # what follows the tar's end, so nothing upstream is cut short
            pass
        pumping.join()
        if source.wait() != 0 or bunzip.wait() != 0:
            raise SystemExit(f"download or decompression failed ({source.returncode}, {bunzip.returncode})")
        return sha.hexdigest()

    return bunzip.stdout, finish


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--path", type=Path, help="a local mbdump.tar.bz2 (or an uncompressed .tar)")
    ap.add_argument("--export", help="an export directory such as 20261011-143401 (default: LATEST)")
    ap.add_argument("--out", type=Path, default=OUT / "recording_facts.parquet")
    args = ap.parse_args()

    url, expected = None, ""
    if args.path is None:
        directory = args.export or httpx.get(f"{EXPORTS}/LATEST", headers={"User-Agent": UA}, timeout=60).text.strip()
        url = f"{EXPORTS}/{directory}/mbdump.tar.bz2"
        expected = published_sha256(directory)
        print(f"streaming {url}\nexpected SHA-256 {expected}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    partial = args.out.with_name(args.out.name + ".partial")
    reducer = Reducer(args.out.with_name(args.out.name + ".recordings.tmp"))
    t0 = time.time()
    stream, finish = stream_export(url, args.path)
    notes = reduce_tar(stream, reducer, log=lambda s: print(s, flush=True))
    digest = finish()
    if expected and digest != expected:
        reducer.tmp.unlink(missing_ok=True)
        raise SystemExit(f"checksum mismatch: got {digest}, expected {expected}; nothing written")
    written = reducer.finish(partial)
    partial.replace(args.out)
    manifest = {
        "source": url or str(args.path),
        "sha256": digest,
        "notes": notes,
        "rows": dict(reducer.rows),
        "recordings": written,
        "languages": {
            code: {"name": reducer.names["language_name"].get(code, ""), "recordings": n}
            for code, n in reducer.language_counts.most_common(60)
        },
        "seconds": round(time.time() - t0),
    }
    args.out.with_suffix(".json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {written:,} recordings to {args.out} in {time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
