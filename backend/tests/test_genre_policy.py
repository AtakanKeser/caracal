"""The genre policy: the tier each label earns, what validate catches, and what the policy hash covers."""

import json
from dataclasses import replace

import pytest
from build_catalog import FAMILY_PATTERNS, STORE_MAPPING_VERSION

from caracal import genre_policy as gp
from caracal.genre_policy import SOURCED, STRONG, UNUSED, WEAK, tier_for

FAMILIES = list(FAMILY_PATTERNS)
V2 = "gpt-5.4-mini/genre-v2"
STYLES_THAT_FAILED = [
    "rock",
    "folk / acoustic",
    "indie / alternative",
    "metal",
    "r&b / soul",
    "jazz",
    "blues",
    "classical",
    "country",
    "punk",
    "reggae",
    "soundtrack",
    "funk / disco",
    "chill / lo-fi",
]

DEFAULTS = [  # (source, version, confidence, family, score) -> tier, one row per line of the spec's table
    ("dataset", "", None, "rock", None, SOURCED),
    ("store", "itunes-v2", None, "hip hop", None, SOURCED),
    *[("llm", V2, "high", fam, None, STRONG) for fam in ("pop", "hip hop", "electronic")],
    *[("llm", V2, "high", fam, None, WEAK) for fam in STYLES_THAT_FAILED],
    *[("llm", V2, "high", fam, None, WEAK) for fam in ("turkish", "latin", "world")],
    *[("llm", V2, "medium", fam, None, WEAK) for fam in ("pop", "rock", "turkish")],
    ("llm", V2, "low", "pop", None, UNUSED),
    ("llm", "gpt-5.4-nano/genre-v2", "high", "pop", None, UNUSED),
    ("llm", "gpt-5.4-mini/genre-v9", "high", "pop", None, UNUSED),
    ("llm", "gpt-5.4-mini/genre-v2+shape-low-t1", "high", "pop", None, UNUSED),
    ("audio-knn", "snapshot", None, "rock", 0.80, STRONG),
    ("audio-knn", "snapshot", None, "rock", 0.95, STRONG),
    ("audio-knn", "snapshot", None, "rock", 0.65, WEAK),
    ("audio-knn", "snapshot", None, "rock", 0.79, WEAK),
    ("audio-knn", "snapshot", None, "rock", 0.64, UNUSED),
    ("audio-knn", "snapshot", None, "turkish", 0.95, UNUSED),
    ("audio-knn", "unchecked-snapshot", None, "rock", 0.95, UNUSED),
    ("artist", "own-v1", None, "rock", 4.0, WEAK),
    ("artist", "collaborators-v1", None, "rock", 4.0, UNUSED),
    ("clap-zeroshot", "v1", None, "rock", 0.9, UNUSED),
    ("llm", V2, "high", "", None, UNUSED),
]


@pytest.mark.parametrize(("source", "version", "confidence", "family", "score", "tier"), DEFAULTS)
def test_every_label_earns_the_tier_the_policy_gives_it(monkeypatch, source, version, confidence, family, score, tier):
    monkeypatch.setattr(gp, "AUDIO_KNN_VERSIONS", frozenset({"snapshot"}))
    assert tier_for(source, version, confidence, family, score) == tier


def test_a_scene_family_is_strong_only_where_its_gate_names_it(monkeypatch):
    """The v3b dev numbers split turkish and latin, so one scene can pass while another does not."""
    gate = replace(gp.LLM_GATES[V2], strong={"high": frozenset({"pop", "hip hop", "electronic", "turkish"})}, scene_check="test")
    monkeypatch.setitem(gp.LLM_GATES, V2, gate)
    assert tier_for("llm", V2, "high", "turkish", None) == STRONG
    assert tier_for("llm", V2, "high", "latin", None) == WEAK
    assert tier_for("llm", V2, "high", "world", None) == WEAK


def test_medium_answers_pass_only_for_the_families_listed_under_medium(monkeypatch):
    gate = replace(gp.LLM_GATES[V2], strong={"high": frozenset({"pop"}), "medium": frozenset({"pop"})})
    monkeypatch.setitem(gp.LLM_GATES, V2, gate)
    assert tier_for("llm", V2, "medium", "pop", None) == STRONG
    assert tier_for("llm", V2, "medium", "rock", None) == WEAK
    assert tier_for("llm", V2, "high", "rock", None) == WEAK


def test_store_labels_can_be_switched_off_at_build_time(monkeypatch):
    assert tier_for("store", "itunes-v2", None, "pop", None) == SOURCED
    assert tier_for("store", "itunes-v1", None, "pop", None) == UNUSED  # another mapping was never checked
    monkeypatch.setattr(gp, "STORE_SOURCED", False)
    assert tier_for("store", "itunes-v2", None, "pop", None) == UNUSED


def test_the_shipped_policy_validates():
    assert gp.validate(FAMILIES, STORE_MAPPING_VERSION) == [] and gp.runtime_problems() == []


def _problems(monkeypatch, **settings) -> str:
    for name, value in settings.items():
        monkeypatch.setattr(gp, name, value)
    return "\n".join(gp.validate(FAMILIES, STORE_MAPPING_VERSION))


def _gate(**changes) -> dict:
    return {V2: replace(gp.LLM_GATES[V2], **changes)}


