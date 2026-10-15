"""Write the model's half of each song's card: language, themes, occasions, moods, one sentence.

The catalog knows a song's name, artist, year and genres; it does not know that a song is about
Istanbul, that it belongs at a wedding, or that its lyrics are in Turkish. A model knows that for
music it actually knows, and the contract here is that it must say so: cards come back with a
confidence, and "low" with empty lists is the right answer for a song the model has never heard of.
Those are kept out of the text index.

Work is ordered the way the roadmap asks: what listeners asked for or played first, then what they
liked, then new songs without audio features, then what gets recommended or charts, then the rest of
the working set. Runs are resumable: a track that already has a card from this model and prompt
version is skipped, so an interrupted run costs nothing to repeat.

There are two ways to run it. Live, eight requests at a time, when the cards are wanted now; or
through the Batch API, which costs half as much and answers within a day — the right choice for a
run that covers the catalog, and the reason submitting and collecting are separate commands.

For the catalog rebuilt from open sources (docs/rebuild.md), --data-dir data/mb reads its records
and keeps its batches beside it. The history's songs still come first, carried over to the new ids
by its id_remap.parquet, and the rest follow plan_cards.py's order rather than popularity, which is
ranked within each language there. The cards go to the same database, under the new ids, so the
history migration carries them over at the switch. A reasoning model (gpt-5-nano) can be asked to
think less with --effort; its reasoning is billed as output.

Usage:
  uv run --directory backend python scripts/enrich_cards.py --model gpt-5.4-nano --limit 500
  uv run --directory backend python scripts/enrich_cards.py --model gpt-5.4-nano --limit 260000 --batch
  uv run --directory backend python scripts/enrich_cards.py --collect
  uv run --directory backend python scripts/enrich_cards.py --data-dir ../data/mb --model gpt-5-nano \
      --effort minimal --limit 200000 --batch
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import yaml
from llm_answers import PRICES, match_answers, read_batch_line
from openai import OpenAI
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from caracal.catalog import fold
from caracal.config import get_settings
from caracal.db import Feedback, Play, Recommendation, TrackCard, get_session

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
SUITE = Path(__file__).resolve().parents[1] / "evals" / "asks.yaml"

SEP = "\x1f"  # the catalog joins list-valued columns with a unit separator
PROMPT_VERSION = 1
BATCH = 16
# an exhausted account or a revoked key answers instantly and forever; without this the run would
# burn through every remaining batch printing the same error
GIVE_UP_AFTER = 20
REASONING: dict | None = None  # {"effort": ...} for a reasoning model, from --effort

SYSTEM = """You write short knowledge cards for songs so a music app can match listener requests to them.

For each song give:
- language: the language of the lyrics ("Turkish", "English", …), or "Instrumental", or "Unknown".
- themes: up to 4 things the lyrics are about (heartbreak, a named city, protest, friendship …).
- occasions: up to 3 moments the song fits (wedding, workout, road trip, funeral, studying …).
- moods: up to 3 mood words.
- summary: one English sentence describing the song.
- confidence: "high" only if you genuinely know this exact song, "medium" if you know the artist or
  can tell from the genre, "low" if you are guessing.

