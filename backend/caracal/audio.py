"""What the songs sound like, from listening to them.

The nine features the datasets came with put 0.354 of a song's ten nearest neighbours in a genre
family it shares; the CLAP embedding taken from its own thirty-second clip puts 0.480, and it wins
in all twenty families (docs/evals.md). This is the space that measurement is about.

It covers whatever has been listened to so far and nothing else, which is the awkward part: a term
that only some songs can score would quietly demote every song that has not been reached yet. So
what is added is the *difference from the average* match among songs that have been heard — a song
better than average gains, a worse one loses, and a song nobody has listened to sits at zero, which
is exactly average. Coverage then changes how many songs the term can move, never who wins by
default.
"""

from __future__ import annotations

import logging

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from caracal.catalog import Catalog
from caracal.db import TrackAudio

log = logging.getLogger(__name__)

DIM = 512
# The sources this service is licensed to take audio from and measure. Empty, on purpose. Every
# one of the 173,028 vectors in track_audio was measured from a store preview — 169,851 from
# Deezer, 3,175 from iTunes, 2 unlabelled — and neither store allows it: Apple's previews are
# "streamed only, and not downloaded, saved, cached" and for promotion only, and Deezer's terms
# rule out any commercial use and any data derived from the service. So those rows are
# quarantined: never loaded, never scored, waiting for scripts/purge_unlicensed.py. The cost was
# measured before it was accepted (scripts/eval_taste.py: held-out neighbours 0.219 with this
# space, 0.177 without, chance 0.091). A provider named here must be one whose licence covers
# analysis; naming "itunes" or "deezer" to get the number back is the breach, not a setting.
LICENSED_AUDIO: frozenset[str] = frozenset()
CHUNK = 32768  # rows converted to float32 at a time
# one standard deviation in this space is worth this much of a cosine step in the nine-feature one
SPREAD = 0.15


class AudioSpace:
    """CLAP vectors for the songs that have been listened to, indexed by catalog row."""

    def __init__(self, rows: np.ndarray, vectors: np.ndarray, size: int) -> None:
        if len(rows) != len(vectors):
            raise ValueError(f"{len(rows)} rows against {len(vectors)} vectors")
        self.rows = rows  # catalog row index for each vector
        self.vectors = vectors  # (n, DIM) float16, unit length
        self.size = size
        self.heard = np.zeros(size, dtype=bool)
        self.heard[rows] = True
        # catalog row -> its vector, -1 for the songs nobody has listened to
        self.slot = np.full(size, -1, dtype="int32")
        self.slot[rows] = np.arange(len(rows), dtype="int32")

    @classmethod
    def load(cls, session: Session, catalog: Catalog) -> AudioSpace | None:
        if not LICENSED_AUDIO:
            return None  # nothing is licensed, so there is nothing to read: see LICENSED_AUDIO
        pairs = session.execute(
            select(TrackAudio.track_id, TrackAudio.embedding).where(
                TrackAudio.ok, TrackAudio.embedding.is_not(None), TrackAudio.provider.in_(sorted(LICENSED_AUDIO))
            )
        ).all()
        rows, vectors = [], []
        for track_id, blob in pairs:
            i = catalog.id_to_idx.get(track_id)
            if i is None or not blob:
                continue
            v = np.frombuffer(blob, dtype="float16")
            if v.shape != (DIM,):
                continue
            rows.append(i)
            vectors.append(v)
        if not rows:
            return None
        return cls(np.asarray(rows, dtype="int64"), np.asarray(vectors, dtype="float16"), catalog.size)

    def vector_from(self, catalog_rows: np.ndarray, weights: np.ndarray | None = None) -> np.ndarray | None:
        """A taste vector in this space, from whichever of these songs have been listened to."""
        if not len(catalog_rows):
            return None
        picked = self.slot[np.asarray(catalog_rows, dtype="int64")]
        keep = np.flatnonzero(picked >= 0)
        if not len(keep):
            return None
        w = None if weights is None else np.asarray(weights, dtype="float32")[keep]
        v = np.average(self.vectors[picked[keep]].astype("float32"), axis=0, weights=w)
        norm = float(np.linalg.norm(v))
        return None if norm == 0 else (v / norm).astype("float32")

    def similarities(self, taste: np.ndarray) -> np.ndarray:
        """Cosine against every listened-to song, in vector order. Chunked: the whole array in
        float32 would be hundreds of megabytes at full coverage."""
        t = np.asarray(taste, dtype="float32")
        sims = np.empty(len(self.rows), dtype="float32")
        for a in range(0, len(self.rows), CHUNK):
            b = a + CHUNK
            sims[a:b] = self.vectors[a:b].astype("float32") @ t
        return sims

    def scores(self, taste: np.ndarray) -> np.ndarray:
        """Per catalog row: how much better than average this song sounds, 0 where nobody has listened.

        Centred and scaled by the spread among the songs that have been heard. Centring keeps a
        partly-covered catalog from turning into one where being unheard is a penalty; the scaling
        makes a step in this space worth the same as a step in the nine-feature one, which is what
        the weight beside it is set against. CLAP cosines sit in a narrow band well away from zero,
        so without it the term would be a rounding error.
        """
        out = np.zeros(self.size, dtype="float32")
        sims = self.similarities(taste)
        spread = float(sims.std())
        if spread < 1e-6:
            return out
        out[self.rows] = (sims - float(sims.mean())) / spread * SPREAD
        return out


_space: AudioSpace | None = None
_tried = False


def get_audio_space(session: Session, catalog: Catalog) -> AudioSpace | None:
    """The space, or None while nothing has been listened to yet."""
    global _space, _tried
    if _space is None and not _tried:
        _tried = True
        _space = AudioSpace.load(session, catalog)
        if _space is not None:
            log.info(
                "audio space: %d songs listened to (%.1f%% of the catalog)",
                len(_space.rows),
                100 * len(_space.rows) / catalog.size,
            )
    return _space


def current_space() -> AudioSpace | None:
    """The space as already loaded, without a session to load it with."""
    return _space


def refresh_audio_space(session: Session, catalog: Catalog, grow_by: float = 0.05) -> AudioSpace | None:
    """Rebuild the space if the listening pass has added enough songs to be worth the work.

    Read once at startup, the space would stay at whatever coverage the pass had reached that
    morning. A listener who leaves the app open should get the songs it heard since. Building a new
    one and swapping it is safe: a taste vector already made from the old one is a unit vector in
    the same space, and only which rows carry a vector changes.
    """
    global _space
    have = len(_space.rows) if _space is not None else 0
    usable = session.scalar(
        select(func.count())
        .select_from(TrackAudio)
        .where(TrackAudio.ok, TrackAudio.embedding.is_not(None), TrackAudio.provider.in_(sorted(LICENSED_AUDIO)))
    )
    if usable is None or usable < have * (1 + grow_by) or usable < 1:
        return _space
    fresh = AudioSpace.load(session, catalog)
    if fresh is None:
        return _space
    log.info("audio space: %d songs listened to, up from %d", len(fresh.rows), have)
    _space = fresh
    return fresh


def set_audio_space(space: AudioSpace | None) -> None:
    """For tests, and for reloading after a run of scripts/extract_audio.py."""
    global _space, _tried
    _space, _tried = space, space is not None
