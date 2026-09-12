"""Genre tiers: what a guess may do (narrow a queue when strong, lean it at any tier) and what it may
never do (be shown, be named in a reason, or change anything when no tier file is loaded)."""

import csv
import json
import logging
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import NEXT, V2, add_labels, build_tiers
from eval_chat import check_queue

from caracal import catalog as catalog_mod
from caracal import db as db_mod
from caracal import genre_policy as gp
from caracal.catalog import Catalog, family_bits_of
from caracal.db import Profile
from caracal.genre_policy import PromptGate
from caracal.genre_tiers import save_tiers
from caracal.recommender import (
    W_FAM,
    TasteProfile,
    _discovery_pick,
    _own_reason,
    build_profile,
    build_queue,
    family_affinity,
    lean_on_seeds,
    score_all,
    soft_bonus,
)
from caracal.routers.command import follow_up_bonus

GOLDEN = Path(__file__).parent / "golden_no_tiers.json"
RADIOHEAD, TARKAN, DAFT_PUNK = {"t030", "t031", "t032"}, {"t130", "t131", "t132"}, {"t140", "t141", "t142"}


def _genre(value: str, **extra) -> dict:
    return {"feature": "genre", "op": "=", "value": value, **extra}


def _ids(cat: Catalog, mask: np.ndarray) -> set[str]:
    return {str(cat.ids[i]) for i in np.flatnonzero(mask)}


def _matching(cat: Catalog, *filters: dict) -> set[str]:
    return _ids(cat, cat.filter_mask(list(filters)))


def _review(d: Path) -> set[tuple[str, str]]:
    with (d / "genre_tiers_review.csv").open(encoding="utf-8") as fh:
        return {(row["track_id"], row["kind"]) for row in csv.DictReader(fh)}


@pytest.fixture()
def gap(gap_catalog_dir, gap_db, monkeypatch) -> Catalog:
    return build_tiers(gap_catalog_dir, gap_db, monkeypatch)


def test_a_weak_family_never_passes_a_genre_filter(gap):
    rock = _matching(gap, _genre("rock"))
    assert {"t000", "t010", "t020"} <= rock and not rock & RADIOHEAD
    for seed in range(4):
        q = build_queue(gap, TasteProfile(), [_genre("rock")], size=6, max_per_artist=3, seed=seed)
        assert q.items and all(r.track.primary_artist != "Radiohead" for r in q.items)
    assert not _ids(gap, gap.genre_mask("türkçe")) & TARKAN  # the alias reaches the same tiers


def test_a_strong_family_does(gap):
    assert DAFT_PUNK <= _matching(gap, _genre("electronic"))
    assert TARKAN <= _matching(gap, _genre("pop"))


def test_two_strong_guesses_that_disagree_both_drop_to_weak(gap_catalog_dir, gap_db, monkeypatch):
    cat = build_tiers(gap_catalog_dir, gap_db, monkeypatch, AUDIO_KNN_VERSIONS=frozenset({"knn-test"}))
    assert "t140" not in _matching(cat, _genre("electronic")) and "t140" not in _matching(cat, _genre("hip hop"))
    assert {"t141", "t142"} <= _matching(cat, _genre("electronic"))  # one source, nothing to disagree with
    assert cat.lean_families_at(cat.id_to_idx["t140"]) == {"hip hop": 0.4, "electronic": 0.4}
    assert ("t140", "strong-guesses-disagree") in _review(gap_catalog_dir)


def test_a_sourced_family_beats_every_guess(gap, gap_catalog_dir):
    assert "t000" not in _matching(gap, _genre("pop"))
    assert gap.lean_families_at(gap.id_to_idx["t000"]) == {"rock": 1.0}
    assert ("t000", "guess-disagrees-with-sourced") in _review(gap_catalog_dir)


def test_the_scene_gate_is_set_per_family(gap, gap_catalog_dir, gap_db, monkeypatch):
    assert not _matching(gap, _genre("turkish")) & TARKAN
    gate = replace(gp.LLM_GATES[V2], strong={"high": frozenset({"pop", "hip hop", "electronic", "turkish"})}, scene_check="test")
    cat = build_tiers(gap_catalog_dir, gap_db, monkeypatch, LLM_GATES={V2: gate})
    assert TARKAN <= _matching(cat, _genre("turkish"))


