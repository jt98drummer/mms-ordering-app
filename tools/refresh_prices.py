"""Re-price every published swag item from the vendors, so the store, the budget and the
receipts show what MMS will actually be charged. Run before launch and whenever a vendor
changes its prices:

    python tools/refresh_prices.py           show what would change (writes nothing)
    python tools/refresh_prices.py --write   update swag_catalog.json

Needs PRINTFUL_API_KEY and PRINTIFY_API_KEY (.env). Reads only: no product or order is
created or changed at either vendor.

  Printful items  price / price_by_size from Printful's catalog, shipping (first unit +
                  each extra unit) from a live US rate quote (gen_products.build_costs).
                  Then a CHECK: Printful's own order-cost estimate for one unit with our
                  real print file. If it charges more for the item than the catalog price
                  (a placement or decoration fee), that difference is added to every size.
                  One-time fees (embroidery digitization) and sales tax are reported:
                  they're per order, not per item, so they stay out of the item price.
  Printify items  price / price_by_size from the cost Printify charges for each variant
                  of OUR product (what an order is billed), shipping from Printify's live
                  quote for 1 and 3 units. NOT its catalog's shipping profiles: they leave
                  out a fee it adds to every order ($0.40, found 2026-12-17).
Cards and documents are not here: Gelato prices them live at checkout.
"""
import json, os, sys, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import config, printful, printify, branding                         # noqa: E402
import gen_products                                                  # noqa: E402
from gen_printify import SIZE_ORDER, size_key                        # noqa: E402

CATALOG = os.path.join(HERE, "swag_catalog.json")
RCPT = {"name": "MMS", "address1": "1501 42nd St", "city": "West Des Moines", "state_code": "IA",
        "country_code": "US", "zip": "50266"}
FIELDS = ("price", "price_by_size", "ship_first", "ship_addl")


def snap(it):
    return {k: it.get(k) for k in FIELDS}


def printful_check(it):
    """Printful's estimate for ONE unit of the base size, with our real print file and
    thread options. Returns (item cost, one-time fees, note)."""
    import app                                                     # the exact order shape we send
    size = min(it.get("price_by_size") or {}, key=lambda s: it["price_by_size"][s], default=None) \
        or (it.get("sizes") or [None])[0]
    line = {"id": it["id"], "color": (it.get("colors") or [""])[0], "size": size or "", "qty": 1,
            "logo": (branding.item_logo_options(it, (it.get("colors") or [""])[0]) or [None])[0]}
    items, rcpt = app._printful_parts({"_ship": {}, "oid": "PRICE-CHECK"}, [line])
    if not items:
        return None, None, "could not build the order line"
    for _try in range(4):
        st, res = printful.estimate_costs(items, RCPT)
        if st != 429:
            break
        time.sleep(62)                          # Printful's limit is per minute: wait it out
    costs = ((res or {}).get("result") or {}).get("costs") if isinstance(res, dict) else None
    if not costs:
        return None, None, "estimate failed (%s): %s" % (st, str(res)[:160])
    sub = round(float(costs.get("subtotal") or 0) - float(costs.get("discount") or 0), 2)
    once = round(sum(float(costs.get(k) or 0) for k in ("digitization", "additional_fee", "fulfillment_fee")), 2)
    return sub, once, "tax $%s on one unit" % costs.get("tax")


def refresh_printful(items):
    gen_products.build_costs(items)                 # catalog prices + live shipping, in place
    for it in items:
        if it.get("fulfillment") != "printful" or not it.get("published"):
            continue
        sub, once, note = printful_check(it)
        if sub is None:
            print("  CHECK %-6s %s" % (it["id"], note))
            continue
        extra = round(sub - it["price"], 2)
        if extra > 0.004:
            it["price"] = round(it["price"] + extra, 2)
            if it.get("price_by_size"):
                it["price_by_size"] = {s: round(p + extra, 2) for s, p in it["price_by_size"].items()}
        print("  CHECK %-6s Printful charges $%.2f for one item (catalog $%.2f)%s%s; %s" % (
            it["id"], sub, sub - max(extra, 0), (" -> +$%.2f added to every size" % extra) if extra > 0.004 else "",
            (", plus $%.2f once per order (digitization / fees)" % once) if once else "", note))


