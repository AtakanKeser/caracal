"""One knowledge card per track, and a multilingual text index over the cards.

A card is what the app knows about a song written as a sentence: the metadata part is deterministic
(name, artist, year, genres, region — never an invented value), and an enrichment part written by a
model later (themes, occasions, moods) is appended when `track_cards` holds one. Both halves are
embedded with multilingual-e5-small, which matches a Turkish request against an English card, so a
listener asking for "düğün için şarkılar" can reach a song whose card says "wedding".

Rebuilding is cheap and resumable: vectors are written straight into a memory-mapped file and a
sidecar records how far it got, so an interrupted run continues instead of starting over.

For the catalog rebuilt from open sources, --data-dir reads its records and writes its index beside
it, and --only-carded keeps to the records a model was asked about: all three million would take
4.6 GB of vectors, and a card without the model's half is searched by name, which FTS does. The app
reads the hot tier.

Usage: uv run --group ml --directory backend python scripts/build_cards.py [--tier hot|all]
       uv run --group ml --directory backend python scripts/build_cards.py --tier hot --data-dir ../data/mb \
           --only-carded --card-model gpt-5.4-nano
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"

SEP = "\x1f"  # the catalog joins list-valued columns with a unit separator
# multilingual-e5-base over -small: measured on the same 25 knowledge scenarios and the same cards,
# it wins at every index size tried (429 → 60k cards), by 12 to 20 points of recall@5. It costs 768
# dimensions instead of 384 and about three times the build time.
MODEL = "intfloat/multilingual-e5-base"
CARD_VERSION = 2  # bump when the card wording changes; the sidecar then refuses a stale resume
BATCH = 256
COLUMNS = ["id", "name", "primary_artist", "artists", "year", "genres", "region", "explicit", "explicit_known", "pop_known"]


def split(value: object) -> list[str]:
    text = str(value or "")
    return [p for p in text.split(SEP) if p]


def metadata_card(row: tuple) -> str:
    """The part of a card that is simply true. A value nobody knows is left out, never guessed."""
    artists = split(row.artists) or [row.primary_artist]
    parts = [f'"{row.name}" by {", ".join(artists[:3])}']
    if row.year > 0:
        parts.append(f"released {int(row.year)}")
    card = ", ".join(parts) + "."
    genres = split(row.genres)[:4]
    if genres:
        card += f" Style: {', '.join(genres)}."
    if row.region:
        card += f" {str(row.region).capitalize()} music."
    if row.explicit_known and row.explicit:
        card += " Explicit lyrics."
    return card


def enrichment(db: Path, model: str | None = None) -> dict[str, str]:
    """The model-written half, if any: themes, occasions and moods recorded by enrich_cards.py.

    Written as plain sentences and placed before the metadata, which measured better than any other
    arrangement tried (28% recall@5 against 16% for the same words appended after the title): a
    request about what a song is *about* should not have to outrank every song whose title happens
    to share a word with it.
    """
    if not db.exists():
        return {}
    sql = "SELECT track_id, model, themes, occasions, moods, summary, confidence FROM track_cards"
    params: tuple = ()
    if model:  # two models' cards can sit side by side while one is being chosen
        sql += " WHERE model = ?"
        params = (model,)
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
        try:
            rows = pd.read_sql_query(sql, con, params=params)
        except pd.errors.DatabaseError:
            return {}
    # Several models' cards can sit side by side, and they disagree: gpt-5.4-nano calls half of the
    # best-known songs unknown and gpt-5.4-mini knows them. Take the most confident card for each
    # song, and at equal confidence the larger writer, rather than whichever row the query returned
    # last.
    rank = {"high": 2, "medium": 1, "low": 0}
    strength = {"gpt-5.4-mini": 2, "gpt-5.4-nano": 1}
    if "model" in rows.columns:
        rows = (
            rows.assign(
                _c=rows["confidence"].map(lambda c: rank.get(str(c), 0)),
                _m=rows["model"].map(lambda m: strength.get(str(m), 0)),
            )
            .sort_values(["_c", "_m"])
            .drop(columns=["_c", "_m"])
        )
    out: dict[str, str] = {}
    for r in rows.itertuples():
        if r.confidence == "low":
            continue  # the model said it was guessing; a guess in the index is worse than a gap
        bits = []
        for template, value in (
            ("A song about {}.", r.themes),
            ("Good for {}.", r.occasions),
            ("It feels {}.", r.moods),
        ):
            items = json.loads(value or "[]")
            if items:
                bits.append(template.format(", ".join(items)))
        if r.summary:
            bits.append(str(r.summary))
        if bits:
            out[r.track_id] = " ".join(bits) + " "
    return out


def carded_ids(db: Path) -> set[str]:
    """Every song a model has written a card for, whatever it answered."""
    if not db.exists():
        return set()
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
        return {t for (t,) in con.execute("SELECT DISTINCT track_id FROM track_cards")}


def encode(cards: list[str], out: np.ndarray, start: int, model, note) -> None:
    for i in range(start, len(cards), BATCH):
        chunk = [f"passage: {c}" for c in cards[i : i + BATCH]]
        out[i : i + len(chunk)] = model.encode(chunk, batch_size=BATCH, normalize_embeddings=True).astype("float16")
        note(i + len(chunk))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", choices=["hot", "all"], default="all", help="hot = the popularity-known working set")
    ap.add_argument("--db", type=Path, default=DATA / "caracal.sqlite3")
    ap.add_argument("--card-model", default=None, help="use only this model's enrichment (default: any)")
    ap.add_argument("--restart", action="store_true", help="ignore an unfinished run and start over")
    ap.add_argument("--data-dir", type=Path, default=None, help="the catalog to index (default data/)")
    ap.add_argument("--only-carded", action="store_true", help="only the records a model has written a card for")
    args = ap.parse_args()

    t0 = time.time()
    data = args.data_dir or DATA
    df = pd.read_parquet(data / "catalog.parquet", columns=COLUMNS)
    if args.tier == "hot":
        df = df[df["pop_known"]].copy()
    if args.only_carded:
        df = df[df["id"].isin(carded_ids(args.db))].copy()
    print(f"{len(df):,} tracks ({args.tier} tier{', carded only' if args.only_carded else ''})")

    extra = enrichment(args.db, args.card_model)
    cards = [metadata_card(r) for r in df.itertuples()]
    if extra:
        cards = [extra.get(tid, "") + c for c, tid in zip(cards, df["id"], strict=True)]
    print(f"cards written in {time.time() - t0:.0f}s; {len(extra):,} carry model-written knowledge")
    print(f"  example: {cards[0][:150]}")

    vec_path = data / f"card_vectors_{args.tier}.f16.npy"
    card_path = data / f"cards_{args.tier}.parquet"
    side_path = vec_path.with_suffix(".progress.json")
    state = {"model": MODEL, "card_version": CARD_VERSION, "rows": len(cards), "done": 0}
    changed: np.ndarray | None = None
    if not args.restart and side_path.exists() and vec_path.exists():
        old = json.loads(side_path.read_text())
        if all(old.get(k) == state[k] for k in ("model", "card_version", "rows")):
            state = old
            if state["done"] >= len(cards) and card_path.exists():
                # a finished index: only the cards whose text actually changed need embedding again,
                # which is how enrichment arrives — a few thousand at a time, not 283k
                previous = pd.read_parquet(card_path)
                if list(previous["id"]) == list(df["id"]):
                    changed = np.flatnonzero(previous["card"].to_numpy() != np.array(cards, dtype=object))
                    print(f"  {len(changed):,} cards changed since the last build")
            else:
                print(f"  resuming at {state['done']:,}")

    from sentence_transformers import SentenceTransformer  # a 500 MB import: only when actually building

    model = SentenceTransformer(MODEL)
    dim = int(model.get_sentence_embedding_dimension())
    mode = "r+" if state["done"] and vec_path.exists() else "w+"
    vectors = np.lib.format.open_memmap(vec_path, mode=mode, dtype="float16", shape=(len(cards), dim))

    t1, last = time.time(), state["done"]

    def note(done: int) -> None:
        nonlocal last
        state["done"] = done
        if done - last >= 50_000 or done == len(cards):
            side_path.write_text(json.dumps(state))
            vectors.flush()
            rate = (done - state.get("resume_from", 0)) / max(1e-9, time.time() - t1)
            print(f"  {done:,}/{len(cards):,}  {rate:.0f}/s  eta {(len(cards) - done) / max(rate, 1) / 60:.0f} min")
            last = done

    if changed is not None:
        for start in range(0, len(changed), BATCH):
            rows = changed[start : start + BATCH]
            chunk = [f"passage: {cards[i]}" for i in rows]
            vectors[rows] = model.encode(chunk, batch_size=BATCH, normalize_embeddings=True).astype("float16")
        print(f"  re-embedded {len(changed):,} changed cards")
    else:
        state["resume_from"] = state["done"]
        encode(cards, vectors, state["done"], model, note)
    state["done"] = len(cards)
    vectors.flush()
    side_path.write_text(json.dumps(state))

    knowledge = np.array([tid in extra for tid in df["id"]], dtype=bool)
    pd.DataFrame({"id": df["id"].to_numpy(), "card": cards, "knowledge": knowledge}).to_parquet(card_path, index=False)
    (data / "cards_meta.json").write_text(
        json.dumps({"model": MODEL, "dim": dim, "card_version": CARD_VERSION, "tier": args.tier, "rows": len(cards)})
    )
    print(f"\n{len(cards):,} cards -> {vec_path.name} ({vectors.nbytes / 1e6:.0f} MB) in {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