def test_store_labels_filter_but_are_not_shown_until_the_terms_are_checked(gap_client, gap_catalog_dir, monkeypatch):
    cat = catalog_mod.get_catalog()
    assert "t071" in _matching(cat, _genre("hip hop"))
    assert gap_client.get("/catalog/tracks/t071").json()["families"] == []
    assert cat.lean_families_at(cat.id_to_idx["t072"]) == {}  # "Christian" says nothing about the sound

    monkeypatch.setattr(gp, "STORE_DISPLAY", True)  # read at load; no tier rebuild
    shown = Catalog(gap_catalog_dir)
    assert shown.tiers is not None and shown.get("t071").families == ["hip hop"]


def test_songs_whose_genres_are_the_store_label_keep_every_family(gap, gap_catalog_dir):
    both = _matching(gap, _genre("pop")) & _matching(gap, _genre("turkish"))
    assert {"t160", "t122"} <= both
    assert gap.get("t122").families == ["pop"]  # shown: the datasets' mapping of it, nothing more
    assert "t001" in _matching(gap, _genre("rock")) and "t001" not in _matching(gap, _genre("hip hop"))
    assert ("t001", "store-disagrees-with-dataset") in _review(gap_catalog_dir)


def test_store_labels_that_map_to_nothing_are_reported(gap_catalog_dir, gap_db, monkeypatch, capsys):
    cat = build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    out = capsys.readouterr().out
    assert "mapping to no family: Comedy 1" in out
    assert "deliberately unmapped: Christian 1" in out
    assert cat.tiers["unmapped_store_labels"] == {"Comedy": 1}
    assert cat.tiers["deliberately_unmapped_store_labels"] == {"Christian": 1}


def test_an_exclusion_matches_the_filter_tiers_unless_the_policy_widens_it(gap, gap_catalog_dir, monkeypatch):
    kept = _matching(gap, _genre("rock", exclude=True))
    assert RADIOHEAD | {"t070"} <= kept and "t000" not in kept

    monkeypatch.setattr(gp, "EXCLUDE_TIERS", frozenset({gp.SOURCED, gp.STRONG, gp.WEAK}))
    wide = Catalog(gap_catalog_dir)
    assert wide.tiers is not None
    kept = _matching(wide, _genre("rock", exclude=True))
    assert not kept & RADIOHEAD and "t070" in kept
    assert RADIOHEAD.isdisjoint(_matching(wide, _genre("rock")))  # widening exclusions does not widen filters


def test_an_artist_s_families_are_inherited_only_where_nothing_else_is_known(gap_catalog_dir, gap_db, monkeypatch):
    add_labels(
        gap_db,
        [
            (t, fam, "artist", "own-v1", None, 3.0)
            for t, fam in (("t070", "pop"), ("t030", "jazz"), ("t141", "pop"), ("t000", "jazz"))
        ],
    )
    cat = build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    idx = cat.id_to_idx
    assert cat.lean_families_at(idx["t070"]) == {"pop": 0.4}  # nobody else said anything: inherited
    assert cat.lean_families_at(idx["t030"]) == {"rock": 0.4}  # its own weak guess
    assert cat.lean_families_at(idx["t141"]) == {"electronic": 0.8}  # its own strong guess
    assert cat.lean_families_at(idx["t000"]) == {"rock": 1.0}  # its own sourced family


def test_a_song_nobody_labelled_stays_unknown(gap):
    i = gap.id_to_idx["t070"]
    assert not any(gap.family_masks[f][i] for f in gap.families)
    assert gap.lean_known[i] == 0.0 and gap.lean_families_at(i) == {}


