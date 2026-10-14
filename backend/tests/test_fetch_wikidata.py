"""scripts/fetch_wikidata.py: every MusicBrainz artist in Wikidata, 256 prefixes, split when too big."""

from __future__ import annotations

import fetch_wikidata as fw

URI = "http://www.wikidata.org/entity/"


class FakeSparql:
    """Answers each prefix query with one artist, and refuses the prefix "ab" as too big."""

    def __init__(self):
        self.prefixes = []

    def select(self, query):
        prefix = query.split('STRSTARTS(?mbid, "')[1].split('"')[0]
        self.prefixes.append(prefix)
        if prefix == "ab":
            raise RuntimeError("the Wikidata Query Service did not answer")
        return [{"mbid": {"value": prefix + "-artist"}, "genre": {"value": URI + "Q1"}, "country": {"value": URI + "Q43"}}]


def test_every_prefix_is_asked_and_a_refused_one_in_sixteen_parts():
    sparql = FakeSparql()
    known = fw.all_artists(sparql, log=lambda s: None)
    assert len([p for p in sparql.prefixes if len(p) == 2]) == 256
    assert [p for p in sparql.prefixes if len(p) == 3] == [f"ab{c}" for c in fw.HEX]
    assert len(known) == 255 + 16 and known["00-artist"].genres == {"Q1"} and known["abf-artist"].countries == {"Q43"}
