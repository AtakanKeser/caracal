import numpy as np

from caracal.recommender import TasteProfile, build_queue, describe_filters


def test_cold_start_queue_is_diverse_and_popular_leaning(catalog):
    q = build_queue(catalog, TasteProfile(), size=6, seed=1)
    assert len(q.items) == 6
    artists = [r.track.primary_artist for r in q.items]
    assert len(set(artists)) == 6  # one per artist
    assert q.pool_size == catalog.size and not q.relaxed
    assert all("popular" in r.reason for r in q.items)


def test_taste_vector_pulls_similar_tracks(catalog):
    jazz_idx = catalog.indices_for(["t100", "t101"])
    tp = TasteProfile(positive=catalog.vector_from_tracks(jazz_idx), liked_ids=["t100", "t101"])
    q = build_queue(catalog, tp, size=4, seed=3)
    fams = [r.track.families[0] for r in q.items]
    assert fams.count("jazz") >= 1
    assert any("you liked" in r.reason for r in q.items)


def test_dislikes_and_recent_plays_are_excluded(catalog):
    tp = TasteProfile(disliked_ids={"t000", "t001", "t002"}, recent_ids=["t010", "t011"])
    q = build_queue(catalog, tp, size=20, seed=0)
    ids = {r.track.id for r in q.items}
    assert not ids & {"t000", "t001", "t002", "t010", "t011"}


def test_filters_narrow_the_pool_and_only_soft_rules_give_way(catalog):
    strict = [
        {"feature": "genre", "op": "=", "value": "jazz"},
        {"feature": "year", "op": "between", "value": [1959, 1961]},
        {"feature": "tempo", "op": ">", "value": 999},  # impossible
    ]
    q = build_queue(catalog, TasteProfile(), filters=strict, size=3, seed=0)
    assert q.relaxed and q.dropped == ["tempo"]
    assert all(r.track.families == ["jazz"] and 1959 <= r.track.year <= 1961 for r in q.items)
    assert {f["feature"] for f in q.applied_filters} == {"genre", "year"}
    assert all("matches" in r.reason for r in q.items)

    # asking for more than the narrow pool holds: the hard rules stay and the queue comes back short,
    # never padded with music the listener did not ask for
    q = build_queue(catalog, TasteProfile(), filters=strict, size=5, max_per_artist=3, seed=0)
    assert [f["feature"] for f in q.applied_filters] == ["genre", "year"] and len(q.items) == 3

    # a pool the listener has fully played lets recent tracks back in rather than going silent,
    # and says so
    tp = TasteProfile(recent_ids=["t100", "t101", "t102"])
    q = build_queue(catalog, tp, filters=strict[:2], size=3, seed=0)
    assert q.relaxed and "recent" in q.dropped and q.items
    assert all(r.track.families == ["jazz"] and 1959 <= r.track.year <= 1961 for r in q.items)


def test_asking_for_one_artist_lifts_the_one_per_artist_rule(catalog):
    q = build_queue(catalog, TasteProfile(), [{"feature": "artist", "op": "=", "value": "Aphex Twin"}], size=3, seed=0)
    assert len(q.items) == 3 and {r.track.primary_artist for r in q.items} == {"Aphex Twin"}


def test_family_weights_bias_scores(catalog):
    tp = TasteProfile(family_weights={"turkish": 1.0}, regions={"turkish": 1.0})  # as build_profile derives it
    q = build_queue(catalog, tp, size=3, seed=0)
    assert sum(r.track.families == ["turkish"] for r in q.items) >= 1


def test_describe_filters():
    assert (
        describe_filters(
            [{"feature": "genre", "op": "=", "value": "rock"}, {"feature": "year", "op": "between", "value": [1980, 1989]}]
        )
        == "rock · 1980–1989"
    )
    assert describe_filters([]) == "anything"
    assert describe_filters([{"feature": "explicit", "op": "=", "value": False}]) == "clean"
    assert (
        describe_filters(
            [
                {"feature": "valence", "op": "<", "value": 0.35},
                {"feature": "genre", "op": "=", "value": "hip hop"},
                {"feature": "tempo", "op": ">=", "value": 120},
                {"feature": "liveness", "op": "between", "value": [0.1, 0.4]},
            ]
        )
        == "sad · hip hop · fast · liveness 0.1–0.4"
    )


