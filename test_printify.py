"""Printify apparel guarantees — run after ANY change to the Printify catalog,
gen_printify.py, printify.py or swag fulfillment.

    DATA_DIR=/tmp/pz MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_printify.py

Offline: Printify's API is replaced by a fake that records every call.

Locks in:
  * every published Printify item is complete: a variant for every colour x size,
    a cost for every size, one readable MMS logo per colour, a preview per colour
  * an order references the item's own product + the exact variant, so Printify
    prints what its mockup (our preview) shows
  * test mode (draft) creates the order and CANCELS it; live releases it to
    production; dry makes no call
  * Printify goes first and only on hold: if another vendor in the cart rejects
    its part, the held Printify order is cancelled
  * failures are never silent (ops alerted) and never reported as placed
"""
import os, sys, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAIL_MODE", "off")
os.environ.setdefault("GELATO_MODE", "dry")
os.environ.setdefault("PRINTFUL_MODE", "dry")

import app, branding, budget, config, gelato, printful, printify     # noqa: E402
# Offline: a test never asks a vendor for shipping speeds or production times (each test
# that needs them puts its own stand-in in place).
import printful as _pf_offline, printify as _py_offline              # noqa: E402
_pf_offline.shipping_rates = lambda items, rcpt: (0, {"error": "offline test"})
_py_offline.production_days = lambda bp, pp, fallback=None: fallback

c = app.app.test_client()
FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + label + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILS.append(label)


PZ = [s for s in app.SWAG if s.get("fulfillment") == "printify" and s.get("published")]

# =====================================================================
print("\n=== EVERY PRINTIFY ITEM IS COMPLETE ===")
check("the 15 launch picks and the drinkware (2026-12-16) are published", sorted(s["id"] for s in PZ),
      sorted(["mm1014", "mm1020", "cs418", "mm1015", "s608", "lw960", "j763", "csv40", "csf630",
              "st850", "j325", "mm7200", "csf635", "cs620", "aa9410", "ev20", "ev21", "ev22"]))
problems = []
for s in PZ:
    spec, v = s["printify"], s["printify"].get("variants", {})
    if not spec.get("product_id"):
        problems.append((s["id"], "no product"))
    if len(v) > 100:
        problems.append((s["id"], "over Printify's 100-variant cap"))
    for col in s["colors"]:
        offered = s.get("sizes_by_color", {}).get(col) or []
        if not offered:
            problems.append((s["id"], "no size in stock", col))
        for size in offered:
            if "%s|%s" % (col, size) not in v:
                problems.append((s["id"], "missing variant", col, size))
        lk = s.get("fixed_logo", {}).get(col)
        if not lk:
            problems.append((s["id"], "no logo", col))
            continue
        # standard edition: stitched items carry the script-only mark (the full logo's tagline
        # is too fine to stitch). 75th edition: the anniversary logo is one design everywhere.
        if branding.EDITION == "standard" and s["decoration"] == "embroidery" and lk not in ("icon_red", "icon_white"):
            problems.append((s["id"], "embroidery must use the script-only mark", col, lk))
        if lk not in branding.EDITIONS[branding.EDITION]:
            problems.append((s["id"], "logo from another edition", col, lk))
        if branding.logo_contrast(col, lk, branding.item_print_hex(s, col)) < branding.min_contrast(lk):
            problems.append((s["id"], "logo won't read", col, lk))
        if not (s.get("img_variants", {}).get(col) or {}).get(lk):
            problems.append((s["id"], "no preview", col))
        elif not os.path.exists(os.path.join(config.BASE_DIR, s["img_variants"][col][lk].lstrip("/").replace("asset/", "assets/", 1))):
            problems.append((s["id"], "preview file missing", col))
    if set(s["price_by_size"]) != set(s["sizes"]):
        problems.append((s["id"], "cost missing for a size"))
    if not os.path.exists(os.path.join(config.BASE_DIR, s["image"].lstrip("/").replace("asset/", "assets/", 1))):
        problems.append((s["id"], "hero image missing"))
    if s.get("ship_first", 0) <= 0:
        problems.append((s["id"], "no shipping cost"))
