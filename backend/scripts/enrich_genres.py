"""Ask a model for the genre families of the songs listeners know that the datasets left without one.

About 54,600 songs with a popularity of 40 or more carry no genre of the datasets' own, so no genre
filter finds them and no lean moves them, and a model knows many of them. Its answers are guesses and
are kept as guesses: they go to the genre_labels table under the model and prompt version that wrote
them, nothing is shown to a listener, and scripts/build_genre_tiers.py decides under
caracal/genre_policy.py how far each one is trusted. An answer goes under the bare version only when
that version's gate measured the very prompt it was sent with; any other is stored, and never used,
under a version with the prompt's hash appended.

The request is the one the gate measured and nothing else: the same prompt byte for byte (a prompt whose
sha256 differs from its gate entry is refused), the same structured answer, a listing that never carries
genres, temperature 0, and a reasoning effort every response must report as the gate's. An answer given
in another shape was still paid for, so it is stored, but under a version no policy trusts.

Runs are resumable: a song this version already answered, or has in a batch not yet collected, is
skipped unless --redo. Answers are matched to songs by id, and by position when the model miscopied an
id. The database is shared with the running backend and the listening pass, so reads use a read-only
connection, and writes a connection of their own with a 30 s lock timeout: answers wait in memory and
are written a hundred requests at a time in one short transaction, never while a request is out. A dry
run constructs no client and opens nothing for writing.

Live, eight requests at a time, or through the Batch API at half the price, as enrich_cards.py does;
submitting and collecting are separate commands.

Usage:
  uv run --directory backend python scripts/enrich_genres.py --dry-run
  uv run --directory backend python scripts/enrich_genres.py --ids ids.txt --limit 1000          # live
  uv run --directory backend python scripts/enrich_genres.py --limit 60000 --batch --dry-run     # batch file only, sent nowhere
  uv run --directory backend python scripts/enrich_genres.py --limit 60000 --batch
  uv run --directory backend python scripts/enrich_genres.py --collect
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path
from typing import Literal

import pandas as pd
import pyarrow.parquet as pq
from build_catalog import FAMILY_PATTERNS
from llm_answers import MatchCounts, Usage, cost, match_answers, read_batch_line
from openai import OpenAI
from pydantic import BaseModel, ValidationError
from sqlalchemy import create_engine, delete, insert
from sqlalchemy.orm import Session

from caracal import genre_policy
from caracal.catalog import gap_mask
from caracal.config import get_settings
from caracal.db import GenreLabel

ROOT = Path(__file__).resolve().parents[2]
PROMPTS = Path(__file__).parent / "prompts"

BATCH = 16  # songs per request, as the gate asked them
MAX_OUTPUT_TOKENS = 4000
MAX_REQUESTS = 50_000  # the provider's limit for one batch file
COMMIT_EVERY = 100  # requests per write: about 1,600 songs, written and committed in one short transaction
MAX_FAMILIES = 3  # structured output cannot cap a list, so the store step does, as the gate's scoring did
# an exhausted account or a revoked key answers instantly and forever; without this the run would
# burn through every remaining request printing the same error
GIVE_UP_AFTER = 20
SHAPE_MISMATCHES_TO_STOP = 3
# tokens per song, measured on the G1 check (gpt-5.4-mini, prompt v2); only the dry run's estimate uses them
MEASURED_IN, MEASURED_OUT = 63.7, 31.2

FAMILIES = list(FAMILY_PATTERNS)
Family = Literal[tuple(FAMILIES)]  # type: ignore[valid-type]


class Guess(BaseModel):
    id: str
    families: list[Family]  # type: ignore[valid-type]
    confidence: Literal["high", "medium", "low"]


class Guesses(BaseModel):
    songs: list[Guess]


# ----------------------------------------------------------------------------- what is asked


def prompt_text(version: int) -> str:
    """The system prompt of one prompt version, exactly as it is sent."""
    path = PROMPTS / f"genre-v{version}.txt"
    if not path.exists():
        raise FileNotFoundError(f"no genre prompt at {path}")
    return path.read_text(encoding="utf-8").rstrip("\n")


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def current_prompts() -> dict[int, str]:
    """The sha256 of every prompt file on disk, by prompt version."""
    out: dict[int, str] = {}
    for path in PROMPTS.glob("genre-v*.txt"):
        number = path.stem.removeprefix("genre-v")
        if number.isdigit():
            out[int(number)] = sha256_of(prompt_text(int(number)))
    return out


def gated_version(base: str, sha: str | None) -> str:
    """The version answers to the prompt with this sha256 go under: `base` only when the policy's gate for
    `base` measured that very prompt, and otherwise a version no policy lists ("gpt-5.4-mini/genre-v3+sha-da65ce60").

    Trust is looked up by version, and a gate vouches only for the prompt it measured. Answers sent before
    a version had a gate, or collected after its gate moved to another prompt, would otherwise be trusted
    the day a gate for that version names a prompt they were never asked with.
    """
    gate = genre_policy.LLM_GATES.get(base)
    if gate is not None and sha == gate.prompt_sha256:
        return base
    return f"{base}+sha-{(sha or 'unknown')[:8]}"


def check_gate(version: str, sha: str) -> bool:
    """Say what the policy makes of this version's answers. False only when its gate measured another prompt."""
    gate = genre_policy.LLM_GATES.get(version)
    if gate is None:
        print(f"the policy lists no gate for {version}: its answers go under {gated_version(version, sha)}, trusted by no policy")
        return True
    if gate.prompt_sha256 != sha:
        print(f"the prompt for {version} is not the one its gate measured")
        print(f"  gate:   {gate.prompt_sha256}\n  prompt: {sha}")
        return False
    print(f"prompt sha256 {sha} matches the gate for {version}")
    return True


