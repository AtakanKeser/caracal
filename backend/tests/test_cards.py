"""The semantic half of a request: card search, and how it reaches the queue."""

import numpy as np

from caracal import cards as cards_mod
from caracal.recommender import TasteProfile, build_queue
from caracal.routers.profiles import text_scores_for


class FakeIndex:
    """Stands in for the real index: the same shape of answer, no model and no vectors."""

    def __init__(self, hits: list[tuple[int, float]]) -> None:
        self.hits = hits
        self.queries: list[str] = []

    def search(self, query: str, keep: int = 1000) -> list[tuple[int, float]]:
        self.queries.append(query)
        return self.hits[:keep]


def _index(vectors, rows, searchable, monkeypatch, query=(1.0, 0.0), pop=None):
    index = cards_mod.CardIndex.__new__(cards_mod.CardIndex)
    index.vectors = np.array(vectors, dtype="float16")
    index.rows = np.array(rows)
    index.searchable = np.array(searchable)
    # equally well known unless a test says otherwise, so the popularity tie-break stays out of the way
    index.pop = np.zeros(len(index.searchable), dtype="float32") if pop is None else np.array(pop, dtype="float32")
    monkeypatch.setattr(index, "_encode", lambda text: np.array(query, dtype="float32"))
    return index


def test_card_strength_is_relative_to_the_other_cards(catalog, monkeypatch):
    """This model's cosines all sit near 0.8; what carries information is the gap between them."""
    index = _index([[1.0, 0.0], [0.8, 0.6], [0.6, 0.8]], [5, 6, 7], [0, 1, 2], monkeypatch)

    hits = dict(index.search("anything", keep=3))
    assert hits[5] == 1.0 and hits[7] == 0.0  # best and weakest of the kept set
    assert 0.4 < hits[6] < 0.6  # in between, on the same scale the queue's weights are tuned for


def test_only_cards_that_carry_knowledge_answer_a_question(catalog, monkeypatch):
    """A card with nothing but a name can match nothing but a name, and FTS5 already does that. The
    best-matching card is skipped here because it has no knowledge in it."""
    index = _index([[1.0, 0.0], [0.8, 0.6], [0.6, 0.8]], [5, 6, 7], [1, 2], monkeypatch)

    hits = index.search("anything", keep=3)
    assert [row for row, _ in hits] == [6, 7]  # row 5 was never searched
    assert dict(hits)[6] == 1.0


def test_stored_card_hits_become_a_score_per_track(catalog):
    class P:
        active_text = {"ids": [catalog.ids[3], "no-such-track", catalog.ids[9]], "scores": [1.0, 0.9, 0.4]}

    scores = text_scores_for(catalog, P())
    assert scores is not None and scores.shape == (catalog.size,)
    assert scores[3] == 1.0 and scores[9] == 0.4  # the unknown id is skipped without shifting the rest
    assert scores.sum() == 1.4

    class Empty:
        active_text = None

    assert text_scores_for(catalog, Empty()) is None


def test_a_matching_card_lifts_a_track_the_audio_would_not_have_chosen(catalog):
    plain = build_queue(catalog, TasteProfile(), size=5, seed=2)
    outsider = next(i for i in range(catalog.size) if catalog.ids[i] not in {r.track.id for r in plain.items})
    scores = np.zeros(catalog.size, dtype="float32")
    scores[outsider] = 1.0

    lifted = build_queue(catalog, TasteProfile(), size=5, seed=2, text_scores=scores)
    assert lifted.items[0].track.id == catalog.ids[outsider]


def test_a_request_carries_the_card_search_with_it(app_client, catalog):
    """The words the listener typed reach the card index, and the answer is kept with the request so
    a refill continues it; a reset drops it."""
    from sqlalchemy import select

    from caracal.db import Profile, get_session

    index = FakeIndex([(2, 1.0), (5, 0.5)])
    cards_mod.set_card_index(index)
    session = next(get_session())
    try:
        pid = app_client.post("/profiles", json={"name": "Semantic"}).json()["id"]
        app_client.post(f"/profiles/{pid}/command", json={"message": "sad songs about the sea"})
        # no model here, so the listener's own words stand in for the description it would have written
        assert index.queries == ["sad songs about the sea"]

        stored = session.execute(select(Profile.active_text).where(Profile.id == pid)).scalar_one()
        assert stored["ids"] == [catalog.ids[2], catalog.ids[5]] and stored["scores"] == [1.0, 0.5]

        # a request the rules read completely is already fully expressed as filters: asking the card
        # index would only rank the pool by which titles share words with the sentence
        app_client.post(f"/profiles/{pid}/command", json={"message": "sad 90s rock"})
        assert index.queries == ["sad songs about the sea"]

        app_client.post(f"/profiles/{pid}/command", json={"message": "reset"})
        session.expire_all()
        assert session.execute(select(Profile.active_text).where(Profile.id == pid)).scalar_one() is None
    finally:
        cards_mod.set_card_index(None)


def test_without_an_index_everything_works_as_before(app_client):
    cards_mod.set_card_index(None)
    pid = app_client.post("/profiles", json={"name": "No index"}).json()["id"]
    out = app_client.post(f"/profiles/{pid}/command", json={"message": "sad jazz"}).json()
    assert out["queue"]["items"]