def test_a_lean_counts_each_song_by_its_tier(gap):
    idx = gap.id_to_idx
    leaning = score_all(gap, TasteProfile(family_weights={"rock": 1.0}), np.random.default_rng(0))
    plain = score_all(gap, TasteProfile(), np.random.default_rng(0))
    term = (leaning - plain) / W_FAM
    # Queen: sourced rock; Radiohead: weak rock; Adele t070: unknown, the neutral value; Madonna: sourced pop
    got = [term[idx[t]] for t in ("t000", "t030", "t070", "t040")]
    assert np.allclose(got, [1.0, 0.25 * 0.6 + 0.4, 0.25, 0.0], atol=1e-5)


def test_a_soft_genre_rule_leans_each_song_by_its_tier(gap):
    idx = gap.id_to_idx
    rock = soft_bonus(gap, [_genre("rock", soft=True)])
    assert [float(rock[idx[t]]) for t in ("t000", "t030", "t070")] == pytest.approx([1.0, 0.4, 0.0])
    assert float(soft_bonus(gap, [_genre("electronic", soft=True)])[idx["t141"]]) == pytest.approx(0.8)


def _same_queue(got, want: list[dict]) -> None:
    assert [(r.track.id, r.reason, r.explore) for r in got.items] == [(w["id"], w["reason"], w["explore"]) for w in want]
    assert np.allclose([r.score for r in got.items], [w["score"] for w in want], atol=1e-6)


def test_without_a_tier_file_everything_is_exactly_as_before(catalog, app_client):
    """Captured from the code before genre tiers existed. If this fails, the change is wrong.

    Recaptured once, on 2026-09-12, when the region penalty was removed from the scorer. The
    difference was read before it was blessed and it was the removal exactly: 9 of the 48 rows in
    score_all_b rose by 0.6000 and no other value moved, and of the five queues only "c" changed --
    t151 (region korean) stopped paying the penalty and took second place. a, b, d, e, the filter
    masks, the play and the family weights all came back byte for byte. Anything else moving is a
    bug, which is what this file is for.
    """
    golden = json.loads(GOLDEN.read_text())
    assert catalog.tiers is None
    rock_out = _genre("rock", exclude=True)
    listener = TasteProfile(family_weights={"pop": 1.0, "rock": 0.4})
    _same_queue(
        build_queue(catalog, TasteProfile(), [_genre("rock")], size=6, max_per_artist=1, seed=0), golden["build_queue"]["a"]
    )
    _same_queue(build_queue(catalog, listener, [rock_out], size=6, max_per_artist=1, seed=0), golden["build_queue"]["b"])
    soft = _genre("electronic", soft=True)
    _same_queue(build_queue(catalog, TasteProfile(), [soft], size=6, max_per_artist=1, seed=0), golden["build_queue"]["c"])
    seed_rows = catalog.indices_for(["t140", "t000"])
    leaned = lean_on_seeds(catalog, TasteProfile(family_weights={"pop": 1.0}), seed_rows)
    _same_queue(
        build_queue(catalog, leaned, [], size=6, max_per_artist=1, seed=0, seed_rows=seed_rows), golden["build_queue"]["d"]
    )
    warm = TasteProfile(
        positive=catalog.vector_from_tracks(catalog.indices_for(["t000", "t001", "t002"])),
        signal_count=6,
        family_weights={"rock": 1.0},
    )
    _same_queue(build_queue(catalog, warm, [], size=6, max_per_artist=1, seed=0), golden["build_queue"]["e"])

    assert np.allclose(score_all(catalog, listener, np.random.default_rng(0)), golden["score_all_b"], atol=1e-6)
    for key, rule in (("turkce", _genre("türkçe")), ("rock_exclude", rock_out), ("jazz", _genre("jazz"))):
        assert sorted(_matching(catalog, rule)) == golden["filter_mask"][key], key

    pid = app_client.post("/profiles", json={"name": "Golden"}).json()["id"]
    played = app_client.post(f"/profiles/{pid}/command", json={"message": "play queen anthem"}).json()
    assert played["intent"]["kind"] == "play"
    assert [{"id": it["track"]["id"], "reason": it["reason"]} for it in played["queue"]["items"]] == golden["play"]
    assert app_client.get("/catalog/families").json() == golden["families"]

    pid = app_client.post("/profiles", json={"name": "Golden profile"}).json()["id"]
    body = {"families": ["pop", "jazz"], "decades": [], "moods": [], "seed_track_ids": []}
    assert app_client.put(f"/profiles/{pid}/onboarding", json=body).status_code == 200
    for tid, kind in (("t000", "like"), ("t001", "like"), ("t140", "like"), ("t100", "dislike"), ("t040", "dislike")):
        assert app_client.post(f"/profiles/{pid}/feedback", json={"track_id": tid, "kind": kind}).status_code == 201
    session = next(db_mod.get_session())
    tp = build_profile(catalog, session, session.get(Profile, pid))
    want = golden["build_profile_family_weights"]
    assert list(tp.family_weights) == list(want) and np.allclose(list(tp.family_weights.values()), list(want.values()))
    assert tp.shown_family_weights is None