def listing_for(rows: pd.DataFrame) -> str:
    """The songs as the gate listed them: id, name, artist, and the year when it is known. Never genres."""
    return "\n".join(
        f"id={r.id} | {r.name} — {r.primary_artist}" + (f" ({int(r.year)})" if r.year > 0 else "") for r in rows.itertuples()
    )


def text_format() -> dict:
    """The structured-output block for one Guesses answer, built by the SDK's own converter."""
    from openai.lib._parsing._responses import type_to_text_format_param

    return dict(type_to_text_format_param(Guesses))


def request_line(custom_id: str, model: str, system: str, rows: pd.DataFrame) -> dict:
    """One line of a batch file: the same request the live path sends, of the same endpoint."""
    return {
        "custom_id": custom_id,
        "method": "POST",
        "url": "/v1/responses",
        "body": {
            "model": model,
            "input": [{"role": "system", "content": system}, {"role": "user", "content": listing_for(rows)}],
            "text": {"format": text_format()},
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "store": False,
            "temperature": 0,
        },
    }


def version_for(base: str, effort: str | None, temperature: float | None) -> str:
    """The version an answer is stored under: `base`, as gated_version gave it, when the response ran the
    way the gate measured, and a version no policy lists when it did not ("gpt-5.4-mini/genre-v2+shape-low-t1").

    The gate's result holds for the request it measured. The reasoning effort is the provider's default
    rather than something the request sets, so a changed default would otherwise buy answers the gate
    never saw under a version it vouches for.
    """
    gate = genre_policy.LLM_GATES.get(base.split("+", 1)[0])
    expected = (gate.reasoning_effort, gate.temperature) if gate is not None else ("none", 0.0)
    if effort == expected[0] and temperature is not None and float(temperature) == expected[1]:
        return base
    shown = "unknown" if temperature is None else f"{float(temperature):g}"
    return f"{base}+shape-{effort or 'unknown'}-t{shown}"