Never invent facts for a song you do not know: answer with empty lists, "Unknown" and "low". A gap is
useful; a wrong theme is not. Return one card per song, with the id you were given."""


class Card(BaseModel):
    id: str
    language: str = "Unknown"
    themes: list[str] = Field(default_factory=list)
    occasions: list[str] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)
    summary: str = ""
    confidence: str = "low"


class Cards(BaseModel):
    cards: list[Card]


def suite_track_ids(df: pd.DataFrame) -> list[str]:
    """The songs the ask suite expects to see: the pilot must cover them or it measures nothing."""
    scenarios = yaml.safe_load(SUITE.read_text())
    wants = [w for s in scenarios for w in s.get("expect", {}).get("queue", {}).get("any_of_tracks", [])]
    names, artists = df["name"].map(fold), df["primary_artist"].map(fold)
    ids: list[str] = []
    for want in wants:
        name, _, artist = want.partition("|")
        mask = names.str.contains(fold(name), regex=False)
        if artist:
            mask &= artists.str.contains(fold(artist), regex=False)
        hit = df.loc[mask].sort_values("popularity", ascending=False).head(3)
        ids += list(hit["id"])
    return ids


def unknown_to(session, df: pd.DataFrame, model: str, min_popularity: int) -> list[str]:
    """The songs `model` said it did not know, best known first.

    A "low" card is an honest answer, not a failure, but it is an answer about a model as much as
    about a song: gpt-5.4-nano calls M83's "Midnight City" unknown, and a larger writer does not.
    Asking a better model only about those is where the money buys the most coverage per song.
    """
    low = {
        t for (t,) in session.execute(select(TrackCard.track_id).where(TrackCard.model == model, TrackCard.confidence == "low"))
    }
    pool = df[df["id"].isin(low)]
    if min_popularity:
        pool = pool[pool["popularity"] >= min_popularity]
    return list(pool.sort_values("popularity", ascending=False)["id"])


def priority_ids(session, df: pd.DataFrame, remap: dict[str, str] | None = None, order: list[str] | None = None) -> list[str]:
    """Roadmap order: asked for or played, then liked, then new, then recommended, then the rest.

    For the rebuilt catalog the history is still on the old ids, which `remap` carries over, and
    `order` (plan_cards.py's) replaces both popularity sorts: popularity is ranked within a language
    there, and no record has audio features."""
    known = set(df["id"])
    out: list[str] = []
    seen: set[str] = set()

    def add(ids) -> None:
        for tid in ids:
            tid = remap.get(tid, tid) if remap else tid
            if tid in known and tid not in seen:
                seen.add(tid)
                out.append(tid)

    add(t for (t,) in session.execute(select(Play.track_id).order_by(Play.started_at.desc()).limit(5000)))
    add(t for (t,) in session.execute(select(Feedback.track_id).where(Feedback.kind == "like")))
    if order is None:
        add(df.loc[~df["has_features"]].sort_values("popularity", ascending=False)["id"])
    add(t for (t,) in session.execute(select(Recommendation.track_id).order_by(Recommendation.created_at.desc()).limit(20000)))
    add(order if order is not None else df.sort_values("popularity", ascending=False)["id"])
    return out


def listing_for(rows: pd.DataFrame) -> str:
    return "\n".join(
        f"id={r.id} | {r.name} — {r.primary_artist}"
        + (f" ({int(r.year)})" if r.year > 0 else "")
        + (f" genres={', '.join(str(r.genres).split(SEP)[:3])}" if r.genres else "")
        for r in rows.itertuples()
    )


def text_format() -> dict:
    """The structured-output block for one Cards answer.

    Built by the SDK's own converter rather than by hand: strict mode wants every property required
    and additionalProperties false at every level, and a schema the API rejects would only be found
    out a day later, when the batch came back empty.
    """
    from openai.lib._parsing._responses import type_to_text_format_param

    return dict(type_to_text_format_param(Cards))


def ask(client: OpenAI, model: str, rows: pd.DataFrame) -> tuple[list[Card], tuple[int, int]]:
    resp = client.responses.parse(
        model=model,
        input=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": listing_for(rows)}],
        text_format=Cards,
        **({"reasoning": REASONING} if REASONING else {}),
    )
    parsed = resp.output_parsed
    return (parsed.cards if parsed else []), (resp.usage.input_tokens, resp.usage.output_tokens)


def request_line(custom_id: str, model: str, rows: pd.DataFrame) -> dict:
    """One line of a batch file: the same question the live path asks, of the same endpoint."""
    return {
        "custom_id": custom_id,
        "method": "POST",
        "url": "/v1/responses",
        "body": {
            "model": model,
            "input": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": listing_for(rows)}],
            "text": {"format": text_format()},
            **({"reasoning": REASONING} if REASONING else {}),
        },
    }


def answer_of(line: dict) -> tuple[list[Card], tuple[int, int]]:
    """The cards in one line of a finished batch's output, or nothing when that request failed."""
    out = read_batch_line(line)
    tokens = (out.usage.input, out.usage.output)
    if not out.text:
        return [], tokens
    try:
        return Cards.model_validate_json(out.text).cards, tokens
    except ValidationError:
        return [], tokens


def store(session, model: str, cards: list[Card], valid: set[str]) -> int:
    """Write the cards for songs we actually asked about; a card for anything else is not evidence."""
    kept = 0
    for c in cards:
        if c.id not in valid:
            continue
        session.merge(
            TrackCard(
                track_id=c.id,
                model=model,
                prompt_version=PROMPT_VERSION,
                language=c.language[:24],
                themes=c.themes[:4],
                occasions=c.occasions[:3],
                moods=c.moods[:3],
                summary=c.summary[:300],
                confidence=c.confidence if c.confidence in ("high", "medium", "low") else "low",
            )
        )
        kept += 1
    return kept


def store_answers(session, model: str, asked: list[str], cards: list[Card]) -> tuple[int, int]:
    """Write one request's cards, each under the song it answers; returns the cards written and how many
    of them were matched by position because the model miscopied the id (llm_answers.match_answers)."""
    pairs, counts = match_answers(asked, cards, lambda c: c.id)
    matched = [c if c.id == tid else c.model_copy(update={"id": tid}) for tid, c in pairs]
    return store(session, model, matched, set(asked)), counts.by_position


# ----------------------------------------------------------------------------- the batch path

BATCH_STATE = DATA / "enrich_batches.json"
MAX_REQUESTS = 50_000  # the provider's limit for one batch file


def batches_on_file() -> list[dict]:
    return json.loads(BATCH_STATE.read_text()) if BATCH_STATE.exists() else []


def remember_batch(entry: dict) -> None:
    BATCH_STATE.write_text(json.dumps(batches_on_file() + [entry], indent=1))


def submit(client: OpenAI | None, model: str, by_id: pd.DataFrame, todo: list[str], out_dir: Path) -> int:
    """Send the work as batch jobs: half the price, answered within a day.

    The file, the batch id and which songs went into it are written down before anything is sent, so
    a collect run later needs nothing but the state file.
    """
    groups = [todo[i : i + BATCH] for i in range(0, len(todo), BATCH)]
    for part, start in enumerate(range(0, len(groups), MAX_REQUESTS)):
        chunk = groups[start : start + MAX_REQUESTS]
        path = out_dir / f"enrich_{model}_{PROMPT_VERSION}_{part}.jsonl"
        songs: list[str] = []
        with path.open("w") as fh:
            for i, ids in enumerate(chunk):
                fh.write(json.dumps(request_line(f"r{i}", model, by_id.loc[ids].reset_index()), ensure_ascii=False) + "\n")
                songs += ids
        if client is None:  # --dry-run: the file is the thing worth reading before spending anything
            print(f"  {path.name}: {len(chunk):,} requests, {len(songs):,} songs, {path.stat().st_size / 1e6:.1f} MB")
            continue
        uploaded = client.files.create(file=path.open("rb"), purpose="batch")
        batch = client.batches.create(input_file_id=uploaded.id, endpoint="/v1/responses", completion_window="24h")
        remember_batch(
            {
                "id": batch.id,
                "model": model,
                "prompt_version": PROMPT_VERSION,
                "songs": songs,
                "batch_size": BATCH,
                "file": str(path),
            }
        )
        print(f"  batch {batch.id}: {len(chunk):,} requests, {len(songs):,} songs, status {batch.status}")
    if client is not None:
        where = "" if BATCH_STATE.parent == DATA else f" --data-dir {BATCH_STATE.parent}"
        print(f"\nSent. Collect them with:  uv run --directory backend python scripts/enrich_cards.py --collect{where}")
    return 0


def collect(client: OpenAI, session) -> int:
    """Write the cards from every batch that has finished, and say where the others stand."""
    pending: list[dict] = []
    total, tok_in, tok_out, recovered, models = 0, 0, 0, 0, set()
    for entry in batches_on_file():
        batch = client.batches.retrieve(entry["id"])
        if batch.status != "completed":
            pending.append(entry)
            counts = getattr(batch, "request_counts", None)
            done = f", {counts.completed:,}/{counts.total:,} done" if counts else ""
            print(f"  {entry['id']}: {batch.status}{done}")
            continue
        models.add(entry["model"])
        size, kept = int(entry.get("batch_size", BATCH)), 0
        output = client.files.content(batch.output_file_id).text if batch.output_file_id else ""  # none when all failed
        if output:  # kept, so the cards can be written again into another database (a later migration)
            raw = BATCH_STATE.parent / "raw"
            raw.mkdir(parents=True, exist_ok=True)
            (raw / f"enrich_out_{entry['id']}.jsonl").write_text(output)
        for raw in output.splitlines():
            if not raw.strip():
                continue
            line = json.loads(raw)
            cards, (ti, to) = answer_of(line)
            tok_in, tok_out = tok_in + ti, tok_out + to
            k = int(str(line["custom_id"])[1:])
            asked = entry["songs"][k * size : (k + 1) * size]
            written, by_position = store_answers(session, entry["model"], asked, cards)
            kept, recovered = kept + written, recovered + by_position
        session.commit()
        total += kept
        failed = ""
        if batch.error_file_id:
            n = len(client.files.content(batch.error_file_id).text.strip().splitlines())
            failed = f", {n} requests failed and are left for a later run"  # nothing is half-written
        print(f"  {entry['id']}: completed, {kept:,} cards{failed}")
    # written before the cost is worked out, so a crash below cannot make a finished batch look pending
    BATCH_STATE.write_text(json.dumps(pending, indent=1))
    print(f"\n{total:,} cards written, {len(pending)} batch(es) still running")
    print(f"  recovered by position: {recovered}")
    if total:
        p_in, p_out = PRICES.get(next(iter(models)), (0.0, 0.0))
        cost = (tok_in / 1e6 * p_in + tok_out / 1e6 * p_out) / 2  # batch work is charged at half
        print(f"  tokens: {tok_in:,} in + {tok_out:,} out; about ${cost:.2f} at the batch rate")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="defaults to the configured OPENAI_MODEL")
    ap.add_argument("--limit", type=int, default=500, help="how many tracks to card in this run")
    ap.add_argument("--include-suite", action="store_true", help="cover the ask suite's expected songs first")
    ap.add_argument("--obscure", type=int, default=0, help="add N little-known tracks: does the model admit it?")
    ap.add_argument("--redo-low", default="", help="ask only about the songs THIS model said it did not know")
    ap.add_argument("--min-popularity", type=int, default=0, help="with --redo-low: skip songs less popular than this")
    ap.add_argument("--workers", type=int, default=8, help="requests in flight at once (the live path)")
    ap.add_argument("--batch", action="store_true", help="send the work to the Batch API: half price, within a day")
    ap.add_argument("--collect", action="store_true", help="write the cards from batches that have finished")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--data-dir", type=Path, default=None, help="the catalog to card (default data/); data/mb for the rebuilt one"
    )
    ap.add_argument("--effort", choices=["minimal", "low", "medium", "high"], help="reasoning effort, for a reasoning model")
    args = ap.parse_args()

    global BATCH_STATE, REASONING
    data = args.data_dir or DATA
    if args.data_dir:
        BATCH_STATE = data / "enrich_batches.json"
    REASONING = {"effort": args.effort} if args.effort else None
    settings = get_settings()
    model = args.model or settings.openai_model
    if args.collect:
        return collect(OpenAI(api_key=settings.openai_api_key, timeout=180), next(get_session()))
    df = pd.read_parquet(
        data / "catalog.parquet",
        columns=["id", "name", "primary_artist", "year", "genres", "popularity", "pop_known", "has_features"],
    )
    df = df[df["pop_known"]].reset_index(drop=True)
    session = next(get_session())
    done = {
        t
        for (t,) in session.execute(
            select(TrackCard.track_id).where(TrackCard.model == model, TrackCard.prompt_version == PROMPT_VERSION)
        )
    }

    wanted: list[str] = []
    if args.include_suite:
        wanted += suite_track_ids(df)
    if args.obscure:
        quiet = df[df["popularity"] <= df["popularity"].median()]
        wanted += list(quiet.sample(min(args.obscure, len(quiet)), random_state=7)["id"])
    if args.redo_low:
        # only the gaps the other model left: the usual priority order would spend the run on songs
        # that already have a card
        wanted += unknown_to(session, df, args.redo_low, args.min_popularity)
    else:
        remap = order = None
        if (data / "id_remap.parquet").exists():
            pairs = pd.read_parquet(data / "id_remap.parquet", columns=["track_id", "id"])
            remap = dict(zip(pairs["track_id"], pairs["id"], strict=True))
        if (data / "card_order.parquet").exists():
            order = list(pd.read_parquet(data / "card_order.parquet", columns=["id"])["id"])
        wanted += priority_ids(session, df, remap, order)
    todo, seen = [], set(done)
    for tid in wanted:
        if tid not in seen:
            seen.add(tid)
            todo.append(tid)
        if len(todo) >= args.limit:
            break

    by_id = df.set_index("id")
    print(f"model {model}, prompt v{PROMPT_VERSION}: {len(done):,} cards already written, {len(todo):,} to write")
    if args.batch:
        (data / "raw").mkdir(parents=True, exist_ok=True)
    if args.batch and args.dry_run and todo:
        return submit(None, model, by_id, todo, data / "raw")
    if args.dry_run or not todo:
        for tid in todo[:5]:
            r = by_id.loc[tid]
            print(f"  {r['name'][:34]:<34} {r['primary_artist'][:18]:<18} {int(r['year']) or '-'}")
        return 0

    client = OpenAI(api_key=settings.openai_api_key, timeout=180, max_retries=3)
    if args.batch:
        return submit(client, model, by_id, todo, data / "raw")
    t0, tok_in, tok_out, kept, asked, recovered = time.time(), 0, 0, 0, 0, 0
    batches = [by_id.loc[todo[i : i + BATCH]].reset_index() for i in range(0, len(todo), BATCH)]

    def work(rows: pd.DataFrame):
        return rows, ask(client, model, rows)

    # one batch at a time is a round trip per 16 songs; the whole hot tier would take days. The
    # requests are independent, so they go out together; only the writes are serialised, because
    # SQLite takes one writer.
    failures = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(work, b) for b in batches]
        for future in as_completed(futures):
            if failures >= GIVE_UP_AFTER:
                for f in futures:
                    f.cancel()
                break
            try:
                rows, (cards, (ti, to)) = future.result()
            except Exception as exc:  # a batch that fails is left for the next run, never half-written
                failures += 1
                print(f"  a batch failed ({type(exc).__name__}: {str(exc)[:80]})", flush=True)
                if failures == GIVE_UP_AFTER:
                    print(f"  {failures} batches in a row failed; stopping. Re-run to continue where this left off.", flush=True)
                continue
            failures = 0
            tok_in, tok_out, asked = tok_in + ti, tok_out + to, asked + len(rows)
            written, by_position = store_answers(session, model, list(rows["id"]), cards)
            kept, recovered = kept + written, recovered + by_position
            session.commit()
            if asked % (BATCH * 16) < BATCH or asked >= len(todo):
                rate = asked / max(1e-9, time.time() - t0)
                eta = (len(todo) - asked) / max(rate, 0.1) / 60
                print(f"  {kept:,}/{len(todo):,} cards  {rate:.1f} songs/s  eta {eta:.0f} min", flush=True)

    if failures >= GIVE_UP_AFTER:
        print("  stopped early: the provider kept refusing. Nothing was lost; re-run when it is available again.")
    p_in, p_out = PRICES.get(model, (0.0, 0.0))
    cost = tok_in / 1e6 * p_in + tok_out / 1e6 * p_out
    print(f"\n{kept:,} cards in {time.time() - t0:.0f}s")
    print(f"  recovered by position: {recovered}")
    print(f"  tokens: {tok_in:,} in + {tok_out:,} out  ({tok_in / max(kept, 1):.0f} + {tok_out / max(kept, 1):.0f} per song)")
    print(f"  cost: ${cost:.3f} for this run; ${cost / max(kept, 1) * 283_000:.0f} for the 283k hot tier at this rate")
    rows = session.execute(select(TrackCard).where(TrackCard.model == model)).scalars().all()
    conf = pd.Series([r.confidence for r in rows]).value_counts()
    print(f"  confidence: {json.dumps(conf.to_dict())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
