"""In-memory track catalog: metadata lookup, full-text search, rule filters, vector similarity.

The catalog is built once by scripts/build_catalog.py and loaded at startup. Metadata lives in
compact numpy / pandas columns (list-valued fields are joined with a unit separator), genre
families are bit flags, text search goes through a SQLite FTS5 index and every heavy operation
is vectorised so a full scan of ~2.4M tracks stays within tens of milliseconds.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

SEP = "\x1f"

# words users type -> catalog family names (see scripts/build_catalog.py FAMILY_PATTERNS)
FAMILY_ALIASES: dict[str, str] = {
    # Turkish names for the same music. Without these a genre the listener plainly named — "klasik
    # müzik aç" — is read as a genre the model guessed, demoted to a lean, and a hip-hop listener
    # asking for classical gets eight hip-hop tracks. The table is the one place both the rule
    # parser and the soft/hard decision read, so one entry fixes both.
    "caz": "jazz",
    "klasik": "classical",
    "klasik muzik": "classical",
    "senfoni": "classical",
    "senfonik": "classical",
    "elektronik": "electronic",
    "halk": "folk / acoustic",
    "halk muzigi": "folk / acoustic",
    "turku": "folk / acoustic",
    "turkuler": "folk / acoustic",
    "yerli": "turkish",
    "film muzigi": "soundtrack",
    "film muzikleri": "soundtrack",
    "oyun havasi": "turkish",
    "drum and bass": "electronic",
    "dnb": "electronic",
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

FUZZY_CORE = 150_000  # fuzzy (typo) search runs over the most popular tracks only
_FOLD_TABLE = str.maketrans({"ı": "i", "ø": "o", "ł": "l", "đ": "d", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th"})


def fold(text: str) -> str:
    """Search folding shared with the build script: lower-case, no diacritics, ı→i etc."""
    t = unicodedata.normalize("NFKD", text).lower()
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return t.translate(_FOLD_TABLE)


def _fts_phrase(text: str) -> str:
    return '"' + fold(text).replace('"', '""') + '"'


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
    known: bool = True
    # musical key as a pitch class (0 = C … 11 = B) and mode (1 major, 0 minor); present for every
    # track, unused by the recommender so far but the raw material for harmonic transitions
    key: int | None = None
    mode: int | None = None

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
            "key": self.key,
            "mode": self.mode,
        }


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [p for p in v.split(SEP) if p] if v else []
    if isinstance(v, np.ndarray):
        return [str(x) for x in v.tolist()]
    if isinstance(v, list):
        return [str(x) for x in v]
    if isinstance(v, float) and np.isnan(v):
        return []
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
        self.known: np.ndarray = self.df["known"].to_numpy(dtype=bool) if "known" in self.df.columns else np.ones(n, dtype=bool)
        # False for rows that arrived without audio features (current chart songs): a zero vector in
        # features.npy, and the recommender treats them like tracks with missing metadata
        self.has_features: np.ndarray = (
            self.df["has_features"].to_numpy(dtype=bool) if "has_features" in self.df.columns else np.ones(n, dtype=bool)
        )
        # "unknown" is a state of its own: a year of 0, a popularity nobody measured or an explicit
        # flag nobody set must not satisfy any rule that asks about that value
        self.pop_known: np.ndarray = (
            self.df["pop_known"].to_numpy(dtype=bool) if "pop_known" in self.df.columns else self.popularity > 0
        )
        # the language of the lyrics, from the cards; "" means nobody has said, which no rule matches
        self.language: np.ndarray = (
            self.df["language"].fillna("").to_numpy() if "language" in self.df.columns else np.full(n, "", dtype=object)
        )
        self._nothing: np.ndarray = np.zeros(n, dtype=bool)
        self.language_masks: dict[str, np.ndarray] = {}
        self.index_languages()
        self.explicit_known: np.ndarray = (
            self.df["explicit_known"].to_numpy(dtype=bool) if "explicit_known" in self.df.columns else np.ones(n, dtype=bool)
        )
        artist_lower = self.df["primary_artist"].astype(str).str.lower()
        self.artist_lower: np.ndarray = artist_lower.to_numpy()
        self.artist_codes: np.ndarray = pd.factorize(artist_lower)[0]
        self.n_artist_codes: int = int(self.artist_codes.max()) + 1 if n else 0

        # per-feature raw columns for rule filters
        self._cols: dict[str, np.ndarray] = {f: self.df[f].to_numpy(dtype="float32") for f in self.feature_names}
        self._cols["popularity"] = self.popularity
        self._cols["year"] = self.year.astype("float32")
        self._cols["duration_ms"] = self.df["duration_ms"].to_numpy(dtype="float32")

        # genre families as bit flags (bit i = self.families[i]); older / fixture parquets carry lists
        if "family_bits" in self.df.columns:
            self._family_bits: np.ndarray = self.df["family_bits"].to_numpy(dtype="int32")
        else:
            bits = np.zeros(n, dtype="int32")
            index = {fam: i for i, fam in enumerate(self.families)}
            for row, fams in enumerate(self.df["families"].tolist()):
                for fam in _as_list(fams):
                    if fam in index:
                        bits[row] |= 1 << index[fam]
            self._family_bits = bits
        self.family_masks: dict[str, np.ndarray] = {
            fam: ((self._family_bits >> i) & 1).astype(bool) for i, fam in enumerate(self.families)
        }
        self.has_family: np.ndarray = self._family_bits != 0

        # language / region tag per track ("" = global mainstream)
        if "region" in self.df.columns:
            self.region: np.ndarray = self.df["region"].fillna("").astype(str).to_numpy(dtype=object)
        else:
            self.region = np.full(n, "", dtype=object)
        codes, uniques = pd.factorize(pd.Series(self.region))
        self.has_region: np.ndarray = self.region != ""
        self.region_masks: dict[str, np.ndarray] = {str(r): codes == k for k, r in enumerate(uniques) if r}

        # text search: SQLite FTS5 (built by the build script; fixtures get an in-memory index)
        self._fts_lock = threading.Lock()
        fts_path = data_dir / "search.sqlite"
        if fts_path.exists():
            self._fts = sqlite3.connect(f"file:{fts_path}?mode=ro", uri=True, check_same_thread=False)
        else:
            self._fts = self._build_memory_fts()
        core = np.argsort(-self.popularity, kind="stable")[:FUZZY_CORE]
        self._fuzzy_idx: np.ndarray = core
        self._fuzzy_text: list[str] = [self._search_text(int(i)) for i in core]
        self._genre_cache: dict[str, np.ndarray] = {}

    # ------------------------------------------------------------------ text helpers
    def _search_text(self, i: int) -> str:
        return fold(f"{self.df['name'].iat[i]} - {self.df['primary_artist'].iat[i]}")

    def _build_memory_fts(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.execute(
            "CREATE VIRTUAL TABLE tracks USING fts5(name, artist, genres, content='', tokenize='unicode61 remove_diacritics 2')"
        )
        genres_col = self.df["genres"].tolist()
        artists_col = self.df["artists"].tolist()
        names = self.df["name"].tolist()
        rows = (
            (i, fold(str(names[i])), fold(" ".join(_as_list(artists_col[i]))), fold(" | ".join(_as_list(genres_col[i]))))
            for i in range(self.size)
        )
        conn.executemany("INSERT INTO tracks(rowid, name, artist, genres) VALUES (?, ?, ?, ?)", rows)
        conn.commit()
        return conn

    def _fts_rows(self, expr: str, limit: int) -> np.ndarray:
        try:
            with self._fts_lock:
                rows = self._fts.execute(
                    "SELECT rowid FROM tracks WHERE tracks MATCH ? ORDER BY bm25(tracks) LIMIT ?", (expr, limit)
                ).fetchall()
        except sqlite3.OperationalError:
            return np.asarray([], dtype="int64")
        return np.asarray([r[0] for r in rows], dtype="int64")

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
            families=self.families_at(i),
            features={f: round(float(r[f]), 4) for f in self.feature_names},
            region=str(self.region[i]) or None,
            known=bool(self.known[i]),
            key=int(r["key"]) if "key" in r else None,
            mode=int(r["mode"]) if "mode" in r else None,
        )

    def families_at(self, i: int) -> list[str]:
        bits = int(self._family_bits[i])
        return [fam for k, fam in enumerate(self.families) if bits & (1 << k)]

    def tracks_at(self, idx: np.ndarray | list[int]) -> list[Track]:
        return [self.track_at(int(i)) for i in idx]

    def indices_for(self, track_ids: list[str]) -> np.ndarray:
        return np.asarray([self.id_to_idx[t] for t in track_ids if t in self.id_to_idx], dtype="int64")

    # ------------------------------------------------------------------ search
    def search(self, query: str, limit: int = 10) -> list[Track]:
        """Name / artist search: FTS prefix match on every word first, fuzzy fallbacks for typos."""
        q = fold(query.strip())
        if not q:
            return []
        tokens = [t for t in re.split(r"[^\w']+", q) if t]
        meaningful = [t for t in tokens if t not in SEARCH_STOPWORDS] or tokens
        q_clean = " ".join(meaningful)
        expr = " ".join('"' + t.replace('"', '""') + '"*' for t in meaningful)
        cand = self._fts_rows(expr, max(300, limit * 30))
        if len(cand) == 0:
            hits = process.extract(q_clean, self._fuzzy_text, scorer=fuzz.token_set_ratio, limit=limit * 3, score_cutoff=70)
            if not hits:
                hits = process.extract(q_clean, self._fuzzy_text, scorer=fuzz.WRatio, limit=limit * 3, score_cutoff=85)
            cand = np.asarray([self._fuzzy_idx[h[2]] for h in hits], dtype="int64")
            if len(cand) == 0:
                return []
        # rank: how completely the query is covered, then popularity, then curated metadata
        scores = np.asarray([fuzz.token_set_ratio(q_clean, self._search_text(int(i))) for i in cand], dtype="float32")
        order = np.lexsort((-self.known[cand].astype("int8"), -self.popularity[cand], -scores))
        return self.tracks_at(cand[order][:limit])

    def artist_mask(self, artist: str) -> np.ndarray:
        a = artist.strip().lower()
        exact = self.artist_lower == a
        if exact.any():
            return exact
        mask = np.zeros(self.size, dtype=bool)
        rows = self._fts_rows(f"artist:{_fts_phrase(a)}", 200_000)
        mask[rows] = True
        return mask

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
        """Boolean mask of tracks matching a genre word (family name, alias, or a genre token/phrase)."""
        fam = self.resolve_family(word)
        if fam is not None:
            return self.family_masks[fam]
        w = word.strip().lower()
        if not w:
            return np.zeros(self.size, dtype=bool)
        cached = self._genre_cache.get(w)
        if cached is None:
            cached = np.zeros(self.size, dtype=bool)
            rows = self._fts_rows(f"genres:{_fts_phrase(w)}", 1_000_000)
            cached[rows] = True
            if len(self._genre_cache) > 256:
                self._genre_cache.clear()
            self._genre_cache[w] = cached
        return cached

    def index_languages(self) -> None:
        """One mask per language, built once from `self.language`.

        The same comparison done row by row cost nine tenths of a second over 2.19M tracks. A
        language nobody recorded still matches no rule, because the blank never becomes a key.
        """
        folded = np.array([fold(str(x)) for x in self.language], dtype=object)
        self.language_masks = {name: folded == name for name in {x for x in folded.tolist() if x}}

    def filter_mask(self, filters: list[dict[str, Any]]) -> np.ndarray:
        """Apply a list of {feature, op, value} rules and return a boolean mask."""
        mask = np.ones(self.size, dtype=bool)
        for rule in filters:
            if rule.get("exclude"):  # "rock but no metal": the rule says what must not be there
                keep_out = self.filter_mask([{k: v for k, v in rule.items() if k != "exclude"}])
                # a rule the catalog could not apply matches everything, and negating that empties
                # the catalog and then blames the listener's request for the silence
                if not keep_out.all():
                    mask &= ~keep_out
                continue
            f = str(rule.get("feature", "")).lower()
            op = str(rule.get("op", "="))
            val = rule.get("value")
            if f in ("genre", "family"):
                mask &= self.genre_mask(str(val))
            elif f == "artist":
                mask &= self.artist_mask(str(val))
            elif f == "language":
                mask &= self.language_masks.get(fold(str(val)), self._nothing)
            elif f == "explicit":
                mask &= (self.explicit == bool(val)) & self.explicit_known
            elif f in NUMERIC_FEATURES:
                col = self._cols[f]
                mask &= _numeric_rule(col, op, val)
                if f == "year":
                    mask &= self.year > 0
                elif f == "popularity":
                    mask &= self.pop_known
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
