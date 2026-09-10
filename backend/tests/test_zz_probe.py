import numpy as np, pytest
from caracal.interpreter import Interpreter, _sanitise
from caracal.interpreter.schema import Intent, Filter
from caracal.routers.command import mark_inferred
from caracal.recommender import _relax, HARD_FEATURES

def test_probe(catalog):
    interp = Interpreter(families=catalog.families)
    for msg, model_genre in [
        ("biraz caz dinleyelim", "jazz"),
        ("klasik muzik ac", "classical"),
        ("elektronik muzik ac", "electronic"),
        ("play some drum and bass", "electronic"),
        ("bana turkce pop ac", "turkish"),
        ("play some rock", "rock"),
    ]:
        filters = [{"feature": "genre", "op": "=", "value": model_genre}]
        mark_inferred(interp, msg, filters)
        print(f"{msg!r:35} -> genre={model_genre!r} soft={filters[0]['soft']}  named={interp.rules._find_genres(msg)}")

    # unsupported lost in the cache dump
    i = _sanitise(Intent(kind="recommend", filters=[Filter(feature="mood", op="=", value="wistful")]))
    print("unsupported after sanitise:", i.unsupported)
    dumped = i.model_dump(mode="json")
    print("unsupported in dump:", "unsupported" in dumped, dumped.get("unsupported"))
    print("unsupported after reload:", Intent.model_validate(dumped).unsupported)

    # exclude with an unknown feature
    n = catalog.size
    m = catalog.filter_mask([{"feature": "duration", "op": ">", "value": 240, "exclude": True}])
    print("exclude unknown-feature pool:", int(m.sum()), "of", n)
    m2 = catalog.filter_mask([{"feature": "genre", "op": "=", "value": "rock"},
                              {"feature": "theme", "op": "=", "value": "breakup", "exclude": True}])
    print("rock + exclude theme:", int(m2.sum()))

    # bad numeric value on a hard rule
    m3 = catalog.filter_mask([{"feature": "year", "op": "=", "value": "nineties"}])
    print("year='nineties' pool:", int(m3.sum()), "of", n)
    m4 = catalog.filter_mask([{"feature": "year", "op": "between", "value": [1990]}])
    print("year between [1990] pool:", int(m4.sum()))

    # soft-marked hard rule gets dropped by _relax and never narrows the pool
    ok = np.ones(n, dtype=bool)
    fs = [{"feature": "genre", "op": "=", "value": "jazz", "soft": True}]
    mask, applied, dropped = _relax(catalog, fs, ok, ok, min_pool=8)
    print("soft genre pool:", int(mask.sum()), "dropped:", dropped)
