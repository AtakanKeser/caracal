"""In-memory track catalog: metadata lookup, text search, rule filters, vector similarity.

The catalog is built once by scripts/build_catalog.py and loaded at startup. All heavy
operations are vectorised over numpy arrays so a full scan of ~250k tracks stays in the
low-millisecond range.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

# words users type -> catalog family names (see scripts/build_catalog.py FAMILY_PATTERNS)
FAMILY_ALIASES: dict[str, str] = {
    "rap": "hip hop",
    "hiphop": "hip hop",
    "hip-hop": "hip hop",
    "trap": "hip hop",
    "drill": "hip hop",
    "rnb": "r&b / soul",
    "r&b": "r&b / soul",
    "r and b": "r&b / soul",
    "soul": "r&b / soul",
    "edm": "electronic",
    "electro": "electronic",
    "electronica": "electronic",
    "dance": "electronic",
    "house": "electronic",
    "techno": "electronic",
    "trance": "electronic",
    "dubstep": "electronic",
    "folk": "folk / acoustic",
    "acoustic": "folk / acoustic",
    "singer-songwriter": "folk / acoustic",
    "indie": "indie / alternative",
    "alternative": "indie / alternative",
    "alt": "indie / alternative",
    "lofi": "chill / lo-fi",
    "lo-fi": "chill / lo-fi",
    "chill": "chill / lo-fi",
    "ambient": "chill / lo-fi",
    "funk": "funk / disco",
    "disco": "funk / disco",
    "türkçe": "turkish",
    "turkce": "turkish",
    "türk": "turkish",
    "arabesk": "turkish",
    "kpop": "world",
    "k-pop": "world",
    "afrobeat": "world",
    "afrobeats": "world",
    "reggaeton": "latin",
    "salsa": "latin",
    "ost": "soundtrack",
    "score": "soundtrack",
    "film": "soundtrack",
    "orchestral": "classical",
    "opera": "classical",
    "heavy metal": "metal",
}

SEARCH_STOPWORDS = {"by", "from", "the", "a", "an", "feat", "ft", "featuring", "play", "some", "song", "by:"}

NUMERIC_FEATURES = {
    "danceability",
    "energy",
    "valence",
    "acousticness",
    "instrumentalness",
    "speechiness",
    "liveness",
    "loudness",
    "tempo",
    "popularity",
    "year",
    "duration_ms",
}


@dataclass(slots=True)
class Track:
    id: str
    name: str
    artists: list[str]
    primary_artist: str
    year: int
    popularity: int
    duration_ms: int
    explicit: bool
    genres: list[str]
    families: list[str]
    features: dict[str, float]
    region: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "artists": self.artists,
            "primary_artist": self.primary_artist,
            "year": self.year,
            "popularity": self.popularity,
            "duration_ms": self.duration_ms,
            "explicit": self.explicit,
            "genres": self.genres[:6],
            "families": self.families,
            "features": self.features,
            "region": self.region,
        }


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, np.ndarray):
        return [str(x) for x in v.tolist()]
    if isinstance(v, list):
        return [str(x) for x in v]
    return [str(v)]


class Catalog:
    def __init__(self, data_dir: Path):
        parquet = data_dir / "catalog.parquet"
        if not parquet.exists():
            raise FileNotFoundError(f"{parquet} not found. Build it with: uv run python scripts/build_catalog.py")
        self.df: pd.DataFrame = pd.read_parquet(parquet)
        self.X: np.ndarray = np.load(data_dir / "features.npy")  # (N, F) float32, L2-normalised
        self.meta: dict[str, Any] = json.loads((data_dir / "catalog_meta.json").read_text())
        self.feature_names: list[str] = self.meta["similarity_features"]
        self.means = np.asarray(self.meta["feature_means"], dtype="float64")
        self.stds = np.asarray(self.meta["feature_stds"], dtype="float64")
        self.families: list[str] = self.meta["families"]
        assert len(self.df) == len(self.X), "catalog.parquet and features.npy are out of sync"

        n = len(self.df)
        self.size = n
        self.ids: np.ndarray = self.df["id"].to_numpy()
        self.id_to_idx: dict[str, int] = {tid: i for i, tid in enumerate(self.ids)}
        self.year: np.ndarray = self.df["year"].to_numpy(dtype="int32")
        self.popularity: np.ndarray = self.df["popularity"].to_numpy(dtype="float32")
        self.pop_norm: np.ndarray = self.popularity / 100.0
        self.explicit: np.ndarray = self.df["explicit"].to_numpy(dtype=bool)
        self.artist_lower: np.ndarray = self.df["primary_artist"].str.lower().to_numpy()
        self.artist_codes: np.ndarray = pd.factorize(self.df["primary_artist"].str.lower())[0]

        # per-feature raw columns for rule filters
        self._cols: dict[str, np.ndarray] = {f: self.df[f].to_numpy(dtype="float32") for f in self.feature_names}
        self._cols["popularity"] = self.popularity
        self._cols["year"] = self.year.astype("float32")
        self._cols["duration_ms"] = self.df["duration_ms"].to_numpy(dtype="float32")

        self.family_masks: dict[str, np.ndarray] = {fam: np.zeros(n, dtype=bool) for fam in self.families}
        for i, fams in enumerate(self.df["families"].tolist()):
            for fam in _as_list(fams):
                m = self.family_masks.get(fam)
                if m is not None:
                    m[i] = True
        self.has_family: np.ndarray = np.zeros(n, dtype=bool)
        for m in self.family_masks.values():
            self.has_family |= m
        self.genres_text: pd.Series = self.df["genres"].map(lambda g: " | ".join(_as_list(g)).lower())
        self._search_text: list[str] = (self.df["name"].str.lower() + " - " + self.df["primary_artist"].str.lower()).tolist()
        self._search_series = pd.Series(self._search_text)
        self._genre_cache: dict[str, np.ndarray] = {}
        self.n_artist_codes: int = int(self.artist_codes.max()) + 1 if n else 0
        self._families_list: list[list[str]] = [_as_list(f) for f in self.df["families"].tolist()]

        # language / region tag per track ("" = global mainstream); built by scripts/build_catalog.py
        if "region" in self.df.columns:
            self.region: np.ndarray = self.df["region"].fillna("").astype(str).to_numpy(dtype=object)
        else:
            self.region = np.full(n, "", dtype=object)
        self.has_region: np.ndarray = self.region != ""
        self.region_masks: dict[str, np.ndarray] = {str(r): self.region == r for r in np.unique(self.region) if r}

    # ------------------------------------------------------------------ lookup
    def get(self, track_id: str) -> Track | None:
        i = self.id_to_idx.get(track_id)
        return None if i is None else self.track_at(i)

    def track_at(self, i: int) -> Track:
        r = self.df.iloc[i]
        return Track(
            id=str(r["id"]),
            name=str(r["name"]),
            artists=_as_list(r["artists"]),
            primary_artist=str(r["primary_artist"]),
            year=int(r["year"]),
            popularity=int(r["popularity"]),
            duration_ms=int(r["duration_ms"]),
            explicit=bool(r["explicit"]),
            genres=_as_list(r["genres"]),
            families=_as_list(r["families"]),
            features={f: round(float(r[f]), 4) for f in self.feature_names},
            region=str(self.region[i]) or None,
        )

    def families_at(self, i: int) -> list[str]:
        return self._families_list[i]

    def tracks_at(self, idx: np.ndarray | list[int]) -> list[Track]:
        return [self.track_at(int(i)) for i in idx]

    def indices_for(self, track_ids: list[str]) -> np.ndarray:
        return np.asarray([self.id_to_idx[t] for t in track_ids if t in self.id_to_idx], dtype="int64")

    # ------------------------------------------------------------------ search
    def search(self, query: str, limit: int = 10) -> list[Track]:
        """Name / artist search: exact token match first, fuzzy fallbacks for typos."""
        q = query.strip().lower()
        if not q:
            return []
        tokens = [t for t in re.split(r"\s+", q) if t]
        meaningful = [t for t in tokens if t not in SEARCH_STOPWORDS] or tokens
        q_clean = " ".join(meaningful)

        mask = np.ones(self.size, dtype=bool)
        for tok in meaningful:
            mask &= self._search_series.str.contains(re.escape(tok), regex=True).to_numpy()
        cand = np.flatnonzero(mask)
        if len(cand) == 0:
            # whole-catalog fuzzy match: token-set ratio survives word order / extra words, WRatio typos
            hits = process.extract(q_clean, self._search_text, scorer=fuzz.token_set_ratio, limit=limit * 3, score_cutoff=70)
            if not hits:
                hits = process.extract(q_clean, self._search_text, scorer=fuzz.WRatio, limit=limit * 3, score_cutoff=85)
            cand = np.asarray([h[2] for h in hits], dtype="int64")
            if len(cand) == 0:
                return []
        # rank: how completely the query is covered, then popularity
        scores = np.asarray([fuzz.token_set_ratio(q_clean, self._search_text[i]) for i in cand], dtype="float32")
        order = np.lexsort((-self.popularity[cand], -scores))
        return self.tracks_at(cand[order][:limit])

    def artist_mask(self, artist: str) -> np.ndarray:
        a = artist.strip().lower()
        exact = self.artist_lower == a
        if exact.any():
            return exact
        return self._search_series.str.contains(re.escape(a), regex=True).to_numpy()

    # ------------------------------------------------------------------ filters
    def resolve_family(self, word: str) -> str | None:
        w = word.strip().lower()
        if w in self.families:
            return w
        if w in FAMILY_ALIASES:
            return FAMILY_ALIASES[w]
        for fam in self.families:  # "hip hop" in "hip hop / rap"
            if w == fam.split(" / ")[0]:
                return fam
        return None

    def genre_mask(self, word: str) -> np.ndarray:
        """Boolean mask of tracks matching a genre word (family name, alias, or raw genre substring)."""
        fam = self.resolve_family(word)
        if fam is not None:
            return self.family_masks[fam]
        w = word.strip().lower()
        if not w:
            return np.zeros(self.size, dtype=bool)
        cached = self._genre_cache.get(w)
        if cached is None:
            cached = self.genres_text.str.contains(re.escape(w), regex=True).to_numpy()
            if len(self._genre_cache) > 256:
                self._genre_cache.clear()
            self._genre_cache[w] = cached
        return cached

    def filter_mask(self, filters: list[dict[str, Any]]) -> np.ndarray:
        """Apply a list of {feature, op, value} rules and return a boolean mask."""
        mask = np.ones(self.size, dtype=bool)
        for rule in filters:
            f = str(rule.get("feature", "")).lower()
            op = str(rule.get("op", "="))
            val = rule.get("value")
            if f in ("genre", "family"):
                mask &= self.genre_mask(str(val))
            elif f == "artist":
                mask &= self.artist_mask(str(val))
            elif f == "explicit":
                mask &= self.explicit == bool(val)
            elif f in NUMERIC_FEATURES:
                col = self._cols[f]
                mask &= _numeric_rule(col, op, val)
            # unknown features are ignored on purpose (the interpreter is allowed to be creative)
        return mask

    # ------------------------------------------------------------------ vectors
    def vector_from_tracks(self, idx: np.ndarray, weights: np.ndarray | None = None) -> np.ndarray | None:
        if len(idx) == 0:
            return None
        v = np.average(self.X[idx], axis=0, weights=weights)
        n = float(np.linalg.norm(v))
        return None if n == 0 else (v / n).astype("float32")

    def vector_from_features(self, feats: dict[str, float]) -> np.ndarray | None:
        """Turn a partial feature dict (raw scale) into a unit vector; missing dims use the mean."""
        raw = self.means.copy()
        hit = False
        for i, name in enumerate(self.feature_names):
            if name in feats and feats[name] is not None:
                raw[i] = float(feats[name])
                hit = True
        if not hit:
            return None
        z = (raw - self.means) / self.stds
        n = float(np.linalg.norm(z))
        return None if n == 0 else (z / n).astype("float32")

    def similarity(self, vector: np.ndarray) -> np.ndarray:
        """Cosine similarity of every track to a unit vector, shape (N,)."""
        return self.X @ vector.astype("float32")


def _numeric_rule(col: np.ndarray, op: str, val: Any) -> np.ndarray:
    try:
        if op == "between":
            lo, hi = float(val[0]), float(val[1])
            return (col >= lo) & (col <= hi)
        v = float(val)
    except (TypeError, ValueError, IndexError):
        return np.ones(len(col), dtype=bool)
    if op in (">", "gt"):
        return col > v
    if op in (">=", "gte"):
        return col >= v
    if op in ("<", "lt"):
        return col < v
    if op in ("<=", "lte"):
        return col <= v
    if op in ("=", "==", "eq"):
        return np.isclose(col, v)
    return np.ones(len(col), dtype=bool)


_catalog: Catalog | None = None


def get_catalog() -> Catalog:
    """Process-wide singleton (FastAPI dependency)."""
    global _catalog
    if _catalog is None:
        from caracal.config import get_settings

        _catalog = Catalog(get_settings().data_dir)
    return _catalog


def set_catalog(cat: Catalog | None) -> None:
    global _catalog
    _catalog = cat
