"""Semantic search over the songs' knowledge cards.

A card says in words what a song is: its name, artist, year and style, and — where a model knew the
song — what its lyrics are about, when it fits and how it feels. The cards are embedded with a
multilingual model, so "düğün için şarkılar" reaches a card that says "wedding" without anything
translating in between; filters can only ever match values, never meaning.

The index is optional. Without the vectors (scripts/build_cards.py) or the `ml` dependency group the
app runs exactly as before, minus the semantic half of a request.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

import numpy as np

from caracal.catalog import Catalog

log = logging.getLogger(__name__)

# How much being a song people know is worth beside how well the card matched. Small on purpose: it
# breaks ties inside a band the model cannot separate, it does not outrank a real match.
POP_TILT = 0.05
CHUNK = 32_768  # rows per matrix multiply; keeps the float32 working copy around 100 MB


class CardIndex:
    """Cards for one tier of the catalog, and the vectors to search them with."""

    def __init__(self, data_dir: Path, catalog: Catalog, tier: str = "hot") -> None:
        meta = json.loads((data_dir / "cards_meta.json").read_text())
        self.model_name: str = meta["model"]
        self.card_version: int = meta["card_version"]
        import pandas as pd

        cards = pd.read_parquet(data_dir / f"cards_{tier}.parquet")
        vectors = np.load(data_dir / f"card_vectors_{tier}.f16.npy", mmap_mode="r")
        if len(cards) != len(vectors):
            raise ValueError(f"{len(cards)} cards but {len(vectors)} vectors: rebuild the index")
        # kept as float16: at 768 dimensions a float32 copy would be nearly a gigabyte
        self.vectors = np.ascontiguousarray(vectors)
        self.rows = catalog.indices_for(list(cards["id"]))
        if len(self.rows) != len(cards):
            raise ValueError("the cards and the catalog disagree: rebuild both from the same version")
        # A question about what a song is about can only be answered by a card that says what the
        # song is about; one without the model-written half can match nothing but its own name, and
        # name search is what the FTS5 index is for. Searching only the cards that carry knowledge
        # measured 36% recall@5 against 24% for searching all of them, over ten times fewer vectors.
        known = cards["knowledge"].to_numpy(dtype=bool) if "knowledge" in cards.columns else np.ones(len(cards), bool)
        self.searchable = np.flatnonzero(known) if known.any() else np.arange(len(cards))
        # How well known each searchable song is, for the tie-break below.
        self.pop = catalog.pop_norm[self.rows[self.searchable]].astype("float32")
        self.size = catalog.size
        self._text: dict[str, str] = dict(zip(cards["id"], cards["card"], strict=True))
        self._model = None
        self._lock = threading.Lock()

    def _encode(self, text: str) -> np.ndarray:
        with self._lock:  # the first query pays for loading the model, the rest do not
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                # pinned to the CPU on purpose. Left to itself the library picks Apple's GPU, and a
                # Metal call made from a worker thread — which is where a synchronous request runs —
                # hangs indefinitely. On the CPU one query takes about 40 ms and always returns.
                self._model = SentenceTransformer(self.model_name, device="cpu")
        return self._model.encode([f"query: {text}"], normalize_embeddings=True)[0].astype("float32")

    def _similarities(self, vector: np.ndarray) -> np.ndarray:
        """Cosine against every searchable card. In chunks: multiplying the whole float16 matrix at
        once would upcast it in full, allocating twice the index's own size on every query."""
        out = np.empty(len(self.searchable), dtype="float32")
        for start in range(0, len(self.searchable), CHUNK):
            rows = self.searchable[start : start + CHUNK]
            out[start : start + len(rows)] = self.vectors[rows].astype("float32") @ vector
        return out

    def cards_for(self, track_ids: list[str]) -> dict[str, str]:
        """The card text for these tracks, for anything that has to read them rather than match them."""
        return {t: self._text[t] for t in track_ids if t in self._text}

    def search(self, query: str, keep: int = 1000) -> list[tuple[int, float]]:
        """The `keep` best-matching tracks for a sentence, as (catalog row, 0..1 strength).

        The raw cosines of this model sit in a narrow band near 0.8 whatever is asked, so they say
        nothing on their own; what carries information is how much better one card matched than the
        rest. The strengths are therefore scaled inside the kept set: 1 for the best match, 0 for
        the weakest one kept.

        Which cards are kept is decided on the cosine plus a small nudge for how well known the song
        is. With 113,665 cards inside a band 0.04 wide, ties are the normal case, and a tie broken
        at random fills the shortlist with songs nobody has heard of whose title happens to carry
        the word. Measured over the suite's twenty-five named-song scenarios, recall@200 goes from
        13 to 19 at this weight and no scenario that had its song loses it. The *strength* returned
        is still the raw cosine, because the scorer adds popularity itself and would count it twice.
        """
        sims = self._similarities(self._encode(query))
        keep = min(keep, len(sims))
        ranked = sims + POP_TILT * self.pop
        top = np.argpartition(-ranked, keep - 1)[:keep]
        # argpartition promises membership, not order. Without this the reranker's "best two hundred"
        # was two hundred arbitrary cards out of the thousand kept — a third of the true top two
        # hundred — and the shortlist it was calibrated on was not the shortlist it received.
        top = top[np.argsort(-ranked[top])]
        best, worst = float(sims[top].max()), float(sims[top].min())
        span = max(best - worst, 1e-6)
        return [(int(self.rows[self.searchable[i]]), (float(sims[i]) - worst) / span) for i in top]


_index: CardIndex | None = None
_tried = False


def get_card_index(data_dir: Path, catalog: Catalog) -> CardIndex | None:
    """The index, or None when it was never built or its dependencies are not installed."""
    global _index, _tried
    if _index is None and not _tried:
        _tried = True
        try:
            _index = CardIndex(data_dir, catalog)
            log.info("card index: %d cards, %s", len(_index.rows), _index.model_name)
        except (FileNotFoundError, ImportError, ValueError) as exc:
            log.info("no card index (%s); running on filters and audio similarity alone", exc)
    return _index


def set_card_index(index: CardIndex | None) -> None:
    """For tests and for reloading after a rebuild."""
    global _index, _tried
    _index, _tried = index, index is not None