def test_empty_pool_returns_no_items(catalog):
    tp = TasteProfile(disliked_ids=set(catalog.ids.tolist()))
    q = build_queue(catalog, tp, size=3)
    assert q.items == [] and q.pool_size == 0
    assert np.isfinite(0)


def test_tracks_without_audio_features_take_at_most_a_quarter_of_a_queue(catalog, monkeypatch):
    """Current chart songs have no feature vector: they may come up, they must never dominate."""
    base = build_queue(catalog, TasteProfile(), size=8, seed=1)
    leaders = catalog.indices_for([r.track.id for r in base.items])
    flags = np.ones(catalog.size, dtype=bool)
    flags[leaders] = False  # the tracks a cold listener would get first lose their audio features
    monkeypatch.setattr(catalog, "has_features", flags)

    q = build_queue(catalog, TasteProfile(), size=8, seed=1)
    assert len(q.items) == 8  # still a full queue: nothing was excluded outright
    featureless = [r.track.id for r in q.items if not flags[catalog.indices_for([r.track.id])[0]]]
    assert 1 <= len(featureless) <= 2  # present, capped at a quarter

    # when nothing else fits the request, the cap gives way rather than the queue coming back short
    monkeypatch.setattr(catalog, "has_features", np.zeros(catalog.size, dtype=bool))
    assert len(build_queue(catalog, TasteProfile(), size=8, seed=1).items) == 8


def test_describe_filters_shows_a_single_year_once():
    assert describe_filters([{"feature": "year", "op": "between", "value": [2026, 2026]}]) == "2026"


def test_a_genre_the_listener_never_named_leans_the_queue_instead_of_ruling_it(catalog):
    """Asked for something the filter language cannot express, the model answers in filters anyway.
    Applied as a condition, its guess hides everything else; applied as a lean, it only tilts."""
    hard = [{"feature": "genre", "op": "=", "value": "jazz"}]
    soft = [{"feature": "genre", "op": "=", "value": "jazz", "soft": True}]

    strict = build_queue(catalog, TasteProfile(), hard, size=6, max_per_artist=3, seed=0)
    assert all(r.track.families == ["jazz"] for r in strict.items)

    leaning = build_queue(catalog, TasteProfile(), soft, size=6, max_per_artist=3, seed=0)
    fams = [r.track.families[0] for r in leaning.items]
    assert len(leaning.items) == 6
    assert "jazz" in fams  # the lean is felt
    assert any(f != "jazz" for f in fams)  # but nothing else is hidden
    assert leaning.pool_size > strict.pool_size


def test_what_the_listener_asked_to_keep_out_stays_out(catalog):
    """ "rock ama metal olmasın" is two conditions, and the second is as binding as the first."""
    filters = [
        {"feature": "genre", "op": "=", "value": "rock"},
        {"feature": "genre", "op": "=", "value": "metal", "exclude": True},
    ]
    q = build_queue(catalog, TasteProfile(), filters, size=8, max_per_artist=3, seed=0)
    assert q.items and all("rock" in r.track.families for r in q.items)
    assert not any("metal" in r.track.families for r in q.items)
    assert describe_filters(filters) == "rock · no metal"

    # an exclusion is never given up to fill a queue, however narrow that leaves the pool
    narrow = [*filters, {"feature": "tempo", "op": ">", "value": 999}]
    q = build_queue(catalog, TasteProfile(), narrow, size=8, max_per_artist=3, seed=0)
    assert q.dropped == ["tempo"] and not any("metal" in r.track.families for r in q.items)


def test_the_songs_a_request_named_lead_the_queue(catalog):
    seeds = catalog.indices_for([catalog.ids[7], catalog.ids[19]])
    q = build_queue(catalog, TasteProfile(), size=6, seed=3, seed_rows=seeds)
    assert {catalog.ids[7], catalog.ids[19]} <= {r.track.id for r in q.items}
    # and what sounds like them comes with: the rest of the queue is not the cold-start queue
    plain = {r.track.id for r in build_queue(catalog, TasteProfile(), size=6, seed=3).items}
    assert {r.track.id for r in q.items} != plain