check("variants, costs, logos, previews all present and readable", problems, [])
check("the storefront offers ONE logo per colour (the one Printify prints)",
      all(len(opts) == 1 for s in PZ for opts in s["logo_by_color"].values()), True)
check("Printful items never get the Printify-only white mark in their picker",
      any("icon_white" in opts for x in app.SWAG if x.get("fulfillment") == "printful"
          for opts in x["logo_by_color"].values()), False)
check("a mug's logo is printed on its WHITE outside, whatever colour the mug is called",
      [branding.item_print_hex(app.SWAG_BY_ID["ev22"], c_) for c_ in app.SWAG_BY_ID["ev22"]["colors"]], ["#ffffff"] * 3)
check("...and on both sides, so it faces whoever holds it and whoever sits across",
      [s_[0] for s_ in app.SWAG_BY_ID["ev22"]["printify"]["layout"]], [0.2, 0.8])
check("drinkware is one price per size: no colour that costs more is sold at the lower price",
      [(s_["id"], len(s_["sizes"])) for s_ in PZ if s_["category"] == "Drinkware"], [("ev20", 1), ("ev21", 1), ("ev22", 1)])
check("the pricier drinkware is sold next to the cheaper: a range of prices (Jayce, 2026-12-17)",
      [i for i in ("ev4", "ev5", "ev6", "ev15", "ev17", "ev18", "ev19", "ev20", "ev21", "ev22")
       if not app.SWAG_BY_ID[i].get("published")], [])
check("replaced Printful apparel is unpublished",
      [i for i in ("ap1", "ap2", "ap8", "ap9", "ap12", "ap13", "ap14", "ap15", "ap17", "ap18", "ap19", "ap20")
       if app.SWAG_BY_ID[i].get("published")], [])

# =====================================================================
# Fake Printify: records every call, answers per scenario.
CALLS = []
REPLY = {}


def _fake_req(method, path, payload=None, timeout=60):
    CALLS.append((method, path, payload))
    if path.endswith("/orders/shipping.json"):
        return 200, {"standard": 579, "express": 1439, "priority": 1439}
    for frag, resp in REPLY.items():
        if frag in path:
            return resp() if callable(resp) else resp
    if path.endswith("/orders.json") and method == "POST":
        return 200, {"id": "pz-order-1"}
    return 200, {}


printify._req = _fake_req
printify.POLL_SECONDS = 0
app._run_later = lambda fn: fn()          # background retries run inline in tests
app.PRINTIFY_LATER_TRIES, app.PRINTIFY_LATER_PAUSE = 1, 0
STATUS = {"seq": []}                      # statuses Printify reports for the order, in turn


def _status():
    st = STATUS["seq"].pop(0) if STATUS["seq"] else "on-hold"
    if st == "cost-calculation":                    # Printify knows no totals yet
        return 200, {"status": st}
    # Once calculated, Printify's record carries its bill (a live receipt waits for it).
    return 200, {"status": st, "total_price": 3096, "total_shipping": 579, "total_tax": 0,
                 "sent_to_production_at": "2026-12-17 21:28:54+00:00"}


REPLY["/orders/pz-order-1.json"] = _status
config.PRINTIFY_API_KEY = "test-key"
config.PRINTIFY_SHOP_ID = "999"
ALERTS = []
app._alert_ops = lambda o, what, detail, placed=False: ALERTS.append((what, placed))
app.graph.send_mail = lambda *a, **k: (True, "sent")
gelato.create_order = lambda payload: (201, {"id": "gel-1"})
gelato.quote = lambda *a, **k: (0, {"mode": "dry"})
printful.resolve_variant = lambda *a: 4012
PF = {"reply": (0, {"mode": "dry"}), "calls": 0}


def _pf_create(items, rcpt, external_id=None):
    PF["calls"] += 1
    return PF["reply"]


printful.create_order = _pf_create
# Printful's own price for the swag (asked before ordering, see app._swag_quote)
printful.estimate_costs = lambda items, rcpt: (200, {"result": {"costs": {"subtotal": "3.49", "shipping": "4.69",
    "digitization": "0", "tax": "0", "vat": "0", "total": "8.18", "currency": "USD"}}})