def test_validate_catches_a_misspelt_family(monkeypatch):
    assert "'hip-hop'" in _problems(monkeypatch, LLM_GATES=_gate(strong={"high": frozenset({"pop", "hip-hop"})}))


def test_validate_catches_a_scene_family_without_its_scene_check(monkeypatch):
    assert "scene check" in _problems(monkeypatch, LLM_GATES=_gate(strong={"high": frozenset({"turkish"})}))
    assert _problems(monkeypatch, LLM_GATES=_gate(strong={"high": frozenset({"turkish"})}, scene_check="G2 v3, 2026-09-12")) == ""


def test_validate_catches_a_short_sha_a_self_replacement_and_an_odd_confidence(monkeypatch):
    assert "sha256" in _problems(monkeypatch, LLM_GATES=_gate(prompt_sha256="b097b0"))
    assert "replace itself" in _problems(monkeypatch, LLM_GATES=_gate(replaces=(V2,)))
    assert "'low'" in _problems(monkeypatch, LLM_GATES=_gate(strong={"low": frozenset({"pop"})}))


def test_validate_catches_exclusions_that_skip_strong_and_weights_out_of_order(monkeypatch):
    assert "EXCLUDE_TIERS" in _problems(monkeypatch, EXCLUDE_TIERS=frozenset({SOURCED}))
    monkeypatch.undo()
    assert "TIER_WEIGHTS" in _problems(monkeypatch, TIER_WEIGHTS={SOURCED: 1.0, STRONG: 0.3, WEAK: 0.4})
    monkeypatch.undo()
    assert "TIER_WEIGHTS" in _problems(monkeypatch, TIER_WEIGHTS={SOURCED: 1.5, STRONG: 1.2, WEAK: 0.6})  # sourced is 1
    assert gp.runtime_problems()
    monkeypatch.undo()
    assert "AUDIO_KNN_WEAK" in _problems(monkeypatch, AUDIO_KNN_WEAK=0.9)


def test_validate_catches_a_store_mapping_the_build_does_not_use(monkeypatch):
    assert "STORE_MAPPING" in _problems(monkeypatch, STORE_MAPPING="itunes-v1")
    assert gp.validate(FAMILIES, "itunes-v3")  # and the other way round


def test_the_policy_description_is_plain_json():
    described = gp.describe()
    assert json.loads(json.dumps(described)) == described
    assert described["llm_gates"][V2]["strong"] == {"high": ["electronic", "hip hop", "pop"]}


def test_the_hash_covers_build_time_settings_and_nothing_read_at_runtime(monkeypatch):
    shipped = gp.policy_hash()
    for name, value in (
        ("TIER_WEIGHTS", {SOURCED: 1.0, STRONG: 0.7, WEAK: 0.3}),
        ("EXCLUDE_TIERS", frozenset({SOURCED, STRONG, WEAK})),
        ("STORE_DISPLAY", True),
    ):
        monkeypatch.setattr(gp, name, value)
        assert gp.policy_hash() == shipped, name
    monkeypatch.undo()
    for name, value in (
        ("LLM_GATES", _gate(strong={"high": frozenset({"hip hop", "electronic"})})),
        ("STORE_SOURCED", False),
        ("AUDIO_KNN_VERSIONS", frozenset({"snapshot"})),
    ):
        monkeypatch.setattr(gp, name, value)
        assert gp.policy_hash() != shipped, name
        monkeypatch.undo()


V3 = "gpt-5.4-mini/genre-v3"


def test_prompt_v3_counts_turkish_as_strong_only_where_the_songs_region_tag_agrees():
    """Asked again about v2's failures, v3 still called four Kurdish-language songs turkish at high confidence."""
    assert tier_for("llm", V3, "high", "turkish", None, region="turkish") == STRONG
    assert tier_for("llm", V3, "medium", "turkish", None, region="turkish") == STRONG
    assert tier_for("llm", V3, "high", "turkish", None, region="") == WEAK
    assert tier_for("llm", V3, "high", "turkish", None) == WEAK  # a caller that passes no region never gets strong
    assert tier_for("llm", V3, "medium", "pop", None, region="turkish") == WEAK  # the tag confirms only what is named
    assert tier_for("llm", V3, "high", "latin", None, region="latin") == WEAK
    assert tier_for("llm", V3, "high", "pop", None) == STRONG
    assert tier_for("llm", V3, "low", "turkish", None, region="turkish") == UNUSED


def test_validate_catches_region_confirmed_families_it_cannot_check(monkeypatch):
    assert "scene check" in _problems(monkeypatch, LLM_GATES=_gate(strong_with_region={"high": {"turkish": "turkish"}}))
    monkeypatch.undo()
    assert "'hip-hop'" in _problems(monkeypatch, LLM_GATES=_gate(strong_with_region={"high": {"hip-hop": "x"}}, scene_check="t"))
    monkeypatch.undo()
    assert "region tag" in _problems(monkeypatch, LLM_GATES=_gate(strong_with_region={"high": {"pop": ""}}))
    monkeypatch.undo()
    assert "'low'" in _problems(monkeypatch, LLM_GATES=_gate(strong_with_region={"low": {"pop": "x"}}))


def test_the_hash_changes_with_a_region_confirmed_family(monkeypatch):
    shipped = gp.policy_hash()
    monkeypatch.setattr(gp, "LLM_GATES", {**gp.LLM_GATES, **_gate(strong_with_region={"high": {"pop": "turkish"}})})
    assert gp.policy_hash() != shipped
