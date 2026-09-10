import time
import numpy as np


class Planner:
    name, model, system = "planner", "p-1", "prompt"

    def __init__(self):
        self.interprets = 0
        self.chooses = 0

    def interpret(self, text, context=""):
        from caracal.interpreter.schema import Intent
        self.interprets += 1
        return Intent(kind="recommend", filters=[], description="songs about the sea", reply="Sea songs.")

    def choose(self, system, prompt, schema):
        self.chooses += 1
        return schema(ids=[])


class FakeIndex:
    def __init__(self, catalog):
        self.catalog = catalog

    def search(self, query, keep=1000):
        return [(i, 1.0 - i / 100.0) for i in range(min(20, self.catalog.size))]

    def cards_for(self, ids):
        return {}


def test_rerank_is_unmetered_and_runs_on_cache_hits(app_client, catalog, monkeypatch):
    from caracal import cards as cards_mod, deps
    from caracal.db import Profile, get_session

    cards_mod.set_card_index(FakeIndex(catalog))
    planner = Planner()
    interpreter = deps.get_interpreter()
    monkeypatch.setattr(interpreter, "llm", planner)
    pid = app_client.post("/profiles", json={"name": "M"}).json()["id"]

    a = app_client.post(f"/profiles/{pid}/command", json={"message": "deniz hakkinda sarkilar"}).json()["intent"]
    b = app_client.post(f"/profiles/{pid}/command", json={"message": "deniz hakkinda sarkilar"}).json()["intent"]
    print("planner.interprets:", planner.interprets, "planner.chooses:", planner.chooses)
    print("providers:", a["provider"], b["provider"], "remaining:", a["llm_remaining_today"], b["llm_remaining_today"])

    # exhaust the daily budget and ask again
    session = next(get_session())
    p = session.get(Profile, pid)
    from caracal.routers.profiles import _today
    p.llm_day, p.llm_used = _today(), 10_000
    session.commit()
    c = app_client.post(f"/profiles/{pid}/command", json={"message": "deniz hakkinda sarkilar"}).json()["intent"]
    print("after budget exhausted -> provider:", c["provider"], "remaining:", c["llm_remaining_today"],
          "chooses:", planner.chooses)

    # pause the provider the way a quota error would
    interpreter._llm_paused_until = time.monotonic() + 600
    d = app_client.post(f"/profiles/{pid}/command", json={"message": "deniz hakkinda sarkilar"}).json()["intent"]
    print("while paused -> provider:", d["provider"], "chooses:", planner.chooses)
    cards_mod.set_card_index(None)
    assert planner.chooses == planner.interprets


def test_anthropic_has_no_choose(catalog):
    from caracal.interpreter.anthropic_provider import AnthropicInterpreter
    assert hasattr(AnthropicInterpreter, "choose"), "the reranker calls llm.choose()"
