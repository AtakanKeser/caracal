from caracal.db import Profile, get_session


def _sess():
    return next(get_session())


def test_reset_keeps_the_rerank_picks(app_client, catalog):
    pid = app_client.post("/profiles", json={"name": "D"}).json()["id"]
    s = _sess()
    p = s.get(Profile, pid)
    p.active_picks = [str(catalog.ids[0]), str(catalog.ids[1])]
    p.active_seeds = [str(catalog.ids[2])]
    p.active_filters = [{"feature": "genre", "op": "=", "value": "rock"}]
    p.active_label = "rock"
    s.commit()
    r = app_client.post(f"/profiles/{pid}/command", json={"message": "reset"}).json()
    s2 = _sess()
    p2 = s2.get(Profile, pid)
    print("after reset -> filters:", p2.active_filters, "seeds:", p2.active_seeds, "picks:", p2.active_picks)
    print("reset queue ids:", [i["track"]["id"] for i in r["queue"]["items"]])

    r2 = app_client.post(f"/profiles/{pid}/queue", json={"size": 4, "exclude_ids": []}).json()
    print("later refill ids:", [i["track"]["id"] for i in r2["items"]])

    # and the DELETE /filters route
    app_client.delete(f"/profiles/{pid}/filters")
    s3 = _sess()
    p3 = s3.get(Profile, pid)
    print("after DELETE /filters -> picks:", p3.active_picks, "text:", p3.active_text, "seeds:", p3.active_seeds)