def test_only_a_genre_the_listener_named_is_a_condition(app_client):
    """ "türkçe rap" names its genres; "ayrılık şarkıları" does not, so whatever genre comes back is
    the model's guess about what would suit, and a guess must not narrow the catalog."""
    from caracal import deps
    from caracal.routers.command import mark_inferred

    interpreter = deps.get_interpreter()

    def marked(message: str, values: list[str]) -> list[bool]:
        filters = [{"feature": "genre", "op": "=", "value": v} for v in values]
        mark_inferred(interpreter, message, filters)
        return [f["soft"] for f in filters]

    assert marked("türkçe rap", ["turkish", "hip hop"]) == [False, False]
    assert marked("ayrılık şarkıları", ["chill / lo-fi"]) == [True]
    assert marked("yağmur hakkında şarkılar", ["world"]) == [True]
    assert marked("play some jazz", ["jazz"]) == [False]


def test_a_named_song_that_is_not_in_the_catalog_is_left_out(catalog):
    """A model naming "Eurovision winners" will name songs the catalog does not have. Those simply
    do not become seeds; nothing is guessed in their place."""
    from caracal.routers.command import resolve_seeds

    real = catalog.track_at(0)
    found = resolve_seeds(catalog, [f"{real.name} {real.primary_artist}", "Nonexistent Song By Nobody At All"])
    assert real.id in found
    assert len(found) <= 2  # per_seed=2 for the one that matched, nothing for the one that did not


def test_the_cards_are_searched_only_when_meaning_is_in_play(app_client):
    """The plan's description when there is one; the listener's words when there is no model; and
    nothing at all for a request that is fully expressed as filters."""
    from caracal import deps
    from caracal.interpreter.schema import Intent
    from caracal.routers.command import card_query

    interpreter = deps.get_interpreter()

    def q(description: str, message: str, source: str) -> str:
        return card_query(interpreter, Intent(kind="recommend", description=description), message, source)

    assert q("songs about Istanbul", "İstanbul hakkında şarkılar", "llm") == "songs about Istanbul"
    assert q("", "koşu için dakikada 170 vuruş", "llm") == ""  # the model said it is all filters
    assert q("", "sad songs about the sea", "rules") == "sad songs about the sea"
    assert q("", "sad 90s rock", "rules") == ""  # the rules read it completely


def test_a_queue_built_from_named_songs_says_so(app_client, catalog):
    """ "Şımarık gibi" is not "Getting to know you"; the label should name what the request named."""
    from sqlalchemy import select

    from caracal.db import Profile, get_session
    from caracal.routers.profiles import seed_label

    pid = app_client.post("/profiles", json={"name": "Seeded"}).json()["id"]
    session = next(get_session())
    profile = session.execute(select(Profile).where(Profile.id == pid)).scalar_one()
    profile.active_seeds = [catalog.ids[4], catalog.ids[9]]
    session.commit()

    first = catalog.track_at(4)
    assert seed_label(catalog, profile) == f"{first.name} · {first.primary_artist} and 1 more"
    assert app_client.post(f"/profiles/{pid}/queue", json={"size": 3, "exclude_ids": []}).json()["label"].startswith(first.name)


def test_the_shortlist_comes_back_in_order(catalog, monkeypatch):
    """argpartition promises membership, not order. With a thousand kept and two hundred read, an
    unsorted answer hands the reader two hundred arbitrary cards instead of the two hundred best."""
    import numpy as np

    rng = np.random.default_rng(0)
    n = 500
    vectors = rng.normal(size=(n, 8)).astype("float16")
    index = _index(vectors, np.arange(n), np.arange(n), monkeypatch, query=tuple(rng.normal(size=8)))

    hits = index.search("anything", keep=100)
    scores = [score for _, score in hits]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] == 1.0 and scores[-1] == 0.0


def test_clearing_the_steering_clears_all_of_it(app_client, catalog):
    """Five fields steer a queue. Clearing one left the reranker's picks — the largest single term
    in the score — driving the queue the listener had just dismissed."""
    from sqlalchemy import select

    from caracal.db import Profile, get_session
    from caracal.routers.profiles import clear_steering

    pid = app_client.post("/profiles", json={"name": "Steered"}).json()["id"]
    session = next(get_session())
    profile = session.execute(select(Profile).where(Profile.id == pid)).scalar_one()
    profile.active_filters = [{"feature": "genre", "op": "=", "value": "jazz"}]
    profile.active_label = "jazz"
    profile.active_text = {"query": "q", "ids": [catalog.ids[1]], "scores": [1.0]}
    profile.active_seeds = [catalog.ids[2]]
    profile.active_picks = [catalog.ids[3]]
    session.commit()

    app_client.post(f"/profiles/{pid}/command", json={"message": "reset"})
    session.expire_all()
    profile = session.execute(select(Profile).where(Profile.id == pid)).scalar_one()
    assert (profile.active_filters, profile.active_label, profile.active_text) == (None, None, None)
    assert (profile.active_seeds, profile.active_picks) == (None, None)

    profile.active_picks = [catalog.ids[3]]
    session.commit()
    app_client.delete(f"/profiles/{pid}/filters")  # the "clear" button takes the same path
    session.expire_all()
    assert session.execute(select(Profile.active_picks).where(Profile.id == pid)).scalar_one() is None
    clear_steering(profile)  # and it is safe to call twice


def test_a_song_people_know_wins_a_tie_between_two_equal_cards(catalog, monkeypatch):
    """The cosines of this model sit inside a band 0.04 wide, so ties are the normal case. Broken at
    random they fill the shortlist with songs nobody has heard of whose title carries the word."""
    same = [[1.0, 0.0], [1.0, 0.0]]
    index = _index(same, [5, 6], [0, 1], monkeypatch, pop=[0.1, 0.9])
    assert [row for row, _ in index.search("anything", keep=2)] == [6, 5]
    # and a real difference in the card still outranks being well known
    better = [[1.0, 0.0], [0.6, 0.8]]
    index = _index(better, [5, 6], [0, 1], monkeypatch, pop=[0.0, 1.0])
    assert [row for row, _ in index.search("anything", keep=2)] == [5, 6]