def ask(client: OpenAI, model: str, system: str, rows: pd.DataFrame) -> tuple[list[Guess], Usage, str | None, float | None]:
    """One live request: the answers, the tokens, and the reasoning effort and temperature it reports."""
    resp = client.responses.parse(
        model=model,
        input=[{"role": "system", "content": system}, {"role": "user", "content": listing_for(rows)}],
        text_format=Guesses,
        max_output_tokens=MAX_OUTPUT_TOKENS,
        store=False,
        temperature=0,
    )
    parsed = resp.output_parsed
    temperature = getattr(resp, "temperature", None)
    effort = getattr(getattr(resp, "reasoning", None), "effort", None)
    return (parsed.songs if parsed else []), Usage.read(resp.usage), effort, None if temperature is None else float(temperature)


# ----------------------------------------------------------------------------- which songs


def read_only(db: Path, sql: str, params: tuple = ()) -> list[tuple]:
    """The rows of one query on a read-only connection; a missing database or table reads as nothing."""
    if not db.exists():
        return []
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []


def store_labels(db: Path) -> pd.Series:
    """The store's genre label for each track that has one, indexed by track id."""
    rows = read_only(db, "SELECT track_id, genre FROM track_facts WHERE source = 'itunes' AND genre <> ''")
    return pd.Series(dict(rows), dtype=object)


def answered(db: Path, version: str) -> set[str]:
    """The songs this version has already answered, an answer with nothing usable included."""
    sql = "SELECT DISTINCT track_id FROM genre_labels WHERE source = 'llm' AND version = ?"
    return {tid for (tid,) in read_only(db, sql, (version,))}


def read_catalog(data: Path) -> pd.DataFrame:
    parquet = data / "catalog.parquet"
    names = set(pq.read_schema(parquet).names)
    columns = ["id", "name", "primary_artist", "year", "genres", "popularity"]
    return pd.read_parquet(parquet, columns=columns + [c for c in ("pop_known", "has_features") if c in names])


def gap_ids(df: pd.DataFrame, store_label: pd.Series, min_popularity: int) -> list[str]:
    """The gap (caracal.catalog.gap_mask), most popular first. `store_label` is indexed by track id."""
    mask = gap_mask(df, df["id"].map(store_label), min_popularity)
    return list(df.loc[mask].sort_values(["popularity", "id"], ascending=[False, True])["id"])


def ids_from_file(path: Path, known: set[str]) -> tuple[list[str], int, int]:
    """Track ids from a file, one per line with `#` starting a comment, in file order and each once;
    with how many lines repeated an id and how many ids the catalog does not have."""
    listed = [line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines()]
    listed = [tid for tid in listed if tid]
    ordered = list(dict.fromkeys(listed))
    kept = [tid for tid in ordered if tid in known]
    return kept, len(listed) - len(ordered), len(ordered) - len(kept)


def select(
    df: pd.DataFrame,
    db: Path,
    version: str,
    *,
    ids_path: Path | None = None,
    min_popularity: int = 40,
    redo: bool = False,
    waiting: set[str] | None = None,
) -> tuple[list[str], Counter]:
    """The songs this run would ask about, in order and before --limit, with what was left out and why.

    `waiting` holds the songs already sent in a batch that has not been collected (in_pending_batches).
    """
    notes: Counter = Counter()
    if ids_path is not None:
        ids, notes["repeated in the file"], notes["not in the catalog"] = ids_from_file(ids_path, set(df["id"]))
    else:
        ids = gap_ids(df, store_labels(db), min_popularity)
    if not redo:
        done = answered(db, version)
        todo = [tid for tid in ids if tid not in done]
        notes["already answered"] = len(ids) - len(todo)
        ids = [tid for tid in todo if tid not in (waiting or set())]
        notes["in a batch not yet collected"] = len(todo) - len(ids)
    return ids, notes


# ----------------------------------------------------------------------------- writing


def open_writer(db: Path) -> Session:
    """A session of this script's own on `db`, for the two paths that write: the live run and --collect.

    Not caracal.db.get_engine(): that would create and migrate every table of the app, and fall back to
    the configured database when a path was meant. The 30 s timeout waits out the backend's and the
    listening pass's commits instead of failing on the first one.
    """
    engine = create_engine(f"sqlite:///{db}", connect_args={"timeout": 30})
    GenreLabel.__table__.create(engine, checkfirst=True)
    return Session(engine)


