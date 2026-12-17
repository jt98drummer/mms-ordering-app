"""Sales tax for the vendors that don't quote it: Printify and Gelato.

Both add sales tax only once an order exists, so the cart used to show their orders
without it and the receipt came out higher (Jayce's $130.97 cart, 2026-12-16, would
have billed about $139). Printful DOES work out sales tax for any address before an
order, and sales tax goes by the ship-to address, so its figures give the rate:

    rates(ship) -> {"goods": 0.07, "clothing": 0.07, "shipping": False}   or None

from three read-only Printful cost estimates (nothing is ordered):
  - 100 can coolers -> the rate
  - ONE can cooler  -> whether shipping is taxed there (it is most of that bill)
  - 40 tees         -> the clothing rate (Minnesota, for one, doesn't tax clothing)

Checked against real bills. Des Moines: Printify $2.50 on $35.74 of items (items only, Iowa
doesn't tax shipping); Gelato $0.77 on $4.93 of printing + $5.98 shipping (it taxes BOTH,
each rounded). Bloomington MN: Printify $0.78 on a $29.30 polo (clothing: no tax there), a
$6.40 mug and $13.08 shipping. Only the mug's SHARE of the shipping is taxed (we say $0.79).

It is an ESTIMATE and is labelled as one. Once the vendors bill, app._settle_actual swaps
it for their own figure on the order and its receipt. When Printful can't answer there is
no estimate (None), the cart says the tax is still to come, and the order goes ahead.
"""
import json, os, threading, time
from concurrent.futures import ThreadPoolExecutor

import config, printful

KEEP = 7 * 24 * 3600                      # ask for a ZIP's rate again after a week
RETRY = 120                               # after a failure, don't ask again for two minutes
COOLER, TEE = 19462, 4111                 # Printful variants: can cooler, Bella+Canvas 3001 tee
PROBES = {"goods": (COOLER, 100), "one": (COOLER, 1), "clothing": (TEE, 40)}
_mem, _lock = {}, threading.Lock()


def _file():
    return os.path.join(config.DATA_DIR, "tax_rates.json")


def _load():
    try:
        with open(_file(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(key, entry):
    """Keep a ZIP's rate for the other workers and after a restart. Losing it is harmless."""
    try:
        d = _load()
        d[key] = entry
        tmp = "%s.%d.%d.tmp" % (_file(), os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, _file())
    except OSError:
        pass


def _probe(variant, qty, rcpt):
    """(taxable items, shipping, tax) in dollars for one estimate, or None."""
    url = config.PUBLIC_BASE_URL + "/asset/print/mms_red_black.png"
    st, res = printful.estimate_costs([{"variant_id": variant, "quantity": qty, "files": [{"url": url}]}], rcpt)
    k = ((res or {}).get("result") or {}).get("costs") if st == 200 and isinstance(res, dict) else None
    try:
        ship, tax, total = float(k["shipping"]), float(k["tax"]), float(k["total"])
    except (TypeError, KeyError, ValueError):
        return None
    return (total - ship - tax, ship, tax)                 # total less both = items after volume discount


def _work_out(rcpt):
    with ThreadPoolExecutor(max_workers=3) as ex:
        jobs = {k: ex.submit(_probe, v, n, rcpt) for k, (v, n) in PROBES.items()}
        got = {k: j.result() for k, j in jobs.items()}
    if not all(got.values()):
        return None
    (gi, gs, gt), (oi, os_, ot), (ci, cs, ct) = got["goods"], got["one"], got["clothing"]
    if min(gi, oi, ci) <= 0:
        return None
    # Is shipping taxed? Whichever answer explains the single cooler's tax better.
    rate = lambda taxed: gt / (gi + (gs if taxed else 0))
    miss = lambda taxed: abs(rate(taxed) * (oi + (os_ if taxed else 0)) - ot)
    taxed = miss(True) < miss(False)
    goods, clothing = rate(taxed), ct / (ci + (cs if taxed else 0))
    if abs(goods - clothing) < 0.0005:
        goods = clothing                                    # same rate: the tees measure it finer
    if not 0 <= goods < 0.2 or not 0 <= clothing < 0.2:     # no US rate is near 20%: don't trust it
        return None
    return {"goods": round(goods, 4), "clothing": round(clothing, 4), "shipping": bool(taxed and goods)}


def rates(ship):
    """The sales tax at this ship-to address, or None when it can't be worked out."""
    if config.PRINTFUL_MODE == "dry" or not config.PRINTFUL_API_KEY:
        return None
    state, zip5 = (ship.get("state") or "").strip().upper(), (ship.get("postCode") or "").strip()[:5]
    if (ship.get("country") or "US").upper() != "US" or len(state) != 2 or not zip5.isdigit():
        return None
    key, now = "%s %s" % (state, zip5), time.time()
    hit = _mem.get(key) or _load().get(key)
    try:
        if hit and now - hit["at"] < (KEEP if hit["rates"] else RETRY):
            _mem[key] = hit
            return hit["rates"]
    except (TypeError, KeyError):
        pass
    try:
        # the rate needs the city and ZIP only, so the street stays out of it
        r = _work_out({"address1": "1 Main St", "city": ship.get("city", ""),
                       "state_code": state, "zip": zip5, "country_code": "US"})
    except Exception:
        r = None
    entry = {"rates": r, "at": now}
    with _lock:
        _mem[key] = entry
        if r:
            _save(key, entry)
    return r


def _cents(x):
    return int(round(x * 100 + 1e-6))


def printify_tax(ship, goods, clothing, shipping):
    """Estimated tax (cents) on a Printify order. goods / clothing / shipping in dollars.
    Where the state taxes shipping, each item's share of it (by price) is taxed like the item."""
    r = rates(ship)
    if r is None:
        return None
    t = goods * r["goods"] + clothing * r["clothing"]
    if r["shipping"] and goods + clothing > 0:
        t += shipping * t / (goods + clothing)
    return _cents(t)


def gelato_tax(ship, items, shipping):
    """Estimated tax (cents) on a Gelato order: printing and shipping, each rounded."""
    r = rates(ship)
    return None if r is None else _cents(items * r["goods"]) + _cents(shipping * r["goods"])
