import numpy as np

def test_unknown_via_exclude(catalog):
    ek = catalog.explicit_known.copy(); yr = catalog.year.copy(); lang = catalog.language.copy()
    try:
        catalog.explicit_known = ek.copy(); catalog.explicit_known[:6] = False
        catalog.year = yr.copy(); catalog.year[:6] = 0
        catalog._cols["year"] = catalog.year.astype("float32")
        catalog.language = np.array([""] * catalog.size, dtype=object)

        # positive rule: unknown must NOT match  (this is guarded, and does hold)
        pos = catalog.filter_mask([{"feature": "explicit", "op": "=", "value": False}])
        print("clean (positive rule) includes unknown-flag rows:", bool(pos[:6].any()))

        # the same request expressed as an exclusion
        neg = catalog.filter_mask([{"feature": "explicit", "op": "=", "value": True, "exclude": True}])
        print("no-explicit (exclude rule) includes unknown-flag rows:", bool(neg[:6].any()), "->", int(neg[:6].sum()), "of 6")

        posy = catalog.filter_mask([{"feature": "year", "op": "between", "value": [2020, 2026]}])
        print("year 2020-2026 includes year==0 rows:", bool(posy[:6].any()))
        negy = catalog.filter_mask([{"feature": "year", "op": "between", "value": [2020, 2026], "exclude": True}])
        print("NOT 2020-2026 includes year==0 rows:", bool(negy[:6].any()), "->", int(negy[:6].sum()), "of 6")

        posl = catalog.filter_mask([{"feature": "language", "op": "=", "value": "Turkish"}])
        print("language=Turkish includes unknown-language rows:", bool(posl.any()))
        negl = catalog.filter_mask([{"feature": "language", "op": "=", "value": "Turkish", "exclude": True}])
        print("language!=Turkish includes unknown-language rows:", int(negl.sum()), "of", catalog.size)
    finally:
        catalog.explicit_known = ek; catalog.year = yr; catalog.language = lang
        catalog._cols["year"] = yr.astype("float32")
