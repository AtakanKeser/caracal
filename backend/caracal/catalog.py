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

from caracal import genre_policy
from caracal.genre_tiers import GenreTiers, load_tiers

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
_APOSTROPHES = re.compile(r"['’ʼ‘`´]")
# A query's last word that asks for a version of a song rather than naming it ("... live"), in a
# catalog that keeps versions apart (scripts/build_mb_catalog.py); MusicBrainz titles do not carry it.
# words that say "a version of it" after the word that says which ("canlı versiyonu", "live version")
SEARCH_VERSION_NOUNS = {"version", "versiyon", "versiyonu", "versiyonunu", "surum", "surumu", "kaydi", "performansi"}
# how a record that is not the original version is named on screen: the rebuilt catalog's titles are
# MusicBrainz's, which name the version in a separate field, not in the title
VERSION_LABELS = {
    "live": "live",
    "demo": "demo",
    "remix": "remix",
    "edit": "edit",
    "acoustic": "acoustic",
    "instrumental": "instrumental",
    "karaoke": "karaoke",
    "re-recording": "re-recording",
    "partial": "excerpt",
    "dj-mix": "DJ mix",
}
SEARCH_VERSION_WORDS = {
    "live": "live",
    "canli": "live",
    "demo": "demo",
    "remix": "remix",
    "acoustic": "acoustic",
    "akustik": "acoustic",
    "instrumental": "instrumental",
    "karaoke": "karaoke",
}


def fold(text: str) -> str:
    """Search folding shared with the build script: lower-case, no diacritics, ı→i etc."""
    t = unicodedata.normalize("NFKD", text).lower()
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return t.translate(_FOLD_TABLE)


def _fts_phrase(text: str) -> str:
    return '"' + fold(text).replace('"', '""') + '"'


def _fts_term(token: str) -> str:
    """A query word as an FTS prefix term; one with an apostrophe also matches written without it,
    as Turkish suffixes often are ("Leyla'ya", "Leylaya")."""
    term = '"' + token.replace('"', '""') + '"*'
    bare = _APOSTROPHES.sub("", token)
    return f'({term} OR "{bare}"*)' if bare and bare != token else term


def _score_text(text: str) -> str:
    """The words search ranks by: folded, apostrophes dropped, punctuation read as a space, so that
    "Army?" counts as "army" and "Leyla'ya" as "leylaya"."""
    return " ".join(w for w in re.split(r"\W+", _APOSTROPHES.sub("", fold(text))) if w)


def _words(text: str) -> set[str]:
    return set(_score_text(text).split())


_TITLE_EXTRAS = re.compile(r"\s*[(\[][^)\]]*[)\]]|\s+[-–]\s+.*$")  # "(live in Cuba)", "- Remastered"