def test_weights_tuned_at_runtime_never_change_a_catalog_without_tiers(catalog, gap_catalog_dir, gap_db, monkeypatch, caplog):
    seeds = catalog.indices_for(["t140", "t000"])
    listener = TasteProfile(family_weights={"pop": 1.0})
    shipped = lean_on_seeds(catalog, listener, seeds).family_weights
    build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    monkeypatch.setattr(gp, "TIER_WEIGHTS", {gp.SOURCED: 1.5, gp.STRONG: 1.2, gp.WEAK: 0.6})
    assert lean_on_seeds(catalog, listener, seeds).family_weights == shipped
    # with tiers loaded, a sourced weight above 1 would turn the neutral lean into a penalty
    with caplog.at_level(logging.WARNING, logger="caracal.genre_tiers"):
        _refused(Catalog(gap_catalog_dir), caplog, "runtime settings are out of range")


def _refused(cat: Catalog, caplog, reason: str) -> None:
    assert cat.tiers is None
    bits = family_bits_of(cat.df, cat.families)
    for k, fam in enumerate(cat.families):
        assert (cat.family_masks[fam] == (((bits >> k) & 1) != 0)).all(), fam
    assert reason in caplog.text


def test_a_tier_file_built_for_another_catalog_is_ignored(gap_catalog_dir, gap_db, monkeypatch, caplog):
    build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    parquet = gap_catalog_dir / "catalog.parquet"
    original = pd.read_parquet(parquet)
    swapped = original.iloc[[1, 0, *range(2, len(original))]].reset_index(drop=True)
    renamed = original.copy()
    renamed.loc[5, "id"] = "t999"
    for frame in (swapped, renamed):
        frame.to_parquet(parquet, index=False)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="caracal.genre_tiers"):
            cat = Catalog(gap_catalog_dir)
        _refused(cat, caplog, "another catalog")