def test_keeping_an_artist_out_is_not_asking_for_one(catalog):
    """Asking *for* an artist lifts the one-track-per-artist rule; asking to keep one *out* does not.
    "rock ama Queen olmasın" was coming back with the limit lifted, so one remaining artist could
    take the whole queue."""
    excluded = catalog.track_at(0).primary_artist
    rock = {"feature": "genre", "op": "=", "value": "rock"}
    keep_out = [rock, {"feature": "artist", "op": "=", "value": excluded, "exclude": True}]
    ask_for = [rock, {"feature": "artist", "op": "=", "value": excluded}]

    q = build_queue(catalog, TasteProfile(), keep_out, size=4, seed=0)
    artists = [r.track.primary_artist for r in q.items]
    assert excluded not in artists
    assert len(set(artists)) > 1  # the limit still spreads the queue over what is left
    assert max(artists.count(a) for a in artists) <= 2  # the narrow-pool allowance, not the whole queue

    # the inclusive form still does lift it, which is the behaviour worth keeping
    asked = build_queue(catalog, TasteProfile(), ask_for, size=4, seed=0)
    assert {r.track.primary_artist for r in asked.items} == {excluded}


def test_a_year_the_model_got_wrong_does_not_break_the_label():
    """A label is not worth failing a request over."""
    assert describe_filters([{"feature": "year", "op": "between", "value": [1990]}]) == "[1990]"
    assert describe_filters([{"feature": "year", "op": "=", "value": "the 90s"}]) == "the 90s"
    assert describe_filters([{"feature": "year", "op": "=", "value": 1994}]) == "1994"


def test_a_queue_does_not_repeat_one_reason_for_every_song(catalog):
    """Asking for a genre used to overwrite every slot's reason with the same sentence, so the one
    claim the app is built on collapsed into one line printed eight times."""
    liked = catalog.indices_for(["t000", "t001"])  # two Queen songs
    tp = TasteProfile(
        positive=catalog.vector_from_tracks(liked),
        liked_ids=["t000", "t001"],
        family_weights={"rock": 1.0},
        artist_affinity={int(catalog.artist_codes[liked[0]]): 1.0},
    )
    q = build_queue(catalog, tp, size=6, seed=2, filters=[{"feature": "genre", "op": "=", "value": "rock"}])
    reasons = [r.reason for r in q.items]
    assert len(q.items) >= 3
    assert len(set(reasons)) > 1, reasons
    # and the song-specific ones are what most slots carry
    generic = [r for r in reasons if r.startswith("matches ")]
    assert len(generic) < len(reasons)


def test_a_request_that_names_a_song_takes_its_language_and_kind(catalog):
    """ "Sagopa Kajmer gibi" from a pop and rock listener came back as the named song and seven by Toto
    and Dua Lipa: every Turkish song carried the push-back meant for regional music the listener never
    showed interest in, and the family lift went to their pop and rock instead of the rap they asked
    for. Naming a song is interest in its region and its kind."""
    listener = TasteProfile(family_weights={"pop": 1.0, "rock": 1.0})
    for named, kin in [("t120", "Tarkan"), ("t080", "Kendrick Lamar")]:  # Sezen Aksu: Turkish; Nas: hip hop
        seed_rows = catalog.indices_for([named])
        asked = catalog.track_at(int(seed_rows[0]))
        for rng_seed in range(5):
            q = build_queue(catalog, listener, size=6, seed=rng_seed, seed_rows=seed_rows)
            reasons = {r.track.primary_artist: r.reason for r in q.items}
            assert reasons[asked.primary_artist] == "one of the songs your request points to"
            assert reasons.get(kin) == f"picked to go with “{asked.name}” by {asked.primary_artist}"

            plain = build_queue(catalog, listener, size=6, seed=rng_seed)
            assert kin not in {r.track.primary_artist for r in plain.items}
