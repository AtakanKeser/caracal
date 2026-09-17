"""Listen to a song and write down what it measured. Parked: there is nothing it may listen to.

The measuring half is ours and stays: decode a clip, read tempo, key and loudness from it, and put
it in CLAP's space (Apache 2.0), where audio and English share one geometry. The audio is decoded,
measured and thrown away; only the numbers are kept, each row recording the clip it came from and
the version of everything that read it.

The listening half is the problem. The only clips this job ever had were store previews, and it
fetched each one whole into memory — 173,028 of them between 10 and 12 September 2026. Apple's
terms let a preview be "streamed only, and not downloaded, saved, cached", for promotion only
(https://performance-partners.apple.com/search-api); Deezer's allow no commercial use and no data
derived from the service (https://developers.deezer.com/termsofuse). Throwing the audio away
afterwards changes neither. iTunes had answered 11,258 requests with 429 and 5,052 with 403 by the
time the last run gave up.

So the job refuses to run until caracal.audio.LICENSED_AUDIO names a source whose licence covers
analysis, and even then it will not fetch a clip from any provider that set does not name. What
it measured before is quarantined (never loaded by caracal.audio) until it is purged.

Usage, once there is something to listen to:
  uv run --group ml --directory backend python scripts/extract_audio.py --limit 200
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from sqlalchemy import select

from caracal.audio import LICENSED_AUDIO
from caracal.catalog import get_catalog
from caracal.db import Feedback, Play, PreviewLink, Recommendation, TrackAudio, as_utc, get_session, utcnow

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

CLAP = "laion/clap-htsat-unfused"  # Apache 2.0; the MTG models are CC BY-NC-SA and cannot be used here
SAMPLE_RATE = 48_000  # what CLAP expects
DSP_VERSION = 1
PIPELINE = f"clap1-dsp{DSP_VERSION}"  # bump either and old rows stop matching, which is the point
# Consecutive provider refusals that mean the provider is down rather than the song being obscure.
# A song with no clip anywhere is an ordinary outcome — over a quarter of a million songs there will
# be long stretches of them — so it does not count towards this.
GIVE_UP_AFTER = 40


def decode(raw: bytes) -> np.ndarray:
    """One mono float32 track at 48 kHz, whatever the store sent."""
    if len(raw) < 10_000:  # a refusal page, not a song
        raise ValueError(f"clip was {len(raw)} bytes")
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        input=raw,
        capture_output=True,
    )
    if done.returncode != 0:
        raise ValueError(f"ffmpeg: {done.stderr.decode(errors='replace').strip().splitlines()[-1][:70]}")
    return np.frombuffer(done.stdout, dtype="float32")


def dsp(audio: np.ndarray) -> dict:
    """Tempo, key, loudness and brightness, from the clip alone."""
    import librosa

    if audio.size < SAMPLE_RATE:  # under a second is not a measurement
        return {"tempo": None, "key": -1, "mode": -1, "loudness": None, "rms": None, "centroid": None}
    tempo, _ = librosa.beat.beat_track(y=audio, sr=SAMPLE_RATE)
    # chroma_stft rather than chroma_cqt: on the clips tried they name the same key and it costs a
    # third as much, which over a quarter of a million songs is the difference between days
    chroma = librosa.feature.chroma_stft(y=audio, sr=SAMPLE_RATE).mean(axis=1)
    key = int(np.argmax(chroma))
    # Krumhansl's profiles, correlated against the chroma: which of the two fits better decides major or minor
    major = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
    minor = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
    rolled = np.roll(chroma, -key)
    mode = int(np.corrcoef(rolled, major)[0, 1] >= np.corrcoef(rolled, minor)[0, 1])
    rms = float(np.sqrt(np.mean(audio.astype("float64") ** 2)))
    centroid = float(librosa.feature.spectral_centroid(y=audio, sr=SAMPLE_RATE).mean())
    return {
        "tempo": float(tempo if np.isscalar(tempo) else tempo[0]),
        "key": key,
        "mode": mode,
        "loudness": float(20 * np.log10(rms)) if rms > 0 else None,
        "rms": rms,
        "centroid": centroid,
    }


class Ear:
    """CLAP, loaded once and shared: it is the slow part to start and the cheap part to run.

    Inference reads the weights and writes nothing, so several threads may listen at once; each is
    given one thread of its own inside torch, since the work is already spread across songs.
    """

    def __init__(self, threads: int = 1) -> None:
        import torch
        from transformers import ClapModel, ClapProcessor

        torch.set_num_threads(max(1, threads))
        self.torch = torch
        self.model = ClapModel.from_pretrained(CLAP).eval()
        self.proc = ClapProcessor.from_pretrained(CLAP)

    def embed(self, audio: np.ndarray) -> np.ndarray:
        inputs = self.proc(audio=audio, sampling_rate=SAMPLE_RATE, return_tensors="pt")
        with self.torch.no_grad():
            pooled = self.model.get_audio_features(**inputs).pooler_output[0].numpy()
        norm = float(np.linalg.norm(pooled))
        return (pooled / norm).astype("float16") if norm else pooled.astype("float16")


def todo_ids(session, df: pd.DataFrame, limit: int) -> list[str]:
    """Roadmap order: what listeners asked for or played, then liked, then songs with no features at
    all, then what gets recommended, then the rest of the working set."""
    done = {t for (t,) in session.execute(select(TrackAudio.track_id).where(TrackAudio.pipeline == PIPELINE))}
    known, out, seen = set(df["id"]), [], set(done)

    def add(ids) -> None:
        for tid in ids:
            if tid in known and tid not in seen and len(out) < limit:
                seen.add(tid)
                out.append(tid)

    add(t for (t,) in session.execute(select(Play.track_id).order_by(Play.started_at.desc()).limit(5000)))
    add(t for (t,) in session.execute(select(Feedback.track_id).where(Feedback.kind == "like")))
    add(df.loc[~df["has_features"]].sort_values("popularity", ascending=False)["id"])
    add(t for (t,) in session.execute(select(Recommendation.track_id).order_by(Recommendation.created_at.desc()).limit(20000)))
    add(df.sort_values("popularity", ascending=False)["id"])
    return out


PERISHABLE = {"deezer"}  # iTunes' links keep serving for months; Deezer's do not
# Measured twice: a Deezer link resolved at 11:41 was already refused at 12:10, and a link resolved
# seconds ago downloads fine with any headers at all. So the lifetime is well under half an hour,
# and five minutes is the window where reusing one is worth the risk of a wasted request.
FRESH_FOR = timedelta(minutes=5)


def preview_urls(session, ids: list[str]) -> dict[str, tuple[str, str]]:
    """Clips already found and still worth trying.

    A link is not a fact about a song, it is a fact about a moment: Deezer's stop working within the
    hour, and a run that reuses yesterday's gets a page of refusals instead of music. Those are left
    out so they are looked up again; iTunes' are kept.
    """
    found: dict[str, tuple[str, str]] = {}
    cutoff = utcnow() - FRESH_FOR
    for start in range(0, len(ids), 900):  # SQLite takes a limited number of bound parameters
        rows = session.execute(
            select(PreviewLink.track_id, PreviewLink.preview_url, PreviewLink.provider, PreviewLink.resolved_at).where(
                PreviewLink.track_id.in_(ids[start : start + 900]), PreviewLink.preview_url.is_not(None)
            )
        ).all()
        for t, url, provider, when in rows:
            if (provider or "") in PERISHABLE and (when is None or as_utc(when) < cutoff):
                continue
            found[t] = (url, provider or "?")
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--workers", type=int, default=8, help="songs in flight; each downloads, decodes and listens")
    ap.add_argument("--find", action="store_true", help="look up a clip when none is known yet")
    ap.add_argument("--country", default="us")
    ap.add_argument("--only", default="", help="listen to the track ids in this file, one per line")
    args = ap.parse_args()

    if not LICENSED_AUDIO:
        print(
            "Nothing to listen to: caracal.audio.LICENSED_AUDIO is empty. Store previews may not be\n"
            "downloaded or analysed (Apple: streamed only, promotional; Deezer: no commercial use, no\n"
            "derived data), and they were the only clips this job had. See the module docstring.",
            file=sys.stderr,
        )
        return 2

    df = pd.read_parquet(DATA / "catalog.parquet", columns=["id", "popularity", "pop_known", "has_features"])
    df = df[df["pop_known"]].reset_index(drop=True)
    catalog = get_catalog()
    session = next(get_session())
    if args.only:
        chosen = [t.strip() for t in Path(args.only).read_text().splitlines() if t.strip()]
        already = {t for (t,) in session.execute(select(TrackAudio.track_id).where(TrackAudio.pipeline == PIPELINE))}
        wanted = [t for t in chosen if t not in already]
    else:
        wanted = todo_ids(session, df, args.limit if args.find else args.limit * 20)
    cached = preview_urls(session, wanted)
    ids = wanted[: args.limit] if args.find else [t for t in wanted if t in cached][: args.limit]
    print(f"{len(ids):,} songs, {sum(1 for t in ids if t in cached):,} with a clip already known")
    if not ids:
        print("nothing to do")
        return 0

    client = httpx.Client(timeout=30.0, follow_redirects=True, headers={"User-Agent": "Caracal/1.0"})
    ear = Ear(threads=1)
    t0, times = time.time(), {"find": 0.0, "download": 0.0, "decode": 0.0, "clap": 0.0, "dsp": 0.0}
    done = failed = streak = 0

    def clip_of(tid: str) -> tuple[bytes, str] | None:
        url, provider = cached.get(tid, (None, "?"))
        if url is None:
            return None
        if provider not in LICENSED_AUDIO:
            # the second lock: a licensed source being named does not make a store preview fetchable
            raise PermissionError(f"{provider} clips may not be downloaded or analysed")
        t = time.time()
        got = client.get(url)
        times["download"] += time.time() - t
        if len(got.content) < 10_000:
            raise ValueError(f"{provider} sent {len(got.content)}B, HTTP {got.status_code}, from {url.split('/')[2][:28]}")
        return got.content, provider

    def listen(tid: str) -> tuple[str, dict | None, str]:
        """Everything one song costs, off the main thread: fetch, decode, listen, measure."""
        got = clip_of(tid)
        if got is None:
            return tid, None, "no clip"
        raw, provider = got
        t = time.time()
        audio = decode(raw)
        times["decode"] += time.time() - t
        t = time.time()
        vector = ear.embed(audio)
        times["clap"] += time.time() - t
        t = time.time()
        measured = dsp(audio)
        times["dsp"] += time.time() - t
        return (
            tid,
            {"provider": provider, "clip_seconds": len(audio) / SAMPLE_RATE, "embedding": vector.tobytes(), **measured},
            "",
        )

    # A clip is found here, in the one thread that owns the session, and handed straight to the pool:
    # Deezer's links expire in minutes, so a pass that finds them all and then downloads them all
    # arrives too late — that was tried, and seventy songs in a row came back 403. Finding is
    # serial and slow; downloading and listening are not, and they overlap with the next lookup.
    from caracal.previews import get_preview_service

    previews = get_preview_service() if args.find else None
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending: dict = {}

        def collect(block: bool) -> None:
            nonlocal done, failed, streak
            ready = [f for f in list(pending) if f.done()] if not block else list(pending)
            for future in as_completed(ready) if ready else []:
                tid = pending.pop(future, None)
                if tid is None:
                    continue
                try:
                    tid, measured, note = future.result()
                except Exception as exc:
                    failed, streak = failed + 1, streak + 1
                    # only a song with no clip at all is written down; a refused download or a
                    # timeout is this minute's problem, not this song's, and must not become a
                    # permanent verdict that stops it being tried again
                    print(f"  {tid}: {str(exc)[:88]}", flush=True)
                    continue
                if measured is None:
                    session.merge(TrackAudio(track_id=tid, pipeline=PIPELINE, ok=False, note=note))
                    failed += 1  # no clip exists: written down, and not a sign the provider is down
                    continue
                session.merge(TrackAudio(track_id=tid, pipeline=PIPELINE, ok=True, **measured))
                done, streak = done + 1, 0
                if done % 50 == 0:
                    session.commit()
                    rate = done / max(1e-9, time.time() - t0)
                    print(f"  {done:,} measured, {failed} without a clip  {rate:.1f}/s", flush=True)

        for tid in ids:
            if streak >= GIVE_UP_AFTER:
                print(f"  {streak} in a row failed; stopping. Nothing is half-written, so re-running continues.")
                break
            if tid not in cached and previews is not None:
                t = time.time()
                try:
                    # force: the preview service keeps its own cache and hands back the stored row
                    # without asking how old it is, which is exactly the row we just decided not to
                    # trust. Reaching here means there is no link worth reusing.
                    link = previews.resolve(catalog.track_at(catalog.id_to_idx[tid]), args.country, session, force=True)
                except Exception as exc:
                    session.rollback()  # a failed write must not take the next song down with it
                    print(f"  {tid}: lookup {type(exc).__name__}: {str(exc)[:60]}", flush=True)
                    link = None
                times["find"] += time.time() - t
                if link and link.preview_url:
                    cached[tid] = (link.preview_url, link.provider or "?")
            if tid in cached:
                pending[pool.submit(listen, tid)] = tid
            while len(pending) >= args.workers * 2:
                collect(block=False)
                if len(pending) >= args.workers * 2:
                    time.sleep(0.05)
        collect(block=True)
    session.commit()

    elapsed = time.time() - t0
    print(f"\n{done:,} songs measured, {failed} had no clip, in {elapsed:.0f}s ({done / max(elapsed, 1e-9):.1f}/s)")
    if done:
        for name, spent in times.items():
            print(f"  {name:<9} {spent / done * 1000:6.0f} ms per song")
        print(f"  at this rate, 285k songs on {args.workers} workers: {285_000 / max(done / elapsed, 1e-9) / 3600:.1f} h")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
