from sqlalchemy import select


def test_reset_leaves_active_picks_behind(app_client):
    from caracal.db import Profile, get_session

    pid = app_client.post("/profiles", json={"name": "R"}).json()["id"]
    session = next(get_session())
    p = session.get(Profile, pid)
    p.active_filters = [{"feature": "genre", "op": "=", "value": "jazz"}]
    p.active_label = "jazz"
    p.active_text = {"query": "q", "ids": [], "scores": []}
    p.active_seeds = ["t000"]
    p.active_picks = ["t100", "t101"]
    session.commit()

    out = app_client.post(f"/profiles/{pid}/command", json={"message": "surprise me"}).json()
    assert out["intent"]["kind"] == "reset"
    session.expire_all()
    p = session.get(Profile, pid)
    print("after reset -> filters:", p.active_filters, "seeds:", p.active_seeds, "picks:", p.active_picks)
    assert p.active_picks is None, "reset left the reranker's picks steering the queue"


def test_cache_hit_forgets_the_unsupported_condition(app_client, monkeypatch):
    from caracal import deps
    from caracal.interpreter.schema import Filter, Intent

    class Planner:
        name, model, system = "planner", "p-1", "prompt"
        calls = 0

        def interpret(self, text: str, context: str = "") -> Intent:
            Planner.calls += 1
            return Intent(
                kind="recommend",
                filters=[Filter(feature="genre", op="=", value="rock"), Filter(feature="mood_colour", op="=", value="blue")],
                description="",
                reply="Rock coming up.",
            )

    interpreter = deps.get_interpreter()
    monkeypatch.setattr(interpreter, "llm", Planner())
    pid = app_client.post("/profiles", json={"name": "C"}).json()["id"]
    first = app_client.post(f"/profiles/{pid}/command", json={"message": "blue rock songs"}).json()["intent"]
    second = app_client.post(f"/profiles/{pid}/command", json={"message": "blue rock songs"}).json()["intent"]
    print("llm calls:", Planner.calls)
    print("first  :", first["provider"], "|", first["reply"])
    print("second :", second["provider"], "|", second["reply"])
    assert "mood_colour" in second["reply"], "the cached answer no longer admits the condition it dropped"