config.PRINTFUL_ENABLED = True

SHIP = {"firstName": "J", "lastName": "T", "addressLine1": "1501 42nd St", "addressLine2": "Suite 200",
        "city": "West Des Moines", "state": "IA", "postCode": "50266", "country": "US",
        "email": "j@x.com", "phone": "5155551234"}
CTX = {"purpose": "Sales \u2013 Customer visit / gift", "recipient": "", "justification": "why"}
POLO = {"type": "swag", "id": "mm1014", "color": "Night Navy", "size": "2XL", "qty": 2,
        "logo": app.SWAG_BY_ID["mm1014"]["fixed_logo"]["Night Navy"]}
STICKER = {"type": "swag", "id": "ev1", "color": app.SWAG_BY_ID["ev1"]["colors"][0],
           "size": (app.SWAG_BY_ID["ev1"].get("sizes") or [""])[0], "qty": 1,
           "logo": branding.item_logo_options(app.SWAG_BY_ID["ev1"], app.SWAG_BY_ID["ev1"]["colors"][0])[0]}


def as_user(email, role):
    with c.session_transaction() as s:
        s["user"] = {"name": "Pat", "email": email, "initials": "P", "role": role, "manager_email": "mgr@mms.com"}


def co(items):
    r = c.post("/api/checkout", json={"items": items, "context": CTX, "payment": "company", "ship": SHIP})
    return r.status_code, r.get_json() or {}


def calls(kind):
    return [x for x in CALLS if kind in x[1]]


# =====================================================================
print("\n=== THE ORDER IS EXACTLY THE PREVIEWED PRODUCT ===")
as_user("boss@mms.com", "manager")
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "live"
CALLS.clear()
st, j = co([POLO])
o = calls("/orders.json")
body = o[0][2] if o else {}
li = (body.get("line_items") or [{}])[0]
spec = app.SWAG_BY_ID["mm1014"]["printify"]
check("order placed", [x["status"] for x in j.get("orders", [])], ["placed"])
check("line item = the catalog's product + the Night Navy / 2XL variant, qty 2",
      (li.get("product_id"), li.get("variant_id"), li.get("quantity")),
      (spec["product_id"], spec["variants"]["Night Navy|2XL"], 2))
check("external_id is our order id", body.get("external_id"), (j.get("order_ids") or [None])[0])
a = body.get("address_to", {})
check("address mapped (suite, state, zip, country)",
      (a.get("address2"), a.get("region"), a.get("zip"), a.get("country")), ("Suite 200", "IA", "50266", "US"))
check("standard shipping", body.get("shipping_method"), 1)
check("posted to the configured shop", o[0][1] if o else None, "/shops/999/orders.json")
check("live: released to production, never cancelled",
      (len(calls("send_to_production")), len(calls("/cancel.json"))), (1, 0))
rec = json.load(open(os.path.join(config.PENDING_DIR, "..", "orders.csv"))) if False else None

print("\n=== TEST MODE CREATES AND CANCELS; DRY MAKES NO CALL ===")
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "draft"
CALLS.clear()
st, j = co([POLO])
check("draft: order created (Printify proved it accepts it) ...", len(calls("/orders.json")), 1)
check("... and cancelled at once, never sent to production",
      (len(calls("/cancel.json")), len(calls("send_to_production"))), (1, 0))
check("... and the shopper sees it placed (test mode)", [x["status"] for x in j.get("orders", [])], ["placed"])
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "dry"
CALLS.clear()
st, j = co([POLO])
check("dry: no Printify call at all", CALLS, [])

print("\n=== FAILURES ARE NEVER SILENT AND NEVER 'PLACED' ===")
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "live"
as_user("fse@mms.com", "fse")
budget._save({})
REPLY["/orders.json"] = (400, {"error": "variant out of stock"})
CALLS.clear(); ALERTS.clear(); PF["calls"] = 0
st, j = co([POLO, STICKER])
REPLY.pop("/orders.json")
check("Printify rejects -> nothing placed, Printful never called, ops alerted",
      (st, PF["calls"], len(ALERTS)), (502, 0, 1))
