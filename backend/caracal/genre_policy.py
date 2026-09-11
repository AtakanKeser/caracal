"""How far each source of a song's genre is trusted, in one place.

A genre family can come from the datasets, from a store's label, from a model that was asked, from
what the song's nearest neighbours sound like, or from what its artist plays elsewhere. They are not
equally right, and this module says what each one is worth, as one of three tiers:

- sourced: the datasets' own genres, and a store's label once it is mapped;
- strong: a guess whose source passed a measured check for that family;
- weak: a guess that is better than nothing and no more.

Filters, what a listener asks for and what they ask to keep out, match sourced or strong. Leans use
all three tiers, each weighted by how far it is trusted. Only sourced genres are ever shown or named
in a reason, and only the datasets' own until the store's terms have been checked.

Build-time settings are hashed into every tier file, and a file built under another policy is
refused, so an edit to one of them takes effect only after scripts/build_genre_tiers.py runs again;
no catalog rebuild is needed. Runtime settings are read when the catalog loads, at the next restart.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

RULES_VERSION = 2  # bump when tier_for's logic changes; edits to the tables below are caught by policy_hash

SOURCED, STRONG, WEAK, UNUSED = "sourced", "strong", "weak", "unused"
SCENE_FAMILIES = frozenset({"turkish", "latin", "world"})

# ---- runtime: read when the catalog loads, not part of the hash
TIER_WEIGHTS = {SOURCED: 1.0, STRONG: 0.8, WEAK: 0.4}  # leans only; not measured yet, tune with the ask suite
EXCLUDE_TIERS = frozenset({SOURCED, STRONG})  # "no metal"; add WEAK to keep weak guesses out of such queues too
STORE_DISPLAY = False  # Apple's terms on storing primaryGenreName are unchecked: store families filter and lean, never shown

# ---- build time: hashed into the tier file
STORE_SOURCED = True  # False drops every store label from the tiers without touching anything else
STORE_MAPPING = "itunes-v2"  # must equal build_catalog.STORE_MAPPING_VERSION (validate checks it)


@dataclass(frozen=True)
class PromptGate:
    prompt_sha256: str  # the exact prompt the gate measured; enrich_genres refuses to send any other
    strong: dict[str, frozenset[str]] = field(default_factory=dict)  # confidence -> families that passed on gap songs
    # confidence -> {family: the region tag a song must carry too}: strong only where the song's own tag agrees
    strong_with_region: dict[str, dict[str, str]] = field(default_factory=dict)
    scene_check: str = ""  # the scene check that passed the scene families named above; required when any is
    replaces: tuple[str, ...] = ()  # older versions whose labels this one supersedes on every song it answered
    reasoning_effort: str = "none"  # the request shape the gate measured, checked on every response
    temperature: float = 0.0


# An unlisted model/prompt version is unused: its answers went through no gate at all.
# G1, 608 gap songs with a store label, gpt-5.4-mini prompt v2, high: pop 0.79, hip hop 0.82 and electronic 0.87
# pass; rock 0.35, folk / acoustic 0.27, indie / alternative 0.22 and the rarer families do not; medium fails on
# every family. G2 (scenes) failed for v2: 17.9% false "turkish" on German-language rap by Turkish-German artists
# and on Kurdish songs, so no scene family is named. gpt-5.4-nano/genre-v2 failed G1 and is left out on purpose.
LLM_GATES: dict[str, PromptGate] = {
    "gpt-5.4-mini/genre-v2": PromptGate(
        prompt_sha256="b097b0239e497374cbb49a2f6ca98c605570dfcb08481b832b735aafe8748ef7",
        strong={"high": frozenset({"pop", "hip hop", "electronic"})},
    ),
    # Prompt v3 decides turkish and latin by the language a song is sung in. On the 608 G1 songs its high answers
    # keep v2's precision (pop 0.75, hip hop 0.80, electronic 0.81; 0.669 on style families). On a fresh scene test
    # it said "turkish" for 0 of 103 hard negatives at recall 0.88, and asked again about v2's 43 failures it took
    # German-language rap from 14 to none but still called 4 Kurdish-language songs turkish at high confidence. So its
    # turkish is strong only where the song's own region tag is turkish too; latin (7.8% false positives) and world
    # stay weak. Re-derive these families from the full run's own answers on the G1 songs once it is collected.
    "gpt-5.4-mini/genre-v3": PromptGate(
        prompt_sha256="da65ce6063f0f35016cdfdea883e9245ebdd21e6586f993c21ca0e6a997c01b2",
        strong={"high": frozenset({"pop", "hip hop", "electronic"})},
        strong_with_region={"high": {"turkish": "turkish"}, "medium": {"turkish": "turkish"}},
        scene_check="v3 scene test 2026-09-11: 0 of 103 false turkish, recall 0.88; v2's 43 failures asked again",
        replaces=("gpt-5.4-mini/genre-v2",),
    ),
}

AUDIO_KNN_VERSIONS: frozenset[str] = frozenset()  # neighbour-pool snapshots whose vote was checked; none yet
AUDIO_KNN_STRONG, AUDIO_KNN_WEAK = 0.80, 0.65  # vote share
AUDIO_KNN_SCENES = False  # decision doc §2.2: the vote never creates scene families (open question 6)
ARTIST_VERSIONS = frozenset({"own-v1"})  # the artist's own labels only


def tier_for(
    source: str, version: str, confidence: str | None, family: str, score: float | None, region: str | None = None
) -> str:
    """The tier one label earns: sourced, strong, weak or unused.

    `region` is the song's own region tag. It only ever confirms a family a gate names under
    strong_with_region; a caller that passes none gets no strong label from such a rule.
    """
    if not family:
        return UNUSED
    if source == "dataset":
        return SOURCED
    if source == "store":
        return SOURCED if STORE_SOURCED and version == STORE_MAPPING else UNUSED
    if source == "llm":
        gate = LLM_GATES.get(version)
        if gate is None or confidence not in ("high", "medium"):
            return UNUSED
        if family in gate.strong.get(confidence, frozenset()):
            return STRONG
        needs = gate.strong_with_region.get(confidence, {}).get(family)
        return STRONG if needs is not None and region == needs else WEAK
    if source == "audio-knn":
        if version not in AUDIO_KNN_VERSIONS or score is None:
            return UNUSED
        if family in SCENE_FAMILIES:
            return WEAK if AUDIO_KNN_SCENES and score >= AUDIO_KNN_STRONG else UNUSED
        return STRONG if score >= AUDIO_KNN_STRONG else WEAK if score >= AUDIO_KNN_WEAK else UNUSED
    if source == "artist":
        return WEAK if version in ARTIST_VERSIONS else UNUSED
    return UNUSED  # CLAP zero-shot and any source not named here


def validate(families: list[str], store_mapping_version: str) -> list[str]:
    """Everything wrong with the tables above, in plain sentences; empty when the policy can be built under.

    The family list and the store mapping's version are passed in because this module cannot import the
    build script that owns them. A misspelt family is the mistake worth catching first: "hip-hop" in a gate
    would not fail anywhere, it would only quietly leave every hip hop guess weak.
    """
    problems: list[str] = []
    known = set(families)
    for fam in sorted(SCENE_FAMILIES - known):
        problems.append(f"scene family {fam!r} is not one of the catalog's families")
    for version, gate in LLM_GATES.items():
        for confidence, named in gate.strong.items():
            if confidence not in ("high", "medium"):
                problems.append(f"{version}: strong families are listed under {confidence!r}; only 'high' and 'medium' count")
            for fam in sorted(named - known):
                problems.append(f"{version}: {fam!r} is not one of the catalog's families")
            scenes = sorted(named & SCENE_FAMILIES)
            if scenes and not gate.scene_check:
                problems.append(f"{version}: scene families {scenes} are named without the scene check that passed them")
        for confidence, named in gate.strong_with_region.items():
            if confidence not in ("high", "medium"):
                problems.append(
                    f"{version}: region-confirmed families are listed under {confidence!r}; only 'high' and 'medium' count"
                )
            for fam, tag in sorted(named.items()):
                if fam not in known:
                    problems.append(f"{version}: {fam!r} is not one of the catalog's families")
                if not tag:
                    problems.append(f"{version}: {fam!r} names no region tag to be confirmed by")
            scenes = sorted(set(named) & SCENE_FAMILIES)
            if scenes and not gate.scene_check:
                problems.append(f"{version}: scene families {scenes} are named without the scene check that passed them")
        if not re.fullmatch(r"[0-9a-f]{64}", gate.prompt_sha256):
            problems.append(f"{version}: prompt_sha256 is not a sha256 in hex")
        if version in gate.replaces:
            problems.append(f"{version}: a version cannot replace itself")
    if STORE_MAPPING != store_mapping_version:
        problems.append(f"STORE_MAPPING is {STORE_MAPPING!r} but the build maps store labels with {store_mapping_version!r}")
    problems += runtime_problems()
    if AUDIO_KNN_WEAK > AUDIO_KNN_STRONG:
        problems.append("AUDIO_KNN_WEAK is above AUDIO_KNN_STRONG")
    return problems


def runtime_problems() -> list[str]:
    """What is wrong with the runtime settings. The tier file's loader checks them too, because they are
    read at every start and a tier file built under a sound policy says nothing about them.

    A sourced family weighs exactly 1: a song with no tier file behind it counts every family it has at 1,
    and the neutral lean a song gets for what its tiers leave uncovered would turn into a penalty above it.
    """
    problems: list[str] = []
    w = TIER_WEIGHTS
    if not (w.get(SOURCED, 0) == 1.0 and w[SOURCED] > w.get(STRONG, 0) > w.get(WEAK, 0) > 0):
        problems.append("TIER_WEIGHTS must be sourced 1.0 > strong > weak > 0")
    if not ({SOURCED, STRONG} <= set(EXCLUDE_TIERS) <= {SOURCED, STRONG, WEAK}):
        problems.append("EXCLUDE_TIERS must hold sourced and strong, and nothing but sourced, strong and weak")
    return problems


def describe() -> dict:
    """The build-time part of the policy as JSON: RULES_VERSION, STORE_SOURCED, STORE_MAPPING, every gate
    (families sorted), AUDIO_KNN_* and ARTIST_VERSIONS. Runtime settings are left out on purpose."""
    return {
        "rules_version": RULES_VERSION,
        "scene_families": sorted(SCENE_FAMILIES),
        "store_sourced": STORE_SOURCED,
        "store_mapping": STORE_MAPPING,
        "llm_gates": {
            version: {
                "prompt_sha256": gate.prompt_sha256,
                "strong": {confidence: sorted(named) for confidence, named in sorted(gate.strong.items())},
                "strong_with_region": {c: dict(sorted(named.items())) for c, named in sorted(gate.strong_with_region.items())},
                "scene_check": gate.scene_check,
                "replaces": list(gate.replaces),
                "reasoning_effort": gate.reasoning_effort,
                "temperature": gate.temperature,
            }
            for version, gate in sorted(LLM_GATES.items())
        },
        "audio_knn_versions": sorted(AUDIO_KNN_VERSIONS),
        "audio_knn_strong": AUDIO_KNN_STRONG,
        "audio_knn_weak": AUDIO_KNN_WEAK,
        "audio_knn_scenes": AUDIO_KNN_SCENES,
        "artist_versions": sorted(ARTIST_VERSIONS),
    }


def policy_hash() -> str:
    return hashlib.sha256(json.dumps(describe(), sort_keys=True).encode()).hexdigest()