def printify_shipping(pz):
    """((first unit, each extra unit), note) from Printify's live Standard quotes, checked
    on the first and last variant (they could ship at different rates)."""
    to = {"name": "MMS", "address": RCPT["address1"], "city": RCPT["city"], "state": RCPT["state_code"],
          "postCode": RCPT["zip"], "country": "US"}
    vids, got = list((pz.get("variants") or {}).values()), []
    for vid in dict.fromkeys([vids[0], vids[-1]]):
        q = []
        for n in (1, 3):
            rates, why = printify.shipping_rates(
                [{"product_id": pz["product_id"], "variant_id": vid, "quantity": n}], to)
            if not rates:
                return None, "no live quote, left as it was (%s)" % why
            q.append(rates["standard"])
        got.append((q[0], round((q[1] - q[0]) / 2, 2)))
    return max(got), ("differs by size / color: %s" % got if len(set(got)) > 1 else "")


def refresh_printify(items):
    for it in items:
        if it.get("fulfillment") != "printify" or not it.get("published"):
            continue
        pz = it.get("printify") or {}
        st, prod = printify.get_product(pz.get("product_id"))
        if st != 200 or not isinstance(prod, dict):
            print("  %-7s could not read the Printify product (%s)" % (it["id"], st))
            continue
        ours = set((pz.get("variants") or {}).values())
        cost = {}
        for v in prod.get("variants", []):
            if v.get("id") in ours and v.get("is_enabled"):
                size = next((k.split("|", 1)[1] for k, vid in pz["variants"].items() if vid == v["id"]), None)
                if size:
                    cost[size] = max(cost.get(size, 0), v["cost"] / 100.0)
        if not cost:
            print("  %-7s no enabled variants found" % it["id"])
            continue
        sizes = [s for s in (it.get("sizes") or sorted(cost, key=size_key)) if s in cost]
        reg = [cost[s] for s in sizes if size_key(s) <= SIZE_ORDER.index("XL")]
        it["price"] = round(min(reg or cost.values()), 2)
        was = it.get("price_by_size") or {}           # a sold-out size keeps its last price
        it["price_by_size"] = {s: round(cost.get(s, was.get(s)), 2)
                               for s in (it.get("sizes") or sizes) if s in cost or s in was}
        ship, why = printify_shipping(pz)
        if ship:
            it["ship_first"], it["ship_addl"] = ship
        if why:
            print("  %-7s SHIPPING: %s" % (it["id"], why))
        print("  %-7s $%.2f  sizes %s  ship $%s/+$%s" % (it["id"], it["price"], it["price_by_size"],
                                                        it.get("ship_first"), it.get("ship_addl")))


def main(write):
    if not (config.PRINTFUL_API_KEY and config.PRINTIFY_API_KEY):
        sys.exit("PRINTFUL_API_KEY and PRINTIFY_API_KEY must both be set (.env)")
    items = json.load(open(CATALOG, encoding="utf-8"))
    before = {it["id"]: snap(it) for it in items}
    kept = {it["id"]: {k: it[k] for k in FIELDS if k in it} for it in items}
    print("== Printful ==")
    refresh_printful(items)
    print("== Printify ==")
    refresh_printify(items)
    print("\n== Changes (published items) ==")
    n = 0
    for it in items:
        if not it.get("published"):
            continue
        b, a = before[it["id"]], snap(it)
        if a != b:
            n += 1
            print("  %-7s %-42s price $%s -> $%s   ship $%s/+$%s -> $%s/+$%s%s" % (
                it["id"], it["name"][:42], b["price"], a["price"], b["ship_first"], b["ship_addl"],
                a["ship_first"], a["ship_addl"],
                "   (size prices changed)" if (a["price_by_size"] or {}) != (b["price_by_size"] or {}) else ""))
    print("  %d of %d published items changed" % (n, sum(1 for i in items if i.get("published"))))
    # Unpublished items keep their old numbers: build_costs touches every Printful item.
    for it in items:
        if not it.get("published"):
            for k in FIELDS:
                if k in kept[it["id"]]:
                    it[k] = kept[it["id"]][k]
                else:
                    it.pop(k, None)
    if write:
        with open(CATALOG, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
        print("wrote swag_catalog.json")
    else:
        print("(nothing written: run with --write to save)")


if __name__ == "__main__":
    main("--write" in sys.argv)
