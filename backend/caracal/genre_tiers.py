"""The genre tier file: which families each song carries at each tier, and the checks that keep it honest.

scripts/build_genre_tiers.py writes three bitsets in catalog row order (sourced, strong, weak) and the
catalog reads them at startup. A tier file is only as good as its match with the catalog and the policy
it was built for, so the loader refuses one that was built for other bytes, another row count, another
family list or another policy, and the catalog then runs exactly as it would with no file at all.
Nothing here imports the catalog, so the build script and the catalog can both use it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from caracal import genre_policy

log = logging.getLogger(__name__)

TIERS_FILE = "genre_tiers.npz"
FORMAT = 1
_ARRAYS = ("sourced", "strong", "weak")


@dataclass(slots=True)
class GenreTiers:
    sourced: np.ndarray
    strong: np.ndarray
    weak: np.ndarray
    meta: dict


def catalog_fingerprint(data_dir: Path) -> str:
    """Which catalog a tier file was built for: the exact bytes of catalog.parquet and catalog_meta.json.

    A rebuild that reorders rows, adds songs, maps genres differently or changes a chart song's store
    label changes it, and tiers built for another catalog would put guesses on the wrong songs, so the
    loader refuses them. Building tiers again takes seconds, so nothing is lost by being this strict."""
    h = hashlib.sha256()
    for name in ("catalog.parquet", "catalog_meta.json"):
        with (data_dir / name).open("rb") as fh:
            for chunk in iter(lambda: fh.read(8 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def save_tiers(path: Path, sourced: np.ndarray, strong: np.ndarray, weak: np.ndarray, meta: dict) -> None:
    """Write the file next to its destination first and move it into place, so a reader never sees half of one."""
    tmp = path.with_name(path.stem + ".tmp.npz")
    with tmp.open("wb") as fh:
        np.savez(
            fh,
            sourced=np.asarray(sourced, dtype="int32"),
            strong=np.asarray(strong, dtype="int32"),
            weak=np.asarray(weak, dtype="int32"),
            meta=np.array(json.dumps(meta, ensure_ascii=False)),
        )
    os.replace(tmp, path)


def load_tiers(data_dir: Path, dataset_bits: np.ndarray, families: list[str]) -> GenreTiers | None:
    """The tier file in `data_dir`, or None when there is none or it cannot be trusted for this catalog.

    Every refusal is logged once with its reason, except a missing file, which is the normal state of a
    catalog nobody has built tiers for.
    """
    path = data_dir / TIERS_FILE
    if not path.exists():
        return None
    try:
        with np.load(path, allow_pickle=False) as npz:
            if not {*_ARRAYS, "meta"} <= set(npz.files):
                return _refuse(path, "it is missing arrays")
            arrays = {name: npz[name] for name in _ARRAYS}
            meta = json.loads(str(npz["meta"][()]))
    except Exception as exc:  # a truncated or foreign file is a file to ignore, not a reason to fail startup
        return _refuse(path, f"it could not be read ({type(exc).__name__})")
    if not isinstance(meta, dict) or meta.get("format") != FORMAT:
        return _refuse(path, "its format is not one this code reads")
    n = len(dataset_bits)
    if meta.get("rows") != n:
        return _refuse(path, f"it was built for {meta.get('rows')} rows and the catalog has {n}")
    if meta.get("families") != list(families):
        return _refuse(path, "it was built for another family list")
    if meta.get("fingerprint") != catalog_fingerprint(data_dir):
        return _refuse(path, "built for another catalog; ignoring it")
    if meta.get("policy_hash") != genre_policy.policy_hash():
        return _refuse(path, "built under another genre policy; run scripts/build_genre_tiers.py again")
    problems = genre_policy.runtime_problems()
    if problems:
        return _refuse(path, "caracal/genre_policy.py's runtime settings are out of range: " + "; ".join(problems))
    if any(a.dtype != np.dtype("int32") or a.shape != (n,) for a in arrays.values()):
        return _refuse(path, "its arrays have the wrong type or shape")
    sourced, strong, weak = arrays["sourced"], arrays["strong"], arrays["weak"]
    dataset = np.asarray(dataset_bits, dtype="int32")
    if not ((sourced & dataset) == dataset).all():
        return _refuse(path, "its sourced families leave out genres the datasets carry")
    if (strong & weak).any():
        return _refuse(path, "a family sits in two tiers at once")
    if ((strong | weak)[sourced != 0]).any():
        return _refuse(path, "it carries guesses on songs that have a sourced family")
    return GenreTiers(sourced=sourced, strong=strong, weak=weak, meta=meta)


def _refuse(path: Path, reason: str) -> None:
    log.warning("genre tiers in %s not used: %s", path, reason)
    return None
