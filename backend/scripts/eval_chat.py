"""The ask suite: does the chat understand each kind of thing a listener types?

Runs evals/asks.yaml against a running backend. Each scenario is one or more turns on a fresh
profile; the last answer is checked. Three outcomes: PASS (the expectation holds), HONEST (the system
declined and the scenario allows an honest decline: an accuracy success, not a fulfilment), FAIL.
Results are reported per kind, so control commands cannot hide theme failures behind an average.

Usage: uv run --directory backend python scripts/eval_chat.py [--base http://localhost:8010] [--kinds theme,seed]
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
import yaml
from build_catalog import store_families_for

from caracal.catalog import fold

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "evals" / "asks.yaml"
DEFAULT_ONBOARDING = ["pop", "rock"]

Spec = dict[str, Any]


def _op_matches(spec_op: str | None, op: str) -> bool:
    if spec_op is None:
        return True
    return {"lt": op in ("<", "<="), "gt": op in (">", ">="), "between": op == "between", "=": op == "="}.get(
        spec_op, spec_op == op
    )


def _value_matches(spec: Spec, value: Any) -> bool:
    if "value" in spec:
        want = spec["value"]
        return fold(str(want)) == fold(str(value)) if isinstance(want, str) else want == value
    if "value_in" in spec:
        return fold(str(value)) in {fold(str(v)) for v in spec["value_in"]}
    return True


def filter_matches(f: dict[str, Any], spec: Spec) -> bool:
    """A preference counts as understanding the request: measured on the real catalog, a soft rule
    shapes the queue exactly as a hard one does (100% of an eight-track queue satisfied `energy >=
    0.7` either way). What separates them is whether they may be given up when the pool runs dry,
    not whether the listener was heard."""
    return (
        str(f.get("feature", "")).lower() == str(spec["feature"]).lower()
        and _op_matches(spec.get("op"), str(f.get("op", "")))
        and _value_matches(spec, f.get("value"))
    )


def _track_named(item: dict[str, Any], want: str) -> bool:
    name, _, artist = want.partition("|")
    t = item["track"]
    return fold(name) in fold(t["name"]) and (not artist or fold(artist) in fold(t["primary_artist"]))


def _hidden_family(track: dict[str, Any], family: str) -> bool:
    """Whether a hard filter with genre tiers loaded could have let `track` in on `family` without showing it.

    A strong guess sits only on a song with no sourced family, which is shown with no family at all. A
    store label's family is not shown until the store's terms are checked, and it can sit on a song that
    does show families: a chart song, or one a rebuild filled from the store, whose genres are the label
    itself and whose datasets' mapping of that label lacks the family ("Arabesque" is shown as world and
    filters as turkish too).
    """
    return not track["families"] or any(family in store_families_for(g) for g in track.get("genres") or [])


def check_queue(q: dict[str, Any] | None, spec: Spec, admitted: list[str] | None = None) -> list[str]:
    """What is wrong with a queue, by the scenario's expectations.

    With genre tiers loaded, a hard genre filter also lets in songs on a family the listener is not
    shown: a strong guess, or a store label's family (_hidden_family). Given a list in `admitted`, such a
    song passes `all_family` and is recorded there instead of failing, so the count can be read beside
    the result; a song no hidden family could have let in still fails. Without a list the check is as
    strict as it always was.
    """
    if q is None:
        return ["no queue in the answer"]
    items = q["items"]
    fails: list[str] = []
    if len(items) < spec.get("min_items", 0):
        fails.append(f"{len(items)} items < {spec['min_items']}")
    if "max_items" in spec and len(items) > spec["max_items"]:
        fails.append(f"{len(items)} items > {spec['max_items']}")
    if "all_years" in spec:
        lo, hi = spec["all_years"]
        bad = [t["track"]["year"] for t in items if not (lo <= t["track"]["year"] <= hi)]
        if bad:
            fails.append(f"years outside {lo}–{hi}: {bad[:4]}")
    if "all_family" in spec:
        bad = []
        for t in items:
            families = t["track"]["families"]
            if spec["all_family"] in families:
                continue
            if admitted is not None and _hidden_family(t["track"], spec["all_family"]):
                admitted.append(t["track"]["name"])
                continue
            bad.append(t["track"]["name"])
        if bad:
            fails.append(f"not {spec['all_family']}: {bad[:3]}")
    if "all_family_any" in spec:
        want = set(spec["all_family_any"])
        bad = [t["track"]["name"] for t in items if not (want & set(t["track"]["families"]))]
        if bad:
            fails.append(f"outside {sorted(want)}: {bad[:3]}")
    if "none_family" in spec:
        bad = [t["track"]["name"] for t in items if spec["none_family"] in t["track"]["families"]]
        if bad:
            fails.append(f"{spec['none_family']} present: {bad[:3]}")
    if "none_artist" in spec:
        bad = [t["track"]["name"] for t in items if fold(spec["none_artist"]) in fold(t["track"]["primary_artist"])]
        if bad:
            fails.append(f"{spec['none_artist']} present: {bad[:3]}")
    if spec.get("all_clean"):
        bad = [t["track"]["name"] for t in items if t["track"].get("explicit")]
        if bad:
            fails.append(f"explicit: {bad[:3]}")
    if "any_of_tracks" in spec and not any(_track_named(it, w) for it in items for w in spec["any_of_tracks"]):
        fails.append("none of the expected tracks in the queue")
    if "label_contains" in spec and fold(spec["label_contains"]) not in fold(q.get("label") or ""):
        fails.append(f"label {q.get('label')!r} lacks {spec['label_contains']!r}")
    for feat, (lo, hi) in spec.get("all_features", {}).items():
        bad = [t["track"]["name"] for t in items if not (lo <= t["track"]["features"].get(feat, lo) <= hi)]
        if bad:
            fails.append(f"{feat} outside {lo}–{hi}: {bad[:3]}")
    return fails


def check(
    scenario: Spec, intent: dict[str, Any], queue: dict[str, Any] | None, admitted: list[str] | None = None
) -> tuple[str, str]:
    exp = scenario.get("expect", {})
    fails: list[str] = []
    kinds = exp.get("intent_kind")
    if kinds and intent["kind"] not in (kinds if isinstance(kinds, list) else [kinds]):
        fails.append(f"kind={intent['kind']}")
    if exp.get("not_chat") and intent["kind"] == "chat":
        fails.append("answered with chat only")
    if "action" in exp and intent.get("action") != exp["action"]:
        fails.append(f"action={intent.get('action')}")
    if "provider_not" in exp and intent["provider"].startswith(exp["provider_not"]):
        fails.append(f"provider={intent['provider']}")
    filters = intent.get("filters", [])
    for spec in exp.get("filters_include", []):
        if not any(filter_matches(f, spec) for f in filters):
            fails.append(f"missing filter {spec}")
    if exp.get("filters_any") and not any(filter_matches(f, s) for s in exp["filters_any"] for f in filters):
        fails.append(f"none of {[s['feature'] for s in exp['filters_any']]}")
    for feat in exp.get("filters_exclude", []):
        if any(str(f.get("feature")) == feat and not f.get("exclude") for f in filters):
            fails.append(f"unwanted filter {feat}")
    if "queue" in exp:
        fails += check_queue(queue, exp["queue"], admitted)
    if not fails:
        return "PASS", ""
    honest = (intent["kind"] == "chat" and not filters) or (queue is not None and (not queue["items"] or queue.get("dropped")))
    if scenario.get("decline_ok") and honest:
        return "HONEST", "; ".join(fails)
    return "FAIL", "; ".join(fails)


class Api:
    def __init__(self, base: str) -> None:
        self.c = httpx.Client(base_url=base, timeout=120.0)

    def profile(self, name: str, families: list[str]) -> str:
        pid = self.c.post("/profiles", json={"name": name[:60]}).json()["id"]
        body = {"families": families, "decades": [], "moods": [], "seed_track_ids": []}
        self.c.put(f"/profiles/{pid}/onboarding", json=body).raise_for_status()
        return pid

    def command(self, pid: str, message: str) -> dict[str, Any]:
        r = self.c.post(f"/profiles/{pid}/command", json={"message": message})
        r.raise_for_status()
        return r.json()

    def queue(self, pid: str) -> dict[str, Any]:
        r = self.c.post(f"/profiles/{pid}/queue", json={"size": 8, "exclude_ids": []})
        r.raise_for_status()
        return r.json()


def run(api: Api, scenario: Spec, admitted: list[str] | None = None) -> tuple[str, str, dict[str, Any]]:
    pid = api.profile(f"ask-{scenario['id']}", scenario.get("onboarding", DEFAULT_ONBOARDING))
    out: dict[str, Any] = {}
    for turn in scenario["turns"]:
        out = api.command(pid, turn)
    intent, queue = out["intent"], out.get("queue")
    if queue is None and "queue" in scenario.get("expect", {}) and intent["kind"] in ("recommend", "reset"):
        queue = api.queue(pid)
    status, detail = check(scenario, intent, queue, admitted)
    return status, detail, intent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8010")
    ap.add_argument("--kinds", default="", help="comma-separated kinds to run (default: all)")
    ap.add_argument("--suite", type=Path, default=SUITE)
    args = ap.parse_args()

    scenarios = yaml.safe_load(args.suite.read_text())
    if args.kinds:
        wanted = set(args.kinds.split(","))
        scenarios = [s for s in scenarios if s["kind"] in wanted]
    api = Api(args.base)
    health = api.c.get("/health").json()
    print(f"backend {args.base}  catalog={health['catalog_size']:,}  interpreter={health['interpreter']}")
    # with genre tiers on, a hard genre filter admits songs on a family they are not shown with; they are counted,
    # not failed, so a run with tiers is not comparable with one without until the suite is re-baselined
    tiers = bool(health.get("genre_tiers", False))
    if tiers:
        print("genre tiers: on (songs let in on a family they are not shown with pass all_family and are counted below)")
    print(f"scenarios: {len(scenarios)}")

    tally: dict[str, dict[str, int]] = defaultdict(lambda: {"PASS": 0, "HONEST": 0, "FAIL": 0})
    failures: list[tuple[str, str, str, str]] = []
    admitted_in: dict[str, int] = {}
    t0 = time.time()
    for s in scenarios:
        admitted: list[str] | None = [] if tiers else None
        try:
            status, detail, intent = run(api, s, admitted)
        except httpx.HTTPError as exc:
            status, detail, intent = "FAIL", f"http: {exc}", {"provider": "-", "filters": []}
        if admitted:
            admitted_in[s["id"]] = len(admitted)
        tally[s["kind"]][status] += 1
        if status != "PASS":
            fl = ", ".join(f"{f['feature']}{f.get('op', '')}{f.get('value', '')}" for f in intent.get("filters", []))
            failures.append((status, s["id"], detail, f"{intent.get('provider', '-')}: {fl or '-'}"))
        sys.stdout.write("." if status == "PASS" else "h" if status == "HONEST" else "F")
        sys.stdout.flush()
    print(f"\n{time.time() - t0:.0f}s\n")

    print("| kind | n | pass | honest | fail | pass rate |")
    print("|---|---|---|---|---|---|")
    tp = th = tf = 0
    for kind in sorted(tally, key=lambda k: -tally[k]["FAIL"]):
        t = tally[kind]
        n = sum(t.values())
        tp, th, tf = tp + t["PASS"], th + t["HONEST"], tf + t["FAIL"]
        print(f"| {kind} | {n} | {t['PASS']} | {t['HONEST']} | {t['FAIL']} | {t['PASS'] / n:.0%} |")
    n = tp + th + tf
    print(f"| **all** | {n} | {tp} | {th} | {tf} | **{tp / n:.0%}** |")
    if failures:
        print("\nnot passed:")
        for status, sid, detail, got in failures:
            print(f"  {status:<6} {sid:<12} {detail[:90]}\n         got {got[:100]}")
    if tiers:
        total = sum(admitted_in.values())
        where = ", ".join(f"{sid} ({n})" for sid, n in admitted_in.items()) or "-"
        print(f"\nadmitted by all_family on a family not shown: {total} tracks in {len(admitted_in)} scenarios: {where}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