def _neighbour_table(
    artist_mbids: pd.Series, codes: np.ndarray, n_codes: int, path: Path
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Co-listening edges between artist codes, as offsets into neighbour codes and weights.

    An artist code stands for the MBID first credited on its first record; one MBID credited under
    two names has two codes, and both carry its edges. A weight is the edge's score over the best
    score among that artist's neighbours, so each artist's closest neighbour weighs 1."""
    code_ids, first_row = np.unique(codes, return_index=True)
    mbids = artist_mbids.iloc[first_row].str.split(SEP, n=1).str[0].to_numpy()
    pairs = pd.DataFrame({"mbid": mbids, "code": code_ids})
    edges = pd.read_parquet(path, columns=["artist_mbid", "neighbour_mbid", "score"])
    edges["w"] = edges["score"] / edges.groupby("artist_mbid")["score"].transform("max").clip(lower=1e-9)
    edges = edges.merge(pairs.rename(columns={"mbid": "artist_mbid", "code": "src"}), on="artist_mbid")
    edges = edges.merge(pairs.rename(columns={"mbid": "neighbour_mbid", "code": "dst"}), on="neighbour_mbid")
    edges = edges[edges["src"] != edges["dst"]].groupby(["src", "dst"], as_index=False)["w"].max().sort_values("src")
    offsets = np.searchsorted(edges["src"].to_numpy(), np.arange(n_codes + 1))
    return offsets, edges["dst"].to_numpy(dtype="int32"), edges["w"].to_numpy(dtype="float32")


def _song_table(ids: np.ndarray, path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Song-level co-listening edges between rows, as offsets into neighbour rows and weights: each
    edge's score over the best score among that record's neighbours."""
    edges = pd.read_parquet(path, columns=["id", "neighbour_id", "score"])
    index = pd.Index(ids)
    df = pd.DataFrame(
        {
            "src": index.get_indexer(edges["id"]),
            "dst": index.get_indexer(edges["neighbour_id"]),
            "w": edges["score"].to_numpy(dtype="float32"),
        }
    )
    df = df[(df["src"] >= 0) & (df["dst"] >= 0) & (df["src"] != df["dst"])]
    df["w"] = df["w"] / df.groupby("src")["w"].transform("max").clip(lower=1e-9)
    df = df.sort_values("src", kind="stable")
    offsets = np.searchsorted(df["src"].to_numpy(), np.arange(len(ids) + 1))
    return offsets, df["dst"].to_numpy(dtype="int32"), df["w"].to_numpy(dtype="float32")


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


def family_bits_of(df: pd.DataFrame, families: list[str]) -> np.ndarray:
    """Genre families as bit flags (bit i = families[i]), one int per row of a catalog frame.

    Built catalogs carry them in `family_bits`; older and fixture parquets carry the family lists
    instead. The catalog and scripts/build_genre_tiers.py both read them through here, so the tier
    file and the catalog it is loaded into agree on every bit.
    """
    if "family_bits" in df.columns:
        return df["family_bits"].to_numpy(dtype="int32")
    bits = np.zeros(len(df), dtype="int32")
    index = {fam: i for i, fam in enumerate(families)}
    for row, fams in enumerate(df["families"].tolist()):
        for fam in _as_list(fams):
            if fam in index:
                bits[row] |= 1 << index[fam]
    return bits


def _genre_text(value: Any) -> str:
    return SEP.join(_as_list(value)).strip().lower()


def genres_are_store_label(df: pd.DataFrame, store_label: pd.Series) -> np.ndarray:
    """True where a row's genres are exactly the store label it carries (`store_label`, one per row).

    That happens where the label was the only genre there ever was: a chart song arrives with its
    store's genre as its genres, and a rebuild copies a store label into a song the datasets left
    blank (build_catalog.apply_track_facts). Either way the genre is the store's word, not the datasets'.
    """
    labels = store_label.to_numpy()
    genres = df["genres"].to_numpy()
    out = np.zeros(len(df), dtype=bool)
    for row in np.flatnonzero(pd.notna(labels)):
        label = str(labels[row]).strip().lower()
        out[row] = bool(label) and _genre_text(genres[row]) == label
    return out


def gap_mask(df: pd.DataFrame, store_label: pd.Series, min_popularity: int) -> np.ndarray:
    """Songs listeners know that carry no genre of the datasets' own: the songs a genre pass is for.

    Popular (`pop_known` and at least `min_popularity`), with audio features, and either no genre at
    all or only the one a store label supplied. A genre a rebuild copied in from the store is not the
    datasets' own, so the song stays in the gap and a rebuild never moves it out. Chart songs carry a
    store label by construction and are left out.
    """
    n = len(df)
    has_features = df["has_features"].to_numpy(dtype=bool) if "has_features" in df.columns else np.ones(n, dtype=bool)
    popularity = df["popularity"].to_numpy(dtype="float32")
    pop_known = df["pop_known"].to_numpy(dtype=bool) if "pop_known" in df.columns else popularity > 0
    candidates = np.flatnonzero(has_features & pop_known & (popularity >= min_popularity))
    labels = store_label.to_numpy()
    genres = df["genres"].to_numpy()
    out = np.zeros(n, dtype=bool)
    for row in candidates:
        text = _genre_text(genres[row])
        label = labels[row]
        out[row] = not text or (pd.notna(label) and text == str(label).strip().lower())
    return out


class Catalog:
    def __init__(self, data_dir: Path):
        parquet = data_dir / "catalog.parquet"
        if not parquet.exists():
            raise FileNotFoundError(f"{parquet} not found. Build it with: uv run python scripts/build_catalog.py")
        self.df: pd.DataFrame = pd.read_parquet(parquet)
        self.meta: dict[str, Any] = json.loads((data_dir / "catalog_meta.json").read_text())
        if (data_dir / "features.npy").exists():
            self.X: np.ndarray = np.load(data_dir / "features.npy")  # (N, F) float32, L2-normalised
            self.feature_names: list[str] = self.meta["similarity_features"]
            self.means = np.asarray(self.meta["feature_means"], dtype="float64")
            self.stds = np.asarray(self.meta["feature_stds"], dtype="float64")
        else:
            # The rebuilt catalog (scripts/build_mb_catalog.py) has no audio features: every vector is
            # empty and every similarity zero, as has_features says, and a rule about a feature matches
            # nothing, so that _relax gives it up like any soft rule
            self.X = np.zeros((len(self.df), 0), dtype="float32")
            self.feature_names = []
            self.means, self.stds = np.zeros(0), np.ones(0)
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
        # the rebuilt catalog keeps a song's versions as separate records (caracal/versions.py)
        self.version: np.ndarray | None = (
            self.df["version"].fillna("").replace("", "original").to_numpy(dtype=object) if "version" in self.df.columns else None
        )
        # Search ranks equally good matches by how many listen to them anywhere: the rebuilt catalog's
        # popularity is a percentile within the record's language, which puts a Chinese cover of
        # "Bohemian Rhapsody" level with Queen's for a query that names no language
        self.search_popularity: np.ndarray = (
            self.df["popularity_global"].to_numpy(dtype="float32") if "popularity_global" in self.df.columns else self.popularity
        )
        # one code per song across its versions and namesakes (scripts/build_mb_catalog.py song_keys):
        # the queue keeps one of each, where the old catalog's audio vectors told them apart
        self.song: np.ndarray | None = None
        if "song_key" in self.df.columns:
            self.song = pd.factorize(self.df["song_key"])[0].astype("int32")
            self.df = self.df.drop(columns="song_key")  # the codes are all anything reads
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
        # ListenBrainz's co-listening between the catalog's own artists (scripts/fetch_neighbours.py),
        # where the rebuilt catalog carries it: for each artist code, its neighbours and how strongly
        self.neighbours: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        edges_path = data_dir / "artist_neighbours.parquet"
        if edges_path.exists() and "artist_mbids" in self.df.columns and n:
            self.neighbours = _neighbour_table(self.df["artist_mbids"], self.artist_codes, self.n_artist_codes, edges_path)
        # videos and Apple Music songs MusicBrainz's editors attached to a record's own recordings
        # (scripts/map_record_links.py): a video known needs no search, an Apple id no lookup by name
        self._video_candidates: dict[str, list[str]] = {}
        self._apple_songs: dict[str, int] = {}
        links_path = data_dir / "record_links.parquet"
        if links_path.exists():
            links = pd.read_parquet(links_path, columns=["id", "site", "key"])
            videos = links[links["site"] == "youtube"]
            self._video_candidates = videos.groupby("id")["key"].agg(list).to_dict()
            songs = links[(links["site"] == "apple_music") & links["key"].str.startswith("song:")].drop_duplicates("id")
            self._apple_songs = dict(zip(songs["id"], songs["key"].str[5:].astype("int64"), strict=True))
        # and between its songs (scripts/fetch_similar_recordings.py): for each row, the rows its
        # listeners play in the same sessions, and how strongly
        self.song_neighbours: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        songs_path = data_dir / "recording_neighbours.parquet"
        if songs_path.exists() and n:
            self.song_neighbours = _song_table(self.ids, songs_path)

        # per-feature raw columns for rule filters
        self._cols: dict[str, np.ndarray] = {f: self.df[f].to_numpy(dtype="float32") for f in self.feature_names}
        self._cols["popularity"] = self.popularity
        self._cols["year"] = self.year.astype("float32")
        self._cols["duration_ms"] = self.df["duration_ms"].to_numpy(dtype="float32")

        # genre families as bit flags (bit i = self.families[i]); older / fixture parquets carry lists
        self._family_bits: np.ndarray = family_bits_of(self.df, self.families)  # the datasets' families, as today
        self._shown_bits: np.ndarray = self._family_bits  # what a listener is shown and what a reason may name
        self.tiers: dict | None = None  # meta of a loaded tier file
        self._levels: dict[str, np.ndarray] | None = None  # per family: 0 none, 1 weak, 2 strong, 3 sourced
        self._row_level: np.ndarray | None = None
        self._lean_known: np.ndarray | None = None
        # what a lean counts each tier for, by level; read here, so a change takes effect at the next start
        w = genre_policy.TIER_WEIGHTS
        self._lean_weights: tuple[float, ...] = (0.0, w[genre_policy.WEAK], w[genre_policy.STRONG], w[genre_policy.SOURCED])
        self._lean_table: np.ndarray = np.asarray(self._lean_weights, dtype="float32")
        self.family_masks: dict[str, np.ndarray]
        self.has_family: np.ndarray
        self.has_sourced_family: np.ndarray
        self.family_counts: dict[str, int]
        loaded = load_tiers(data_dir, self._family_bits, self.families)
        if loaded is None:  # exactly today's arrays
            self.family_masks = {fam: ((self._family_bits >> i) & 1).astype(bool) for i, fam in enumerate(self.families)}
            self.has_family = self._family_bits != 0
            self.has_sourced_family = self.has_family
            self.family_counts = {fam: int(m.sum()) for fam, m in self.family_masks.items()}
            self._exclude_masks: dict[str, np.ndarray] = self.family_masks
        else:
            self._use_tiers(loaded)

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
        return _score_text(f"{self.df['name'].iat[i]} {self.df['primary_artist'].iat[i]}")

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
            name=self.shown_name(i),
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

    def shown_name(self, i: int) -> str:
        """The title as a listener sees it: with the version where the record is not the original
        and its title does not already say so ("Bohemian Rhapsody (live)")."""
        name = str(self.df["name"].iat[i])
        label = VERSION_LABELS.get(str(self.version[i])) if self.version is not None else None
        if label and fold(label) not in fold(name):
            return f"{name} ({label})"
        return name

    def can_filter(self, feature: str) -> bool:
        """Whether a rule on `feature` can be checked here at all: the rebuilt catalog knows no song's
        explicit flag, and a clean-only rule there would empty every queue."""
        if feature == "explicit":
            return bool(self.explicit_known.any())
        return True

    def families_at(self, i: int) -> list[str]:
        """The families a listener is shown for track `i`, and the only ones a reason may name.

        The datasets' own; with a tier file and genre_policy.STORE_DISPLAY on, store labels as well.
        Never a guess, whatever the tier file says: a guess can place a song in a queue, not on screen.
        """
        bits = int(self._shown_bits[i])
        return [fam for k, fam in enumerate(self.families) if bits & (1 << k)]

    # ------------------------------------------------------------------ genre tiers
    def _use_tiers(self, loaded: GenreTiers) -> None:
        """Serve filters, leans and counts from a tier file (caracal/genre_tiers.py).

        Filters see sourced and strong families, leans see every tier at its weight, and counts and the
        discovery slot see sourced families only. The strong and weak bitsets are not kept once the
        per-family levels are built from them.
        """
        self.tiers = loaded.meta
        levels: dict[str, np.ndarray] = {}
        for k, fam in enumerate(self.families):
            bit = 1 << k
            lv = ((loaded.weak & bit) != 0).astype("uint8")
            lv[(loaded.strong & bit) != 0] = 2
            lv[(loaded.sourced & bit) != 0] = 3
            levels[fam] = lv
        self._levels = levels
        self.family_masks = {fam: lv >= 2 for fam, lv in levels.items()}
        self._row_level = np.select([loaded.sourced != 0, loaded.strong != 0, loaded.weak != 0], [3, 2, 1], 0).astype("uint8")
        self.has_family = self._row_level >= 2
        self.has_sourced_family = self._row_level == 3
        self.family_counts = {fam: int((lv == 3).sum()) for fam, lv in levels.items()}
        level_of = {genre_policy.WEAK: 1, genre_policy.STRONG: 2, genre_policy.SOURCED: 3}
        lowest = min(level_of[t] for t in genre_policy.EXCLUDE_TIERS)
        self._exclude_masks = self.family_masks if lowest == 2 else {fam: lv >= lowest for fam, lv in levels.items()}
        self._lean_known = self._lean_table[self._row_level]
        if genre_policy.STORE_DISPLAY:
            self._shown_bits = loaded.sourced

    def exclusion_mask(self, family: str) -> np.ndarray:
        """Tracks a "no <family>" rule keeps out: the tiers genre_policy.EXCLUDE_TIERS names, sourced or strong by default."""
        return self._exclude_masks[family]

    def family_lean(self, family: str) -> np.ndarray:
        """How far each track leans toward `family`: its tier's weight in that family, 0 where it has none."""
        if self._levels is None:
            return self.family_masks[family].astype("float32")
        return self._lean_table[self._levels[family]]

    @property
    def lean_known(self) -> np.ndarray:
        """Each track's best tier weight in any family: 1 where a family is sourced, 0 where nobody has said."""
        if self._lean_known is None:
            return self.has_family.astype("float32")
        return self._lean_known

    def lean_families_at(self, i: int) -> dict[str, float]:
        """Every family track `i` carries at any tier, with that tier's weight."""
        if self._levels is None:
            return {fam: 1.0 for fam in self.families_at(i)}
        return {fam: self._lean_weights[int(lv[i])] for fam, lv in self._levels.items() if lv[i]}

    def tracks_at(self, idx: np.ndarray | list[int]) -> list[Track]:
        return [self.track_at(int(i)) for i in idx]

    def indices_for(self, track_ids: list[str]) -> np.ndarray:
        return np.asarray([self.id_to_idx[t] for t in track_ids if t in self.id_to_idx], dtype="int64")

    # ------------------------------------------------------------------ search
    def search(self, query: str, limit: int = 10) -> list[Track]:
        """Name / artist search: FTS prefix match on every word first, fuzzy fallbacks for typos."""
        q = _APOSTROPHES.sub("'", fold(query.strip()))
        if not q:
            return []
        tokens = [t for t in re.split(r"[^\w']+", q) if t]
        meaningful = [t for t in tokens if t not in SEARCH_STOPWORDS] or tokens
        asked = ""  # the last word, where it may ask for a version rather than name the song
        if self.version is not None and len(meaningful) > 2 and meaningful[-1] in SEARCH_VERSION_NOUNS:
            if meaningful[-2] in SEARCH_VERSION_WORDS:  # "canlı versiyonu": the noun goes, the word decides
                meaningful.pop()
        if self.version is not None and len(meaningful) > 1 and meaningful[-1] in SEARCH_VERSION_WORDS:
            asked = meaningful.pop()
        q_clean = _score_text(" ".join(meaningful))
        expr = " AND ".join(_fts_term(t) for t in meaningful)  # FTS5 wants AND spelled out before a "("
        cand = self._fts_rows(expr, max(300, limit * 30))
        if len(cand) == 0:
            cand = self._within_artist(meaningful, limit)
        if len(cand) == 0:
            hits = process.extract(q_clean, self._fuzzy_text, scorer=fuzz.token_set_ratio, limit=limit * 3, score_cutoff=70)
            if not hits:
                hits = process.extract(q_clean, self._fuzzy_text, scorer=fuzz.WRatio, limit=limit * 3, score_cutoff=85)
            cand = np.asarray([self._fuzzy_idx[h[2]] for h in hits], dtype="int64")
            if len(cand) == 0:
                return []
        # rank: how completely the query is covered; the version asked for (the original unless the
        # query ends in "live", "remix"...); a title the query says every word of ("Geceler" before
        # "Haram Geceler"), the closest whole first, where what names a release rather than a take
        # does not count (the matcher's cleaning: "Peaches (feat. Daniel Caesar & Giveon)" is
        # "Peaches", "La Javanaise (mono version)" "La Javanaise", while "(house mix)" stays);
        # then popularity, then curated metadata
        scores = np.asarray([fuzz.token_set_ratio(q_clean, self._search_text(int(i))) for i in cand], dtype="float32")
        names = [str(self.df["name"].iat[int(i)]) for i in cand]
        wanted = "original"
        # a last word that belongs to a title found is the title's ("Show Me How to Live")
        best = np.flatnonzero(scores == scores.max())
        if asked and not any(asked in _words(_TITLE_EXTRAS.sub("", names[k])) for k in best):
            wanted = SEARCH_VERSION_WORDS[asked]
        fits = (self.version[cand] == wanted) if self.version is not None else np.ones(len(cand), dtype=bool)
        said = _words(q)
        from caracal.matching import clean_title  # here: caracal.youtube, which it reads, imports this module

        stems = [clean_title(name) for name in names]
        covered = np.asarray([_words(stem) <= said for stem in stems], dtype=bool)
        artists = [str(self.df["primary_artist"].iat[int(i)]) for i in cand]
        plain = [
            " ".join(w for w in _score_text(f"{t} {a}").split() if w not in SEARCH_STOPWORDS)
            for t, a in zip(stems, artists, strict=True)
        ]
        closeness = np.asarray(
            [fuzz.token_sort_ratio(q_clean, p) if c else 0.0 for p, c in zip(plain, covered, strict=True)], dtype="float32"
        )
        keys = (closeness, covered.astype("int8"), fits.astype("int8"), scores)
        order = np.lexsort((-self.known[cand].astype("int8"), -self.search_popularity[cand], *(-k for k in keys)))
        return self.tracks_at(cand[order][:limit])

    def _within_artist(self, words: list[str], limit: int) -> np.ndarray:
        """A title the prefix search cannot find as it was typed ("Bu Şarkılarda Olmasa" where
        MusicBrainz writes "Bu Şarkılar da Olmasa"): the longest run of the query's first or last
        words that names an artist, and the rest spelled nearly as one of that artist's titles,
        cleaned as the matcher cleans them. Letter by letter: a looser measure (WRatio) lets one
        shared word ("me") join "Make Me Wanna Holler" to "Fool of Me". The typo fallback after
        this reads only the most popular records."""
        from caracal.matching import clean_title  # here: caracal.youtube, which it reads, imports this module

        for k in range(len(words) - 1, 0, -1):
            for artist, title in ((words[:k], words[k:]), (words[-k:], words[:-k])):
                rows = self._fts_rows(f"artist:{_fts_phrase(' '.join(artist))}", 20_000)
                if len(rows) == 0:
                    continue
                names = [_score_text(clean_title(str(self.df["name"].iat[int(i)]))) for i in rows]
                hits = process.extract(_score_text(" ".join(title)), names, scorer=fuzz.ratio, limit=limit * 3, score_cutoff=85)
                if hits:
                    return rows[[h[2] for h in hits]]
        return np.asarray([], dtype="int64")

    def colisten(self, weights: dict[int, float]) -> np.ndarray | None:
        """Per track, how strongly its artist is co-listened with these artists (artist code ->
        weight; only positive weights count), scaled so the strongest is 1. None without
        co-listening data or without a neighbour to lift."""
        if self.neighbours is None:
            return None
        offsets, dst, w = self.neighbours
        table = np.zeros(self.n_artist_codes, dtype="float32")
        for code, weight in weights.items():
            if weight > 0 and 0 <= code < self.n_artist_codes:
                lo, hi = offsets[code], offsets[code + 1]
                np.add.at(table, dst[lo:hi], weight * w[lo:hi])
        top = float(table.max()) if len(table) else 0.0
        if top <= 0:
            return None
        return (table / top)[self.artist_codes]

    def video_candidates(self, track_id: str) -> list[str]:
        """YouTube videos known to play this record, to check before searching."""
        return self._video_candidates.get(track_id, [])

    def apple_song(self, track_id: str) -> int | None:
        """The Apple Music song id known for this record, if MusicBrainz names one."""
        return self._apple_songs.get(track_id)

    def similar_songs(self, weights: dict[int, float]) -> np.ndarray | None:
        """Per track, how strongly ListenBrainz's listeners play it beside these tracks (row -> weight;
        only positive weights count), scaled so the strongest is 1. None without song-level
        co-listening or without a neighbour to lift."""
        if self.song_neighbours is None:
            return None
        offsets, dst, w = self.song_neighbours
        out = np.zeros(self.size, dtype="float32")
        for row, weight in weights.items():
            if weight > 0 and 0 <= row < self.size:
                lo, hi = offsets[row], offsets[row + 1]
                np.add.at(out, dst[lo:hi], weight * w[lo:hi])
        top = float(out.max()) if len(out) else 0.0
        if top <= 0:
            return None
        return out / top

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

    def genre_mask(self, word: str, exclude: bool = False) -> np.ndarray:
        """Boolean mask of tracks matching a genre word (family name, alias, or a genre token/phrase).

        A family word matches the tiers a filter trusts, or with `exclude` the tiers an exclusion
        does; a genre phrase matches the datasets' own genre text either way.
        """
        fam = self.resolve_family(word)
        if fam is not None:
            return self.exclusion_mask(fam) if exclude else self.family_masks[fam]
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
                if str(rule.get("feature", "")).lower() in ("genre", "family"):
                    keep_out = self.genre_mask(str(rule.get("value")), exclude=True)
                else:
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
                if self.can_filter("explicit"):  # else the command says so (routers/command.py)
                    mask &= (self.explicit == bool(val)) & self.explicit_known
            elif f in NUMERIC_FEATURES:
                col = self._cols.get(f)
                if col is None:  # a measurement this catalog does not have: unknown never satisfies a rule
                    mask &= self._nothing
                    continue
                mask &= _numeric_rule(col, op, val)
                if f == "year":
                    mask &= self.year > 0
                elif f == "popularity":
                    mask &= self.pop_known
            # unknown features are ignored on purpose (the interpreter is allowed to be creative)
        return mask

    # ------------------------------------------------------------------ vectors
    def vector_from_tracks(self, idx: np.ndarray, weights: np.ndarray | None = None) -> np.ndarray | None:
        if len(idx) == 0 or not self.X.shape[1]:  # nothing to average, or no features to average over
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
