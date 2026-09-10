def test_a_one_ended_year_range_500s(app_client, monkeypatch):
    from caracal import deps
    from caracal.interpreter.schema import Filter, Intent

    class Planner:
        name, model, system = "planner", "p-1", "prompt"

        def interpret(self, text, context=""):
            return Intent(
                kind="recommend",
                filters=[Filter(feature="year", op="between", value=[1990])],
                reply="90s coming up.",
            )

    monkeypatch.setattr(deps.get_interpreter(), "llm", Planner())
    pid = app_client.post("/profiles", json={"name": "Y"}).json()["id"]
    r = app_client.post(f"/profiles/{pid}/command", json={"message": "doksanlar"})
    print("status:", r.status_code)
    assert r.status_code == 200
