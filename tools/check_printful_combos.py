"""Ask Printful whether it would accept an order for every published Printful item:
every size, and every colour x logo the store offers, built exactly as a real order
(`app._printful_parts`: variant, print file, placement, position, threads).

    python tools/check_printful_combos.py

Uses Printful's cost ESTIMATE (POST /orders/estimate-costs): nothing is ordered or
charged. Needs PRINTFUL_API_KEY (.env), and PUBLIC_BASE_URL pointing at a deployed
copy of the app, because Printful downloads the print files from it.
Prints each refused combination; exit code 1 if any were refused.

Run it after adding a Printful product, changing a print spec (`gen_products.py
printspec`) or a logo. (2026-12-07 it found the Can Cooler's Regular size and the
Embroidered Patches refused: either would have failed at checkout.)
"""
import os, sys, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import app, printful, branding                                       # noqa: E402

RCPT = {"name": "MMS", "address1": "1501 42nd St", "city": "West Des Moines", "state_code": "IA",
        "country_code": "US", "zip": "50266"}


def combos(it):
    """Every size (first colour that comes in it), plus every colour x logo option."""
    cols = it.get("colors") or [""]
    sizes = it.get("sizes") or [""]
    by_col = it.get("sizes_by_color") or {}
    out = set()
    for s in sizes:
        c = next((c for c in cols if not by_col.get(c) or s in by_col[c]), cols[0])
        out.add((c, s, (branding.item_logo_options(it, c) or [None])[0]))
    for c in cols:
        s = (by_col.get(c) or sizes)[0]
        for lk in branding.item_logo_options(it, c) or [None]:
            out.add((c, s, lk))
    return sorted(out, key=str)


def check(it, c, s, lk):
    """None if Printful accepts it, else the reason."""
    items, _ = app._printful_parts({"_ship": {}}, [{"id": it["id"], "color": c, "size": s, "qty": 1, "logo": lk}])
    if not items:
        return "no Printful variant for this colour/size"
    for attempt in range(3):
        st, res = printful.estimate_costs(items, RCPT)
        if st != 429:
            break
        time.sleep(30)                                               # rate limited: wait it out
    err = res.get("error") if isinstance(res, dict) else res
    return None if st == 200 and not err else "%s %s" % (st, str(err)[:160])


def main():
    bad, n = [], 0
    for it in app.SWAG:
        if it.get("fulfillment") != "printful" or not it.get("published"):
            continue
        cs = combos(it)
        for c, s, lk in cs:
            n += 1
            try:
                why = check(it, c, s, lk)
            except Exception as e:                                   # report, keep going
                why = "error: %s" % str(e)[:160]
            if why:
                bad.append((it["id"], c, s, lk, why))
            time.sleep(0.55)                                         # stay under Printful's rate limit
        print("%-6s %-40s %d combinations" % (it["id"], it["name"][:40], len(cs)), flush=True)
    print("\nchecked %d combinations; %d refused" % (n, len(bad)))
    for b in bad:
        print("REFUSED", *b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
