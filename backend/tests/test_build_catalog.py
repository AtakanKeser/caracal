from build_catalog import families_for, parse_list


def test_parse_list_handles_python_literals_and_garbage():
    assert parse_list("['Queen']") == ["Queen"]
    assert parse_list("['Louis Armstrong', 'Earl Hines']") == ["Louis Armstrong", "Earl Hines"]
    assert parse_list("") == []
    assert parse_list(None) == []
    assert parse_list("[broken") == ["broken"]


def test_families_map_subgenres_to_coarse_buckets():
    assert "hip hop" in families_for(["southern hip hop", "trap"])
    assert "pop" in families_for(["dance pop"])
    assert "pop" in families_for(["synthpop"])
    assert "electronic" in families_for(["tech house"])
    assert "turkish" in families_for(["turkish pop"])
    assert families_for(["turkish pop"]) == ["pop", "turkish"]
    assert families_for([]) == []
    # "trap" must not be misread as "rap" inside other words, and "pop" must not match "popular"
    assert "hip hop" not in families_for(["poptimism"])