check("... and the FSE budget is given back", budget.spent("fse@mms.com"), 0.0)

PF["reply"] = (400, {"error": "Printful says no"})
CALLS.clear(); ALERTS.clear()
st, j = co([POLO, STICKER])
PF["reply"] = (0, {"mode": "dry"})
check("Printful rejects AFTER Printify held its part -> the held Printify order is cancelled",
      (st, len(calls("/cancel.json")), len(calls("send_to_production"))), (502, 1, 0))

REPLY["send_to_production"] = (500, {"error": "try later"})
CALLS.clear(); ALERTS.clear()
st, j = co([POLO])
REPLY.pop("send_to_production")
check("live release keeps failing -> order stays placed (Printify has it) and ops is told to release it",
      ([x["status"] for x in j.get("orders", [])], len(calls("send_to_production")),
       [p for _, p in ALERTS], "NOT sent to production" in (ALERTS[0][0] if ALERTS else "")),
      (["placed"], 4, [True], True))

config.PRINTIFY_MODE = config.PRINTFUL_MODE = "draft"
REPLY["/cancel.json"] = (500, {"error": "cancel failed"})
CALLS.clear(); ALERTS.clear()
st, j = co([POLO])
REPLY.pop("/cancel.json")
check("test-mode cancel keeps failing -> ops told to cancel by hand NOW",
      (len(calls("/cancel.json")), "cancel Printify order" in (ALERTS[0][0] if ALERTS else "")), (4, True))

import glob as _glob
todos = _glob.glob(os.path.join(config.PENDING_DIR, "printify-*.todo"))
check("a cancel that keeps failing is written down, so a later sweep can finish it", len(todos) >= 1, True)
for _p in todos:                                         # pretend the server restarted 20 minutes later
    _d = json.load(open(_p)); _d["created"] -= 20 * 60; json.dump(_d, open(_p, "w"))
CALLS.clear(); ALERTS.clear()
app._printify_sweep()
check("...the health-check sweep finishes it and clears the note (no second alert)",
      (len(calls("/cancel.json")) >= 1, _glob.glob(os.path.join(config.PENDING_DIR, "printify-*.todo")), ALERTS),
      (True, [], []))

# The real behaviour found with the first live test order: Printify won't cancel or
# release while it is still calculating costs. The app waits that out.
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "draft"
as_user("boss2@mms.com", "manager")       # places immediately: no budget or approval in the way
STATUS["seq"] = ["cost-calculation", "cost-calculation", "on-hold"]
CALLS.clear(); ALERTS.clear()
st, j = co([POLO])
order_gets = [x for x in CALLS if x[0] == "GET" and "pz-order-1" in x[1]]
check("waits through 'cost-calculation', then cancels once - no alert",
      (len(order_gets) >= 3, len(calls("/cancel.json")), ALERTS), (True, 1, []))
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "live"
STATUS["seq"] = ["cost-calculation", "on-hold"]
CALLS.clear(); ALERTS.clear()
st, j = co([POLO])
check("live: waits through 'cost-calculation', then releases once - no alert",
      (len(calls("send_to_production")), ALERTS), (1, []))

_rv = printful.resolve_variant
printful.resolve_variant = lambda *a: None               # e.g. Printful discontinued the product
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "draft"
as_user("boss3@mms.com", "manager")
CALLS.clear(); ALERTS.clear(); PF["calls"] = 0
st, j = co([POLO, STICKER])
printful.resolve_variant = _rv
check("a Printful item the vendor can't match is refused BEFORE anything is ordered (never silently dropped); ops told",
      (st, PF["calls"], len(ALERTS), len(calls("/orders.json"))), (502, 0, 1, 0))

print("\n=== MONEY: PRICED FROM THE CATALOG, PER SIZE ===")
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "dry"
as_user("fse2@mms.com", "fse")
budget._save({})
st, j = co([dict(POLO, price=0.01)])
items_cost = round(2 * app.SWAG_BY_ID["mm1014"]["price_by_size"]["2XL"], 2)
spent = budget.spent("fse2@mms.com")
check("2XL is charged at its own (higher) cost; the client price is ignored",
      spent >= items_cost and items_cost > 2 * app.SWAG_BY_ID["mm1014"]["price"], True)