def write_chunk(session: Session, groups: dict[str, list[tuple[str, Guess]]]) -> Counter:
    """Store a chunk of answers, grouped by the version each goes under, and commit them together.

    The answers were gathered in memory first, so the write lock the backend and the listening pass also
    need is held only for these statements, never while this script waits on the provider.
    """
    tally: Counter = Counter()
    for version, pairs in groups.items():
        tally += store(session, version, pairs)
    session.commit()
    return tally


def store(session: Session, version: str, pairs: list[tuple[str, Guess]]) -> Counter:
    """Write one version's answers, replacing whatever that version said about the same songs before.

    One row per family, at most three, in the model's order; one row with no family when nothing from the
    allowed list is left, so a resumed run does not pay for the same silence twice. A confidence outside
    the three becomes "low". Returns the confidences and the families that were not on the list.
    """
    tally: Counter = Counter()
    latest = dict(pairs)
    if not latest:
        return tally
    ids = list(latest)
    for start in range(0, len(ids), 500):  # SQLite caps the parameters of one statement
        session.execute(
            delete(GenreLabel).where(
                GenreLabel.source == "llm", GenreLabel.version == version, GenreLabel.track_id.in_(ids[start : start + 500])
            )
        )
    rows: list[dict] = []
    for tid, guess in latest.items():
        named = list(dict.fromkeys(guess.families))
        tally["families outside the list"] += sum(f not in FAMILIES for f in named)
        families = [f for f in named if f in FAMILIES][:MAX_FAMILIES]
        confidence = guess.confidence if guess.confidence in ("high", "medium", "low") else "low"
        tally[confidence] += 1
        for family in families or [""]:
            rows.append({"track_id": tid, "family": family, "source": "llm", "version": version, "confidence": confidence})
    session.execute(insert(GenreLabel), rows)
    return tally


# ----------------------------------------------------------------------------- the batch path


def batches_on_file(state: Path) -> list[dict]:
    return json.loads(state.read_text()) if state.exists() else []


def remember_batch(state: Path, entry: dict) -> None:
    state.write_text(json.dumps(batches_on_file(state) + [entry], indent=1))


def in_pending_batches(state: Path, version: str, sha: str) -> set[str]:
    """The songs sent with this version and prompt in a batch not yet collected: asking about them again
    before it comes back would pay for the same answers twice."""
    return {
        tid
        for entry in batches_on_file(state)
        if entry.get("version") == version and entry.get("prompt_sha256") == sha
        for ids in entry["requests"].values()
        for tid in ids
    }


def submit(
    client: OpenAI | None,
    model: str,
    prompt_version: int,
    system: str,
    by_id: pd.DataFrame,
    todo: list[str],
    out_dir: Path,
    state: Path,
) -> int:
    """Send the work as batch jobs, or with no client only write the files.

    Which songs went into which request is written down with the batch, so a collect run later needs
    nothing but the state file, and matches answers to the songs actually asked.
    """
    version = f"{model}/genre-v{prompt_version}"
    groups = [todo[i : i + BATCH] for i in range(0, len(todo), BATCH)]
    out_dir.mkdir(parents=True, exist_ok=True)
    for part, start in enumerate(range(0, len(groups), MAX_REQUESTS)):
        chunk = groups[start : start + MAX_REQUESTS]
        path = out_dir / f"genres_{model}_v{prompt_version}_{part}.jsonl"
        requests: dict[str, list[str]] = {}
        with path.open("w", encoding="utf-8") as fh:
            for k, ids in enumerate(chunk):
                fh.write(
                    json.dumps(request_line(f"r{k}", model, system, by_id.loc[ids].reset_index()), ensure_ascii=False) + "\n"
                )
                requests[f"r{k}"] = ids
        songs = sum(len(ids) for ids in requests.values())
        if client is None:  # --dry-run: the file is the thing worth reading before spending anything
            print(f"  {path.name}: {len(chunk):,} requests, {songs:,} songs, {path.stat().st_size / 1e6:.1f} MB")
            continue
        with path.open("rb") as fh:
            uploaded = client.files.create(file=fh, purpose="batch")
        batch = client.batches.create(input_file_id=uploaded.id, endpoint="/v1/responses", completion_window="24h")
        remember_batch(
            state,
            {
                "id": batch.id,
                "model": model,
                "prompt_version": prompt_version,
                "version": version,
                "prompt_sha256": sha256_of(system),
                "file": str(path),
                "requests": requests,
            },
        )
        print(f"  batch {batch.id}: {len(chunk):,} requests, {songs:,} songs, status {batch.status}")
    if client is not None:
        print("\nSent. Collect them with:  uv run --directory backend python scripts/enrich_genres.py --collect")
    return 0