def test_a_tier_file_that_does_not_fit_is_ignored_without_an_error(gap_catalog_dir, gap_db, monkeypatch, caplog):
    build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    path = gap_catalog_dir / "genre_tiers.npz"
    with np.load(path) as npz:
        arrays = [npz[name] for name in ("sourced", "strong", "weak")]
        meta = json.loads(str(npz["meta"][()]))
    save_tiers(path, *arrays, {**meta, "families": meta["families"][::-1]})
    with caplog.at_level(logging.WARNING, logger="caracal.genre_tiers"):
        _refused(Catalog(gap_catalog_dir), caplog, "another family list")
        blob = path.read_bytes()
        path.write_bytes(blob[: len(blob) // 2])
        _refused(Catalog(gap_catalog_dir), caplog, "could not be read")


def test_a_tier_file_built_under_another_policy_is_refused(gap_catalog_dir, gap_db, monkeypatch, caplog):
    build_tiers(gap_catalog_dir, gap_db, monkeypatch)
    shipped = gp.LLM_GATES[V2]
    monkeypatch.setitem(gp.LLM_GATES, V2, replace(shipped, strong={"high": frozenset({"hip hop", "electronic"})}))
    with caplog.at_level(logging.WARNING, logger="caracal.genre_tiers"):
        _refused(Catalog(gap_catalog_dir), caplog, "another genre policy")

    monkeypatch.setitem(gp.LLM_GATES, V2, shipped)
    monkeypatch.setattr(gp, "TIER_WEIGHTS", {gp.SOURCED: 1.0, gp.STRONG: 0.6, gp.WEAK: 0.2})  # runtime: no rebuild
    cat = Catalog(gap_catalog_dir)
    assert cat.tiers is not None and cat.lean_families_at(cat.id_to_idx["t030"]) == {"rock": 0.2}


def test_a_newer_prompt_replaces_the_older_one_on_every_song_it_answered(gap_catalog_dir, gap_db, monkeypatch):
    gates = {**gp.LLM_GATES, NEXT: PromptGate(prompt_sha256="3" * 64, strong={"high": frozenset({"pop"})}, replaces=(V2,))}
    cat = build_tiers(gap_catalog_dir, gap_db, monkeypatch, LLM_GATES=gates)
    idx = cat.id_to_idx
    assert cat.lean_families_at(idx["t030"]) == {}  # v3 had nothing to say, and that removed v2's rock
    assert cat.lean_families_at(idx["t031"]) == {"pop": 0.8}
    assert cat.lean_families_at(idx["t032"]) == {"rock": 0.4}  # v3 never answered it
    assert cat.tiers["replaced"] == {f"{V2} -> {NEXT}": 2}


def test_a_reason_names_only_a_family_the_listener_is_shown(gap):
    q = build_queue(gap, TasteProfile(), [_genre("electronic")], size=4, max_per_artist=2, seed=0)
    daft = [r for r in q.items if r.track.primary_artist == "Daft Punk"]
    aphex = [r for r in q.items if r.track.primary_artist == "Aphex Twin"]
    assert daft and aphex
    assert all("electronic" not in r.reason for r in daft)
    assert all(r.reason == "matches electronic" for r in aphex)

    phrase = build_queue(gap, TasteProfile(), [_genre("hip hop sub", soft=True)], size=8, max_per_artist=2, seed=0)
    hits = [r for r in phrase.items if "hip hop sub" in r.track.genres]
    others = [r for r in phrase.items if "hip hop sub" not in r.track.genres]
    assert hits and others
    assert all(r.reason == "matches hip hop sub" for r in hits) and all("hip hop sub" not in r.reason for r in others)

    aphex_row = gap.id_to_idx[aphex[0].track.id]
    listener = TasteProfile(family_weights={"electronic": 1.0}, shown_family_weights={})
    assert _own_reason(gap, listener, aphex_row, np.asarray([], dtype="int64")) is None
    lean, shown = family_affinity(gap, [], ["t141", "t142"], [])
    assert "electronic" in lean and "electronic" not in shown


def test_a_guess_never_counts_for_more_than_its_tier(gap):
    assert family_affinity(gap, [], ["t141"], [])[0] == {"electronic": 0.8}
    weak = family_affinity(gap, [], ["t030"], [])[0]
    assert weak == {"rock": 0.4}
    everything = np.ones(gap.size, dtype=bool)
    no_core = TasteProfile(family_weights=weak, signal_count=6)
    assert _discovery_pick(gap, no_core, np.zeros(gap.size, dtype="float32"), everything, [], {}) is None

    idx = gap.id_to_idx
    assert np.allclose(follow_up_bonus(gap, idx["t030"]), 0.4 * follow_up_bonus(gap, idx["t000"]))
    assert follow_up_bonus(gap, idx["t070"]) is None


def test_counts_and_a_follow_up_s_rarity_see_only_sourced_families(gap):
    counts = gap.family_counts
    # Aphex Twin's electronic, not Daft Punk's strong guesses; Queen's and Nirvana's rock, not Radiohead's weak one;
    # Nas's and Kendrick's hip hop and the store's t071; t122 and t160's store turkish, not Tarkan's weak guesses
    assert (counts["electronic"], counts["rock"], counts["hip hop"], counts["pop"], counts["turkish"]) == (3, 9, 7, 11, 4)
    idx = gap.id_to_idx
    bonus = follow_up_bonus(gap, idx["t122"])  # sourced pop and turkish
    rarity = (bonus[idx["t120"]] - 0.4) / (bonus[idx["t040"]] - 0.4)  # a turkish song against a pop song
    assert rarity == pytest.approx(np.sqrt((11 + 1) / (4 + 1)), rel=1e-5)


def test_the_songs_a_request_names_lean_by_their_tier(gap):
    idx = gap.id_to_idx
    strong = lean_on_seeds(gap, TasteProfile(family_weights={"pop": 1.0, "rock": 0.5}), np.asarray([idx["t141"]]))
    assert strong.family_weights == pytest.approx({"electronic": 0.8, "pop": 0.3, "rock": 0.15})
    weak = lean_on_seeds(gap, TasteProfile(family_weights={"pop": 1.0}), np.asarray([idx["t030"]]))
    assert weak.family_weights == {"pop": 1.0, "rock": 0.4}


def test_the_discovery_slot_draws_only_from_songs_with_a_sourced_family(gap):
    listener = TasteProfile(family_weights={"pop": 1.0}, signal_count=6)
    score = np.zeros(gap.size, dtype="float32")
    score[gap.id_to_idx["t141"]] = 10.0  # the best-scored song is known only by a strong guess
    i = _discovery_pick(gap, listener, score, np.ones(gap.size, dtype=bool), [], {})
    assert i is not None and gap.has_sourced_family[i] and gap.ids[i] != "t141"


def test_the_api_shows_only_shown_genres(gap_client):
    track = gap_client.get("/catalog/tracks/t141").json()
    assert track["families"] == [] and track["genres"] == []

    pid = gap_client.post("/profiles", json={"name": "Tiers"}).json()["id"]
    body = gap_client.post(f"/profiles/{pid}/command", json={"message": "electronic"}).json()
    assert body["intent"]["kind"] == "recommend"
    daft = [it for it in body["queue"]["items"] if it["track"]["id"] in DAFT_PUNK]
    assert {it["track"]["id"] for it in daft} & {"t141", "t142"}
    assert all(it["track"]["families"] == [] and "electronic" not in it["reason"] for it in daft)

    assert gap_client.get("/health").json()["genre_tiers"] is True
    cat = catalog_mod.get_catalog()
    assert {f["name"]: f["count"] for f in gap_client.get("/catalog/families").json()} == cat.family_counts


def test_the_ask_suite_counts_the_songs_a_hidden_family_let_in(gap):
    def queue(*ids: str) -> dict:
        return {"items": [{"track": gap.get(t).to_dict()} for t in ids]}

    # t141 is in by a strong guess and shows no family; t122 and t160 are in by their store label's turkish and show pop
    assert "t141" in _matching(gap, _genre("electronic")) and {"t122", "t160"} <= _matching(gap, _genre("turkish"))
    assert check_queue(queue("t150", "t141"), {"all_family": "electronic"})
    admitted: list[str] = []
    assert check_queue(queue("t150", "t141"), {"all_family": "electronic"}, admitted) == [] and admitted == ["Daft Punk song 1"]
    admitted = []
    assert check_queue(queue("t120", "t122", "t160"), {"all_family": "turkish"}, admitted) == []
    assert admitted == ["Sezen Aksu song 2", "Chart song"]
    admitted = []  # a song no hidden family could have let in still fails
    assert check_queue(queue("t150", "t040"), {"all_family": "electronic"}, admitted) and admitted == []
    assert check_queue(queue("t150", "t141"), {"all_family_any": ["electronic"]}, [])


def test_prompt_v3_s_turkish_counts_only_where_the_song_is_tagged_turkish(gap_catalog_dir, tmp_path, monkeypatch):
    """The shipped v3 gate: its turkish narrows a queue for a song tagged turkish and only leans one that is not."""
    db = tmp_path / "v3.sqlite3"
    v3 = "gpt-5.4-mini/genre-v3"
    add_labels(db, [("t130", "turkish", "llm", v3, "high", None), ("t140", "turkish", "llm", v3, "high", None)])
    cat = build_tiers(gap_catalog_dir, db, monkeypatch)
    turkish = _matching(cat, _genre("turkish"))
    assert "t130" in turkish and "t140" not in turkish  # Tarkan is tagged turkish; Daft Punk is not
    assert cat.lean_families_at(cat.id_to_idx["t140"]) == {"turkish": 0.4}
