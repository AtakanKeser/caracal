"""Reading the shortlist: which of the songs the index found actually answer the request."""

import numpy as np
import pytest

from caracal.rerank import KEEP, Picks, pick, shortlist_text


class Chooser:
    """A model that returns whatever it was told to, and records what it was shown."""

    def __init__(self, ids: list[str] | Exception) -> None:
        self.answer = ids
        self.prompts: list[str] = []

    def choose(self, system: str, prompt: str, schema):
        self.prompts.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return Picks(ids=self.answer)


def test_the_model_is_shown_what_is_known_about_each_song(catalog):
    cards = {catalog.ids[0]: "A song about the sea. Good for summer."}
    text = shortlist_text(catalog, [0, 1], cards)
    first = catalog.track_at(0)
    assert (
        text.splitlines()[0] == f"id={first.id} | {first.name} — {first.primary_artist} | A song about the sea. Good for summer."
    )
    assert text.splitlines()[1].endswith("| ")  # a song with no card is still offered, with nothing claimed


def test_only_songs_from_the_shortlist_come_back(catalog):
    llm = Chooser([catalog.ids[2], "a-song-that-was-not-offered", catalog.ids[0], catalog.ids[0]])
    assert pick(llm, "songs about the sea", catalog, [0, 1, 2], {}) == [catalog.ids[2], catalog.ids[0]]


def test_an_empty_answer_is_an_answer(catalog):
    """ "None of these fit" is what the shortlist deserves when none of them do."""
    assert pick(Chooser([]), "songs about Istanbul", catalog, [0, 1], {}) == []


def test_a_reranker_that_fails_costs_only_its_ordering(catalog):
    assert pick(Chooser(RuntimeError("provider down")), "anything", catalog, [0, 1], {}) == []
    assert pick(None, "anything", catalog, [0, 1], {}) == []
    assert pick(Chooser([catalog.ids[0]]), "anything", catalog, [], {}) == []


def test_at_most_ten_songs_are_put_at_the_front(catalog):
    ids = [catalog.ids[i] for i in range(min(15, catalog.size))]
    assert len(pick(Chooser(ids), "anything", catalog, list(range(len(ids))), {})) <= KEEP


@pytest.mark.parametrize("n", [1, 5, 10])
def test_the_earlier_a_pick_the_more_it_is_worth(catalog, n):
    from caracal.recommender import W_PICK, TasteProfile, build_queue

    rows = np.arange(n)
    q = build_queue(catalog, TasteProfile(), size=min(n, 8), seed=1, picked_rows=rows)
    assert q.items and q.items[0].track.id == catalog.ids[0]
    assert W_PICK > 0