def _shape_line(mismatches: int) -> str:
    line = f"  {mismatches} request{'' if mismatches == 1 else 's'} answered in another shape"
    return line + (": stored under a version no policy trusts" if mismatches else "")


def collect(client: OpenAI, session: Session, state: Path, prompt_sha256: dict[int, str]) -> int:
    """Write the answers of every batch that has finished, and say where the others stand.

    Output lines are written and committed a hundred requests at a time, so the write lock is never held
    for long and a crash between chunks leaves whole chunks behind; collecting again replaces them.
    `prompt_sha256` holds the prompt files on disk by version, to warn when one changed after sending.
    Answers go under the entry's version only while its gate measured the prompt the batch was sent with.
    A completed batch in which every request failed has no output file, and its songs are left for a later run.
    """
    pending: list[dict] = []
    usage, counts, tally = Usage(), MatchCounts(), Counter()
    models: set[str] = set()
    songs, mismatches = 0, 0
    for entry in batches_on_file(state):
        batch = client.batches.retrieve(entry["id"])
        if batch.status != "completed":
            pending.append(entry)
            progress = getattr(batch, "request_counts", None)
            done = f", {progress.completed:,}/{progress.total:,} done" if progress else ""
            print(f"  {entry['id']}: {batch.status}{done}")
            continue
        models.add(entry["model"])
        stored = gated_version(entry["version"], entry.get("prompt_sha256"))
        if stored != entry["version"]:
            print(f"  {entry['id']}: no gate for {entry['version']} measured the prompt this batch was sent with")
        on_disk = prompt_sha256.get(int(entry.get("prompt_version", 0)))
        if on_disk and on_disk != entry.get("prompt_sha256"):
            print(f"  {entry['id']}: the prompt file changed after this batch was sent; its answers go under {stored}")
        output = client.files.content(batch.output_file_id).text if batch.output_file_id else ""
        lines = [json.loads(raw) for raw in output.splitlines() if raw.strip()]
        if not batch.output_file_id:
            counts += MatchCounts(unanswered=sum(len(ids) for ids in entry["requests"].values()))
        written = 0
        for start in range(0, len(lines), COMMIT_EVERY):
            groups: dict[str, list[tuple[str, Guess]]] = {}
            for line in lines[start : start + COMMIT_EVERY]:
                asked = entry["requests"].get(str(line.get("custom_id")))
                if asked is None:
                    continue
                out = read_batch_line(line)
                usage += out.usage
                if not out.text:  # a failed request: nothing half-written, the songs are asked again later
                    counts += MatchCounts(unanswered=len(asked))
                    continue
                try:
                    guesses = Guesses.model_validate_json(out.text).songs
                except ValidationError:
                    guesses = []
                version = version_for(stored, out.effort, out.temperature)
                mismatches += version != stored
                pairs, matched = match_answers(asked, guesses, lambda g: g.id)
                counts += matched
                groups.setdefault(version, []).extend(pairs)
            written += sum(len(pairs) for pairs in groups.values())
            tally += write_chunk(session, groups)
        songs += written
        failed = ""
        if batch.error_file_id:
            n = len(client.files.content(batch.error_file_id).text.strip().splitlines())
            failed = f", {n} requests failed and are left for a later run"
        print(f"  {entry['id']}: completed, {written:,} songs answered{failed}")
    # written before the cost is worked out, so a crash below cannot make a finished batch look pending
    state.write_text(json.dumps(pending, indent=1))
    print(f"\n{songs:,} songs answered, {len(pending)} batch(es) still running")
    print(f"  recovered by position: {counts.by_position}")
    print(f"  unanswered, left for a later run: {counts.unanswered}; answers dropped: {counts.dropped}")
    print(_shape_line(mismatches))
    if usage.input or usage.output:
        model = next(iter(models))
        print(
            f"  tokens: {usage.input:,} in ({usage.cached:,} cached) + {usage.output:,} out ({usage.reasoning:,} reasoning); "
            f"about ${cost(model, usage, batch=True):.2f} at the batch rate"
        )
        print(f"  confidence: {json.dumps({k: tally[k] for k in ('high', 'medium', 'low')})}")
    return 0