gap = next(((s["id"], col, z) for s in PZ for col in s["colors"] for z in s["sizes"]
            if z not in s["sizes_by_color"][col]), None)
if gap:
    CALLS.clear()
    st, j = co([dict(POLO, id=gap[0], color=gap[1], size=gap[2])])
    check("a size Printify doesn't stock in that colour is refused BEFORE any order (%s %s/%s)" % gap,
          (st, calls("/orders.json")), (400, []))
    pg = c.get("/swag/product/" + gap[0]).get_data(as_text=True)
    check("...and the product page only offers in-stock sizes per colour", '"sizes_by_color"' in pg, True)
bad = dict(POLO, id="s608", color="Red/Light Stone", size="L")   # red thread on a red shirt: never offered
st, j = co([bad])
check("a colour we don't offer (logo wouldn't read) is refused", st, 400)

print("\n=== STOREFRONT ===")
page = c.get("/swag/product/j763").get_data(as_text=True)
check("product page renders a Printify item with its Printify preview",
      "j763__" in page and ".jpg" in page, True)
check("the store lists the new line (under its categories)",
      all(x in c.get("/swag/c/" + slug).get_data(as_text=True)
          for slug, x in (("polos", "Mercer+Mettle Men's Stretch Jersey Polo"), ("outerwear", "CornerStone Unisex Duck Cloth Work Jacket"))), True)

print("\n=== SHOP BY CATEGORY (tiles -> filtered category -> product) ===")
import re as _re
land = c.get("/swag").get_data(as_text=True)
cats = app._store_cats()
check("landing shows a tile per category, and no wall of every product",
      (all(('href="/swag/c/%s"' % x["slug"]) in land for x in cats), 'id="grid"' in land), (True, False))
check("every published item belongs to exactly one store category",
      [s_["id"] for s_ in app._published() if s_.get("category") not in app.STORE_CAT_OF], [])
wrong = []
for x in cats:
    r = c.get("/swag/c/" + x["slug"])
    ids = [it["id"] for it in json.loads(_re.search(r"const ITEMS = (\[.*?\]);\n", r.get_data(as_text=True)).group(1))]
    if r.status_code != 200 or len(ids) != x["count"] or any(
            app.STORE_CAT_OF.get(app.SWAG_BY_ID[i]["category"]) != x["slug"] for i in ids):
        wrong.append(x["slug"])
check("each category page lists exactly its own items", wrong, [])
check("'all items' lists everything; an unknown category is a 404",
      (c.get("/swag/c/all").status_code, c.get("/swag/c/nope").status_code), (200, 404))
fams = {k for k, _l, _h in branding.FAMILIES}
check("every colour of every item lands in a colour family the filter knows",
      [(s_["id"], col) for s_ in app._published() for col in s_.get("colors", [])
       if s_.get("color_family", {}).get(col) not in fams], [])
check("two-tone colours file under the garment body ('Red/Light Stone' is red)",
      branding.colour_family("Red/Light Stone", "#dacbad"), "red")
pdp = c.get("/swag/product/j763?color=Duck%20Brown").get_data(as_text=True)
check("product page keeps the category tabs (its category active) and links back to it",
      ('class="stab on" href="/swag/c/outerwear"' in pdp, 'href="/swag/c/outerwear">Outerwear &amp; Layers</a>' in pdp),
      (True, True))

print("\n=== PERSONAL CARD NEVER BECOMES A FREE ORDER ON MMS ===")
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "live"
check("live Printify counts as billing MMS (no Stripe -> 'My own card' is refused)",
      app._swag_bills_mms([POLO]), True)
config.PRINTIFY_MODE = config.PRINTFUL_MODE = "draft"
check("test mode doesn't bill MMS (the order is cancelled)", app._swag_bills_mms([POLO]), False)

print("\n" + ("ALL PRINTIFY CHECKS PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
sys.exit(1 if FAILS else 0)
