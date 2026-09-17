import numpy as np
import pytest

from caracal.audio import DIM, SPREAD, AudioSpace, set_audio_space
from caracal.recommender import TasteProfile, build_queue


def unit(values: list[float]) -> np.ndarray:
    v = np.zeros(DIM, dtype="float32")
    v[: len(values)] = values
    return (v / np.linalg.norm(v)).astype("float16")


@pytest.fixture
def space(catalog):
    """Four songs listened to: two that sound alike, one that does not, one in between."""
    rows = catalog.indices_for(["t100", "t110", "t000", "t090"])
    vectors = np.stack([unit([1, 0]), unit([0.96, 0.28]), unit([0, 1]), unit([0.28, 0.96])])
    s = AudioSpace(np.asarray(rows, dtype="int64"), vectors, catalog.size)
    set_audio_space(s)
    yield s
    set_audio_space(None)


def test_a_song_nobody_listened_to_scores_exactly_average(space, catalog):
    scores = space.scores(np.asarray(unit([1, 0]), dtype="float32"))
    unheard = np.ones(catalog.size, dtype=bool)
    unheard[space.rows] = False
    assert scores[unheard].max() == 0.0 and scores[unheard].min() == 0.0
    # and the songs that were listened to sit either side of it
    assert scores[space.rows].max() > 0 > scores[space.rows].min()


def test_the_spread_is_the_one_the_weight_was_set_against(space):
    scores = space.scores(np.asarray(unit([1, 0]), dtype="float32"))
    assert scores[space.rows].std() == pytest.approx(SPREAD, rel=0.01)


def test_a_taste_vector_uses_only_the_songs_that_were_listened_to(space, catalog):
    rows = catalog.indices_for(["t100", "t001", "t002"])  # one heard, two not
    taste = space.vector_from(np.asarray(rows), np.ones(3, dtype="float32"))
    assert taste is not None
    assert float(taste @ np.asarray(unit([1, 0]), dtype="float32")) == pytest.approx(1.0, abs=1e-3)


def test_no_taste_vector_when_none_of_the_songs_were_listened_to(space, catalog):
    assert space.vector_from(np.asarray(catalog.indices_for(["t001", "t002"]))) is None


def test_songs_that_sound_like_the_liked_ones_reach_the_queue(space, catalog):
    """t110 is the near neighbour of t100 in this space; t000 is the far one."""
    tp = TasteProfile(heard_positive=space.vector_from(np.asarray(catalog.indices_for(["t100"]))))
    q = build_queue(catalog, tp, size=40, seed=0)
    ranks = {r.track.id: i for i, r in enumerate(q.items)}
    assert "t110" in ranks
    assert ranks["t110"] < ranks.get("t000", len(q.items))


def test_the_space_is_rebuilt_only_when_the_pass_has_added_enough(space, catalog, monkeypatch):
    """A refresh that finds nothing new keeps the space it already has, object and all."""
    import caracal.audio as audio

    calls: list[int] = []

    def counted(cls, session, cat):
        calls.append(1)
        return AudioSpace(space.rows, space.vectors, cat.size)

    monkeypatch.setattr(AudioSpace, "load", classmethod(counted))

    class FakeSession:
        def __init__(self, usable: int) -> None:
            self.usable = usable

        def scalar(self, _stmt) -> int:
            return self.usable

    assert audio.refresh_audio_space(FakeSession(4), catalog) is space
    assert not calls
    assert audio.refresh_audio_space(FakeSession(40), catalog) is not space
    assert len(calls) == 1


# ----------------------------------------------------------------------------- nothing unlicensed is heard


def test_vectors_measured_from_store_previews_are_never_loaded(catalog, tmp_path, monkeypatch):
    """Every vector in the real table came from a Deezer or iTunes preview, which neither store lets
    anyone download or analyse. They wait for the purge; until then they must not reach the scorer."""
    import caracal.audio as audio
    from caracal import db as db_mod
    from caracal.db import TrackAudio

    db_mod.reset_engine_for_tests(f"sqlite:///{tmp_path / 'audio.sqlite3'}")
    blob = unit([1, 0]).tobytes()
    with db_mod._SessionLocal() as session:
        for tid, provider in (("t000", "deezer"), ("t001", "itunes"), ("t002", None), ("t100", "a-licensed-source")):
            session.add(TrackAudio(track_id=tid, pipeline="p", provider=provider, embedding=blob, ok=True))
        session.commit()

        assert audio.LICENSED_AUDIO == frozenset()  # what ships: nothing is licensed
        assert AudioSpace.load(session, catalog) is None
        assert audio.refresh_audio_space(session, catalog) is None

        # a licensed source, once there is one, comes back on its own; the previews still do not
        monkeypatch.setattr(audio, "LICENSED_AUDIO", frozenset({"a-licensed-source"}))
        loaded = AudioSpace.load(session, catalog)
        assert [str(catalog.ids[i]) for i in loaded.rows] == ["t100"]


def test_the_listening_job_refuses_to_run_without_a_licensed_source(monkeypatch, capsys):
    import extract_audio

    monkeypatch.setattr("sys.argv", ["extract_audio.py", "--limit", "1", "--find"])
    assert extract_audio.main() == 2
    assert "LICENSED_AUDIO is empty" in capsys.readouterr().err