# ----------------------------------------------------------------------------- the live path


def run_live(
    client: OpenAI,
    session: Session,
    model: str,
    prompt_version: int,
    system: str,
    by_id: pd.DataFrame,
    todo: list[str],
    workers: int,
    remaining: int,
) -> int:
    version = gated_version(f"{model}/genre-v{prompt_version}", sha256_of(system))
    t0 = time.time()
    requests = [by_id.loc[todo[i : i + BATCH]].reset_index() for i in range(0, len(todo), BATCH)]
    usage, counts, tally = Usage(), MatchCounts(), Counter()
    failures = mismatches = done = 0
    held: dict[str, list[tuple[str, Guess]]] = {}  # answers not yet written, by the version each goes under

    def work(rows: pd.DataFrame):
        return rows, ask(client, model, system, rows)

    # the requests are independent, so they go out together; only the writes are serialised, because
    # SQLite takes one writer, and they wait in memory for a whole chunk so no lock is held while one is out
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, rows) for rows in requests]
        for future in as_completed(futures):
            try:
                rows, (guesses, used, effort, temperature) = future.result()
            except Exception as exc:  # a request that fails is left for the next run, never half-written
                failures += 1
                print(f"  a request failed ({type(exc).__name__}: {str(exc)[:80]})", flush=True)
                if failures >= GIVE_UP_AFTER:
                    print(f"  {failures} requests in a row failed; stopping. Re-run to continue where this left off.")
                    break
                continue
            failures = 0
            usage += used
            answer_version = version_for(version, effort, temperature)
            mismatches += answer_version != version
            pairs, matched = match_answers(list(rows["id"]), guesses, lambda g: g.id)
            counts += matched
            held.setdefault(answer_version, []).extend(pairs)
            done += 1
            if done % COMMIT_EVERY == 0:
                tally += write_chunk(session, held)
                held = {}
                print(f"  {counts.by_id + counts.by_position:,}/{len(todo):,} songs answered", flush=True)
            if mismatches >= SHAPE_MISMATCHES_TO_STOP:
                print("  the provider no longer answers the way the gate measured; nothing more is sent")
                break
        for f in futures:
            f.cancel()
    tally += write_chunk(session, held)

    songs = counts.by_id + counts.by_position
    run_cost = cost(model, usage, batch=False)
    print(f"\n{songs:,} songs answered in {time.time() - t0:.0f}s, {counts.unanswered:,} left for a later run")
    print(f"  recovered by position: {counts.by_position}")
    print(_shape_line(mismatches))
    print(
        f"  tokens: {usage.input:,} in ({usage.cached:,} cached) + {usage.output:,} out ({usage.reasoning:,} reasoning); "
        f"{usage.input / max(songs, 1):.1f} + {usage.output / max(songs, 1):.1f} per song"
    )
    projected = run_cost / max(songs, 1) * remaining
    print(f"  cost: ${run_cost:.3f} for this run; about ${projected:.2f} for the {remaining:,} songs left")
    print(f"  confidence: {json.dumps({k: tally[k] for k in ('high', 'medium', 'low')})}")
    return 0


# ----------------------------------------------------------------------------- main


