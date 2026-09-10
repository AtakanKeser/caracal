import pytest
from caracal import deps
from caracal.interpreter.schema import Filter, Intent


def _planner(monkeypatch, intent):
    class Planner:
        name, model, system = "planner", "p-1", "prompt"
        def interpret(self, text, context=""):
            return intent.model_copy(deep=True)
    interpreter = deps.get_interpreter()
    monkeypatch.setattr(interpreter, "llm", Planner())
    return interpreter


def test_stated_genre_demoted(app_client, monkeypatch):
    _planner(monkeypatch, Intent(kind="recommend", filters=[Filter(feature="genre", op="=", value="jazz")],
                                 description="jazz songs", reply="Caz geliyor."))
    pid = app_client.post("/profiles", json={"name": "A"}).json()["id"]
    r = app_client.post(f"/profiles/{pid}/command", json={"message": "biraz caz dinleyelim"}).json()
    print("filters:", r["intent"]["filters"])
    print("reply:", r["intent"]["reply"])
    print("label:", r["queue"]["label"], "dropped:", r["queue"]["dropped"])
    print("queue families:", [t["track"]["families"] for t in r["queue"]["items"]])


def test_unsupported_lost_via_cache(app_client, monkeypatch):
    _planner(monkeypatch, Intent(kind="recommend",
                                 filters=[Filter(feature="genre", op="=", value="rock"),
                                          Filter(feature="mood_colour", op="=", value="amber")],
                                 description="rock songs", reply="Rock."))
    pid = app_client.post("/profiles", json={"name": "B"}).json()["id"]
    first = app_client.post(f"/profiles/{pid}/command", json={"message": "amber rock"}).json()
    print("1st provider:", first["intent"]["provider"], "reply:", first["intent"]["reply"])
    second = app_client.post(f"/profiles/{pid}/command", json={"message": "amber rock"}).json()
    print("2nd provider:", second["intent"]["provider"], "reply:", second["intent"]["reply"])


def test_exclude_unknown_feature_empties_the_catalog(app_client, monkeypatch):
    _planner(monkeypatch, Intent(kind="recommend", filters=[Filter(feature="genre", op="=", value="rock")],
                                 exclude=[Filter(feature="duration", op=">", value=240)],
                                 description="rock songs under four minutes", reply="Rock."))
    pid = app_client.post("/profiles", json={"name": "C"}).json()["id"]
    r = app_client.post(f"/profiles/{pid}/command", json={"message": "rock, 4 dakikadan uzun olmasin"}).json()
    print("items:", len(r["queue"]["items"]), "pool:", r["queue"]["pool_size"])
    print("reply:", r["intent"]["reply"])


def test_reset_keeps_the_rerank_picks(app_client, monkeypatch, catalog):
    from caracal.db import session_scope
    from caracal.db import Profile
    pid = app_client.post("/profiles", json={"name": "D"}).json()["id"]
    with session_scope() as s:
        p = s.get(Profile, pid)
        p.active_picks = [str(catalog.ids[0]), str(catalog.ids[1])]
        p.active_filters = [{"feature": "genre", "op": "=", "value": "rock"}]
        p.active_label = "rock"
        s.commit()
    r = app_client.post(f"/profiles/{pid}/command", json={"message": "reset"}).json()
    with session_scope() as s:
        p = s.get(Profile, pid)
        print("after reset -> active_filters:", p.active_filters, "active_picks:", p.active_picks)
    print("reset queue ids:", [i["track"]["id"] for i in r["queue"]["items"]])
