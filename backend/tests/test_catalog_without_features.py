"""caracal.catalog: a catalog without audio features, as the rebuilt one is (scripts/build_mb_catalog.py)."""

from __future__ import annotations

import json
import shutil

import numpy as np
import pytest

from caracal import catalog as catalog_mod


@pytest.fixture()
def featureless(catalog_dir, tmp_path):
    d = tmp_path / "mb"
    shutil.copytree(catalog_dir, d)
    (d / "features.npy").unlink()
    meta = json.loads((d / "catalog_meta.json").read_text())
    for key in ("similarity_features", "feature_means", "feature_stds"):
        meta.pop(key)
    (d / "catalog_meta.json").write_text(json.dumps(meta))
    return catalog_mod.Catalog(d)


def test_it_loads_and_every_similarity_is_zero(featureless, catalog):
    assert featureless.size == catalog.size and featureless.X.shape == (catalog.size, 0)
    assert featureless.vector_from_tracks(np.array([0, 1])) is None  # no taste vector without features
    assert featureless.vector_from_features({"energy": 0.9}) is None
    assert not featureless.similarity(np.zeros(0, dtype="float32")).any()


def test_a_feature_rule_matches_nothing_and_the_others_still_apply(featureless, catalog):
    assert not featureless.filter_mask([{"feature": "energy", "op": ">=", "value": 0.7}]).any()
    year = [{"feature": "year", "op": ">=", "value": 2000}]
    assert (featureless.filter_mask(year) == catalog.filter_mask(year)).all()


def test_a_clean_only_rule_cannot_empty_a_catalog_that_knows_no_explicit_flag(catalog_dir, tmp_path):
    import pandas as pd

    d = tmp_path / "unknown-explicit"
    shutil.copytree(catalog_dir, d)
    df = pd.read_parquet(d / "catalog.parquet")
    df["explicit"], df["explicit_known"] = False, False
    df.to_parquet(d / "catalog.parquet", index=False)
    cat = catalog_mod.Catalog(d)
    assert not cat.can_filter("explicit")
    assert cat.filter_mask([{"feature": "explicit", "op": "=", "value": False}]).all()