def database_path() -> Path | None:
    url = get_settings().database_url
    return Path(url.removeprefix("sqlite:///")) if url.startswith("sqlite:///") else None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ask a model for the genre families of the songs the datasets left without one.")
    ap.add_argument("--model", default="gpt-5.4-mini", help="the gate was measured on gpt-5.4-mini")
    ap.add_argument("--prompt-version", type=int, default=2, help="reads scripts/prompts/genre-v<N>.txt")
    ap.add_argument("--limit", type=int, default=500, help="songs in this run")
    ap.add_argument("--min-popularity", type=int, default=40, help="the gap's popularity threshold")
    ap.add_argument("--ids", type=Path, default=None, help="one track id per line (# comments); replaces the gap")
    ap.add_argument("--redo", action="store_true", help="ask again about songs already answered or in a batch not yet collected")
    ap.add_argument("--workers", type=int, default=8, help="live requests in flight at once")
    ap.add_argument("--batch", action="store_true", help="send the work to the Batch API: half price, within a day")
    ap.add_argument("--collect", action="store_true", help="write the answers of batches that have finished")
    ap.add_argument("--dry-run", action="store_true", help="send nothing and write nothing but the batch files asked for")
    ap.add_argument("--data", type=Path, default=ROOT / "data", help="the catalog, genre_batches.json and the default out dir")
    ap.add_argument("--db", type=Path, default=None, help="defaults to the sqlite database in DATABASE_URL")
    ap.add_argument("--out-dir", type=Path, default=None, help="batch files; defaults to <data>/raw")
    args = ap.parse_args(argv)

    db = args.db if args.db is not None else database_path()
    if db is None:
        print("DATABASE_URL is not a sqlite:/// URL; pass --db")
        return 1
    state = args.data / "genre_batches.json"
    if args.collect:
        settings = get_settings()
        return collect(OpenAI(api_key=settings.openai_api_key, timeout=180), open_writer(db), state, current_prompts())

    system = prompt_text(args.prompt_version)
    sha = sha256_of(system)
    version = f"{args.model}/genre-v{args.prompt_version}"
    if not check_gate(version, sha) and not args.dry_run:
        return 1
    df = read_catalog(args.data)
    waiting = in_pending_batches(state, version, sha)
    stored = gated_version(version, sha)
    selection, notes = select(
        df, db, stored, ids_path=args.ids, min_popularity=args.min_popularity, redo=args.redo, waiting=waiting
    )
    todo = selection[: args.limit]
    left_out = ", ".join(f"{k} {v:,}" for k, v in notes.items() if v)
    left_out = f" ({left_out} left out)" if left_out else ""
    print(f"{stored}: {len(selection):,} songs to ask about{left_out}, {len(todo):,} in this run")
    by_id = df.set_index("id")

    if args.dry_run:
        for tid in todo[:5]:
            r = by_id.loc[tid]
            print(f"  {str(r['name'])[:34]:<34} {str(r['primary_artist'])[:18]:<18} {int(r['popularity'])}")
        if todo:
            print("\nthe first request's listing, as it would be sent:")
            print(listing_for(by_id.loc[todo[:BATCH]].reset_index()))
        estimate = Usage(int(len(todo) * MEASURED_IN), int(len(todo) * MEASURED_OUT))
        live, batch = cost(args.model, estimate, batch=False), cost(args.model, estimate, batch=True)
        print(
            f"\nestimate, measured on the G1 check: {MEASURED_IN} input and {MEASURED_OUT} output tokens per song: "
            f"${live:.2f} live, ${batch:.2f} at the batch rate"
        )
        if args.batch and todo:
            submit(None, args.model, args.prompt_version, system, by_id, todo, args.out_dir or args.data / "raw", state)
        return 0
    if not todo:
        return 0

    settings = get_settings()
    client = OpenAI(api_key=settings.openai_api_key, timeout=180, max_retries=3)
    if args.batch:
        return submit(client, args.model, args.prompt_version, system, by_id, todo, args.out_dir or args.data / "raw", state)
    remaining = len(selection) - len(todo)
    return run_live(client, open_writer(db), args.model, args.prompt_version, system, by_id, todo, args.workers, remaining)


if __name__ == "__main__":
    raise SystemExit(main())
