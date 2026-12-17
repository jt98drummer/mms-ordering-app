"""What the first draft rehearsal (2026-12-10) found, locked in. Offline: every
vendor call is faked with the shape of its real reply.

    DATA_DIR=/tmp/ls MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry PRINTIFY_MODE=dry python test_launch_safety.py

  * a slow or lost vendor reply is never called "not placed": the order is looked
    up by our own order number first (Printful, Gelato, Printify), and a clear
    rejection is never mistaken for a success
  * company swag is priced from the vendors' own quotes (items, real shipping, the
    embroidery setup fee, sales tax), and that is the total on the receipt; if a
    vendor's final bill differs, the receipt shows the vendor's figure
  * an order is refused while the vendors are in different modes (half test, half real)
  * the business-card form opens with the person's own Microsoft 365 details and the
    right back; the sample person (John Doe) can never be ordered
"""
import os, sys, json, socket, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
for k, v in (("MAIL_MODE", "off"), ("GELATO_MODE", "dry"), ("PRINTFUL_MODE", "dry"), ("PRINTIFY_MODE", "dry")):
    os.environ.setdefault(k, v)

import app, config, gelato, printful, printify, card_profile        # noqa: E402
# Offline: a test never asks a vendor for shipping speeds or production times (each test
# that needs them puts its own stand-in in place).
import printful as _pf_offline, printify as _py_offline              # noqa: E402
_pf_offline.shipping_rates = lambda items, rcpt: (0, {"error": "offline test"})
_py_offline.production_days = lambda bp, pp, fallback=None: fallback

FAILS = []
c = app.app.test_client()


def check(label, got, want):
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + label + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILS.append(label)


def as_user(email, role, name=None):
    with c.session_transaction() as s:
        s["user"] = {"name": name or email.split("@")[0], "email": email, "initials": "X",
                     "role": role, "manager_email": "mgr@mms.com"}


SHIP = {"firstName": "J", "lastName": "T", "addressLine1": "1501 42nd St", "city": "West Des Moines",
        "state": "IA", "postCode": "50266", "country": "US", "email": "j@x.com", "phone": "5155551234"}
CTX = {"purpose": app.PURPOSES[0], "recipient": "ACME", "justification": "Pre-launch test order"}
for mod in (printful, gelato, printify):
    mod.LOOKUP_PAUSE = 0
ALERTS = []
app._alert_ops = lambda o, what, detail, placed=False: ALERTS.append((o.get("oid"), what, str(detail)))

print("\n=== A SLOW VENDOR REPLY IS LOOKED UP, NEVER CALLED 'NOT PLACED' ===")
_saved = (config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, urllib.request.urlopen, printful._req, printful.store_id)
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY = "draft", "test-key"
printful.store_id = lambda: "1"
LOOKUPS = []


def _timeout(*a, **k):
    raise socket.timeout("timed out")


urllib.request.urlopen = _timeout
printful._req = lambda m, p, payload=None: (LOOKUPS.append(p) or (200, {"code": 200, "result": {
    "id": 194438067, "external_id": "SWAG-1", "status": "draft", "costs": {"total": "58.16"}}}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-1")
check("Printful: no reply in time, but the order exists -> found by our order number, reported placed",
      (st, res.get("recovered"), res["result"]["id"], LOOKUPS[:1]), (200, True, 194438067, ["/orders/@SWAG-1"]))
LOOKUPS.clear()
printful._req = lambda m, p, payload=None: (LOOKUPS.append(p) or (404, {"code": 404, "result": "Order not found!"}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-2")
check("Printful: no reply and no order -> failed after looking several times (never a guess)",
      (st, bool(res.get("recovered")), len(LOOKUPS)), (0, False, printful.LOOKUP_TRIES))


class _HTTP400(Exception):
    pass


def _reject(*a, **k):
    import urllib.error, io
    raise urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(b'{"error":{"message":"Invalid variant"}}'))


urllib.request.urlopen = _reject
LOOKUPS.clear()
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-3")
check("Printful: a clear rejection stays a rejection (not looked up as a success)", (st, LOOKUPS), (400, []))
(config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, urllib.request.urlopen, printful._req, printful.store_id) = _saved

print("\n=== LIVE PRINTFUL ORDERS ARE REALLY SUBMITTED (STEPH'S ORDER STAYED A DRAFT) ===")
# 2026-12-14: with PRINTFUL_MODE=live, Steph's can cooler was created as a DRAFT while
# the store and the receipt said "placed". `confirm` was sent in the JSON body, but it
# is a QUERY parameter. And looking an order up by our number needs the store header.
_saved = (config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, urllib.request.urlopen, printful.store_id)
config.PRINTFUL_API_KEY = "test-key"
printful.store_id = lambda: "17"
SEEN = []


class _Resp:
    def __init__(self, status, body):
        self.status, self._b = status, json.dumps(body).encode("utf-8")

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _pf(script):
    def urlopen(req, timeout=None):
        path = req.full_url.replace(printful.API, "")
        SEEN.append((req.get_method(), path, req.get_header("X-pf-store-id")))
        r = script(req.get_method(), path)
        if isinstance(r, Exception):
            raise r
        return _Resp(*r)
    return urlopen


def _http(code, body):
    import urllib.error, io
    return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(json.dumps(body).encode("utf-8")))


DRAFT = {"id": 501, "external_id": "SWAG-L1", "status": "draft", "costs": {"total": "8.82"}}
PENDING = dict(DRAFT, status="pending")

config.PRINTFUL_MODE = "live"
SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": PENDING}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-L1")
check("live: the order is created WITH ?confirm=true (a query parameter, not a body field)",
      (SEEN[0][:2], st, res["result"]["status"]), (("POST", "/orders?confirm=true"), 200, "pending"))
check("live: an order Printful already submitted is not confirmed a second time", len(SEEN), 1)

SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": DRAFT}) if p.startswith("/orders?")
                             else (200, {"result": PENDING}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-L1")
check("live: Printful still answers 'draft' -> the store confirms it (POST /orders/501/confirm)",
      ([x[:2] for x in SEEN], st, res["result"]["status"]),
      ([("POST", "/orders?confirm=true"), ("POST", "/orders/501/confirm")], 200, "pending"))
check("live: the confirm call names the store", SEEN[1][2], "17")

SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": DRAFT}) if m == "POST" and p.startswith("/orders?")
                             else _http(400, {"error": {"message": "Card declined"}}) if p.endswith("/confirm")
                             else (200, {"result": DRAFT}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-L1")
check("live: confirm refused and the order is still a draft -> NOT placed, with Printful's reason",
      (st, app._vendor_ok(st, res), "draft" in res.get("error", ""), "Card declined" in res.get("error", "")),
      (502, False, True, True))

SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": DRAFT}) if m == "POST" and p.startswith("/orders?")
                             else socket.timeout("timed out") if p.endswith("/confirm")
                             else (200, {"result": PENDING}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-L1")
check("live: no reply to the confirm, but Printful shows it submitted -> placed (looked up, not guessed)",
      (st, res["result"]["status"], SEEN[-1][:2]), (200, "pending", ("GET", "/orders/501")))

SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": dict(DRAFT, status="failed")}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-L1")
check("live: an order Printful marks 'failed' is NOT placed", (st, app._vendor_ok(st, res)), (502, False))

SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: socket.timeout("timed out") if m == "POST"
                             else (200, {"result": DRAFT}) if p == "/orders/@SWAG-L2" else (200, {"result": PENDING}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-L2")
check("live: slow create, found as a draft by our order number -> confirmed, placed",
      (st, res.get("recovered") is not None, res["result"]["status"]), (200, True, "pending"))
check("live: the lookup by our order number sends the store id (without it Printful says 'not found')",
      [x for x in SEEN if x[1] == "/orders/@SWAG-L2"][0][2], "17")

config.PRINTFUL_MODE = "draft"
SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": DRAFT}))
st, res = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "J"}, external_id="SWAG-D1")
check("draft mode: created as a draft, never confirmed (no charge)",
      ([x[:2] for x in SEEN], st, res["result"]["status"]), ([("POST", "/orders")], 200, "draft"))
SEEN.clear()
urllib.request.urlopen = _pf(lambda m, p: (200, {"result": []}))
printful._req("GET", "/products/71")
check("catalog calls are unchanged (no store header added)", SEEN[0][2], None)
(config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, urllib.request.urlopen, printful.store_id) = _saved

print("\n=== TEST ROUTING: ONE PERSON'S APPROVALS TO SOMEONE ELSE (APPROVER_OVERRIDES) ===")
_ov = dict(config.APPROVER_OVERRIDES)
EMP = {"email": "Tester@mms.com", "role": config.ROLE_EMPLOYEE, "manager_email": "realboss@mms.com"}
config.APPROVER_OVERRIDES.clear()
check("no override: an employee's approver is their Microsoft 365 manager", app.approver_for(EMP), "realboss@mms.com")
config.APPROVER_OVERRIDES.update({"tester@mms.com": "standin@mms.com"})
check("override set: that person's requests go to the stand-in (email case ignored)",
      app.approver_for(EMP), "standin@mms.com")
check("override set: everyone else is unchanged",
      app.approver_for(dict(EMP, email="other@mms.com")), "realboss@mms.com")
check("/health says an override is on, so it isn't forgotten",
      c.get("/health").get_json().get("approver_overrides"), 1)
config.APPROVER_OVERRIDES.clear(); config.APPROVER_OVERRIDES.update(_ov)

_saved = (config.GELATO_MODE, config.GELATO_API_KEY, gelato._post)
config.GELATO_MODE, config.GELATO_API_KEY = "draft", "test-key"
CALLS = []


def _gpost(url, payload, timeout=40):
    CALLS.append(url)
    if url.endswith(":search"):
        return 200, {"orders": [{"id": "3487bd50", "orderReferenceId": "PRNT-1",
                                 "receipts": [{"type": "contract", "total": 41.09, "totalVat": 4.50}]}]}
    return 0, {"error": "The read operation timed out"}


gelato._post = _gpost
st, res = gelato.create_order({"orderReferenceId": "PRNT-1", "items": []})
check("Gelato: no reply in time -> found by orderReferenceId, reported placed",
      (st, res.get("id"), res.get("recovered")), (200, "3487bd50", True))
check("Gelato: what it bills is read from its own receipt, tax included", gelato.charged(res), 45.59)
gelato._post = lambda url, payload, timeout=40: (CALLS.append(url) or (400, {"message": "bad product"}))
CALLS.clear()
st, res = gelato.create_order({"orderReferenceId": "PRNT-2", "items": []})
check("Gelato: a clear rejection is not looked up", (st, [u for u in CALLS if u.endswith(":search")]), (400, []))
(config.GELATO_MODE, config.GELATO_API_KEY, gelato._post) = _saved

_saved = (config.PRINTIFY_MODE, config.PRINTIFY_API_KEY, printify._req, printify.shop_id)
config.PRINTIFY_MODE, config.PRINTIFY_API_KEY = "draft", "test-key"
printify.shop_id = lambda: "28479877"


def _pyreq(method, path, payload=None, timeout=60):
    if method == "POST":
        return 0, {"error": "timed out"}
    return 200, {"data": [{"id": "abc", "metadata": {"shop_order_id": "SWAG-OTHER"}},
                          {"id": "6b0f", "status": "on-hold", "metadata": {"shop_order_id": "SWAG-9"}}]}


printify._req = _pyreq
line = [{"product_id": "p", "variant_id": 1, "quantity": 1}]
st, res = printify.create_order("SWAG-9", line, SHIP)
check("Printify: no reply in time -> the right order found by our order number", (st, res.get("id"), res.get("recovered")),
      (200, "6b0f", True))
check("Printify: what it bills = items + shipping + tax",
      (printify.charged({"status": "on-hold", "total_price": 2930, "total_shipping": 539, "total_tax": 205}),
       printify.charged({"status": "cost-calculation", "total_price": 2930})), (36.74, None))
(config.PRINTIFY_MODE, config.PRINTIFY_API_KEY, printify._req, printify.shop_id) = _saved

print("\n=== COMPANY SWAG = WHAT THE VENDORS BILL (fees + tax included) ===")
PF = [i for i in app.SWAG if i.get("published") and i.get("fulfillment") == "printful"]
PY = [i for i in app.SWAG if i.get("published") and i.get("fulfillment") == "printify"]


def line_for(it):
    col = (it.get("colors") or [""])[0]
    sizes = (it.get("sizes_by_color") or {}).get(col) or it.get("sizes") or [""]
    logos = app.branding.item_logo_options(it, col) if hasattr(app.branding, "item_logo_options") else []
    logo = (logos[0]["key"] if logos and isinstance(logos[0], dict) else (logos[0] if logos else ""))
    return {"type": "swag", "id": it["id"], "color": col, "size": sizes[0], "qty": 1, "logo": logo}


pf_line, py_line = line_for(PF[0]), line_for(PY[0])
_saved = (config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY,
          printful.estimate_costs, printify.shipping_rates, printful.resolve_variant)
config.PRINTFUL_MODE = config.PRINTIFY_MODE = "draft"
config.PRINTFUL_API_KEY = config.PRINTIFY_API_KEY = "test-key"
# Printful's real estimate for the rehearsal order (PF194438067): embroidery fee + shipping
printful.estimate_costs = lambda items, rcpt: (200, {"result": {"costs": {
    "subtotal": "35.38", "shipping": "9.78", "digitization": "13.00", "tax": "0.00", "vat": "0", "total": "58.16"}}})
printify.shipping_rates = lambda lines, ship: ({"standard": 5.79, "priority": 14.39}, None)
printful.resolve_variant = lambda pid, color, size: 4012          # (the real one asks Printful)
as_user("fse@mms.com", "fse")
q = c.post("/api/quote/swag", json={"items": [pf_line], "ship": SHIP, "payment": "company"}).get_json()
check("Printful swag: the total is Printful's own figure (the $42.07 vs $58.16 gap is gone)",
      (q.get("ok"), q.get("total"), q.get("exact")), (True, 58.16, True))
check("...broken out: items, shipping, embroidery setup",
      [(p["label"], p["amount"]) for p in q.get("parts", [])],
      [("Items", 35.38), ("Shipping (Printful)", 9.78), ("Embroidery setup (Printful, one-time per design)", 13.0)])
q2 = c.post("/api/quote/swag", json={"items": [py_line], "ship": SHIP, "payment": "company"}).get_json()
py_item = app._num(app.SWAG_BY_ID[py_line["id"]].get("price"))
check("Printify swag: catalog item price (Printify's own product cost) + Printify's shipping quote",
      (q2.get("ok"), q2.get("total")), (True, round(py_item + 5.79, 2)))
printful.estimate_costs = lambda items, rcpt: (500, {"error": "down"})
q3 = c.post("/api/quote/swag", json={"items": [pf_line], "ship": SHIP, "payment": "company"})
check("no price from the vendor -> no total shown (never a guess)", (q3.status_code, q3.get_json().get("ok")), (502, False))
r = c.post("/api/checkout", json={"items": [pf_line], "context": CTX, "payment": "company", "ship": SHIP})
check("...and checkout refuses it before anything is ordered", (r.status_code, r.get_json().get("ok")), (502, False))
(config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY,
 printful.estimate_costs, printify.shipping_rates, printful.resolve_variant) = _saved

o = {"payment": "company", "items": [pf_line], "_total_usd": 58.16, "total": "$58.16",
     "lines": [{"desc": "Items", "qty": "", "line": "$35.38"}],
     "printful_result": {"charged": 60.11}}
diff = app._settle_actual(o)
check("vendor billed MORE than checkout -> receipt total = the vendor's bill, with a line saying by how much",
      (diff, o["total"], o["vendor_billed"], o["lines"][-1]["line"], "above" in o["lines"][-1]["desc"]),
      (1.95, "$60.11", 60.11, "+$1.95", True))
o = {"payment": "company", "items": [pf_line], "_total_usd": 58.16, "total": "$58.16", "lines": [],
     "printful_result": {"charged": 58.16}}
check("vendor billed exactly the checkout price -> nothing added", (app._settle_actual(o), o["lines"], o["total"]),
      (0, [], "$58.16"))
o = {"payment": "company", "items": [pf_line, py_line], "_total_usd": 90.0, "total": "$90.00", "lines": [],
     "printful_result": {"charged": 58.16}, "printify_result": {}}
check("one vendor hasn't said yet -> the checkout price stands (never half a figure)",
      (app._settle_actual(o), o["total"]), (0, "$90.00"))

print("\n=== SHIPPING: EACH PACKAGE HAS ITS OWN SPEEDS, PRICE AND ARRIVAL ===")
# Jayce 2026-12-14: the dates shown at checkout must be the vendors' own, and people can
# pay for a faster speed per package (apparel included). Vendor replies below have the
# shapes read live that day (West Des Moines; nothing was ordered).
import datetime                                                       # noqa: E402
D = datetime.date
check("business days skip weekends", app._add_workdays(D(2026, 12, 14), 5), D(2026, 12, 21))
check("...and Christmas and New Year's Day",
      (app._add_workdays(D(2026, 12, 23), 2), app._add_workdays(D(2026, 12, 31), 1)), (D(2026, 12, 28), D(2027, 1, 4)))
check("...and Memorial Day, July 4 (observed Friday the 3rd in 2026), Labor Day, Thanksgiving",
      [d in app._holidays(2026) for d in (D(2026, 5, 25), D(2026, 7, 3), D(2026, 9, 7), D(2026, 11, 26))], [True] * 4)
check("date ranges read naturally", [app._days_text("2026-12-23", "2026-12-25"), app._days_text("2026-12-26", "2027-01-07"),
                                     app._days_text("2026-12-18", "2026-12-18"), app._days_text(None, None)],
      ["Dec 23 \u2013 25", "Dec 26 \u2013 Jan 7", "Dec 18", ""])

_saved = (config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY,
          printful.estimate_costs, printful.shipping_rates, printful.resolve_variant, printful.create_order,
          printify.shipping_rates, printify.production_days, printify.create_order, printify.wait_until_ready,
          printify.get_order, printify.cancel, printify.send_to_production, app._today, app._send_receipts)
config.PRINTFUL_MODE = config.PRINTIFY_MODE = "draft"
config.PRINTFUL_API_KEY = config.PRINTIFY_API_KEY = "test-key"
app._today = lambda: D(2026, 12, 14)                                    # a Monday
app._send_receipts = lambda *a, **k: None
printful.resolve_variant = lambda pid, color, size: 4012
PF_RATES = [
    {"id": "STANDARD", "name": "Flat Rate (Estimated delivery: Dec 23-25)", "rate": "5.35",
     "minDeliveryDate": "2026-12-23", "maxDeliveryDate": "2026-12-25"},
    {"id": "STANDARD_CARBON_OFFSET", "name": "Flat Rate, carbon offset", "rate": "5.44",
     "minDeliveryDate": "2026-12-23", "maxDeliveryDate": "2026-12-25"},
    {"id": "PRINTFUL_FAST", "name": "Express (Estimated delivery: Dec 18)", "rate": "10.39",
     "minDeliveryDate": "2026-12-18", "maxDeliveryDate": "2026-12-18"},
    {"id": "SLOW_AND_DEAR", "name": "Courier", "rate": "19.00",
     "minDeliveryDate": "2026-12-22", "maxDeliveryDate": "2026-12-26"}]
# Printful lists Express only when the address has a phone number (seen live)
printful.shipping_rates = lambda items, rcpt: (200, {"result": PF_RATES if rcpt.get("phone") else PF_RATES[:2]})
ASKED = []


def _estimate(items, rcpt, shipping=None):
    ASKED.append(shipping)
    if shipping not in (None, "STANDARD", "PRINTFUL_FAST"):
        return 400, {"error": {"message": "Invalid shipping method specified"}}
    post = "10.39" if shipping == "PRINTFUL_FAST" else "5.35"
    return 200, {"result": {"costs": {"subtotal": "12.75", "shipping": post, "digitization": "0", "tax": "0",
                                      "vat": "0", "total": "%.2f" % (12.75 + float(post))}}}


printful.estimate_costs = _estimate
printify.shipping_rates = lambda lines, ship: ({"standard": 5.79, "priority": 14.39}, None)
printify.production_days = lambda bp, pp, fallback=None: 4.0            # Printify's live average, business days
as_user("fse@mms.com", "fse")


def quote(items, methods=None, ship=SHIP):
    return c.post("/api/quote/swag", json={"items": items, "ship": ship, "payment": "company",
                                           **({"ship_methods": methods} if methods else {})}).get_json()


q = quote([pf_line])
p = q["packages"][0]
check("Printful package: Standard and Express, each with Printful's own price and dates",
      [(o["id"], o["label"], o["price"], o["min"], o["max"], o["estimated"]) for o in p["options"]],
      [("STANDARD", "Standard", 5.35, "2026-12-23", "2026-12-25", False),
       ("PRINTFUL_FAST", "Express", 10.39, "2026-12-18", "2026-12-18", False)])
check("...the carbon-offset twin and a dearer choice that arrives no sooner are left out",
      [o["id"] for o in p["options"] if o["id"] in ("STANDARD_CARBON_OFFSET", "SLOW_AND_DEAR")], [])
check("...Standard unless something else is picked, priced exactly as before (no shipping field sent)",
      (p["method"], q["ship_methods"], q["total"], ASKED), ("STANDARD", {"printful": "STANDARD"}, 18.10, [None]))
q = quote([pf_line], {"printful": "PRINTFUL_FAST"})
p = q["packages"][0]
check("Express picked -> Printful prices THAT speed, and the total and the line say so",
      (ASKED[-1], q["total"], p["method"], p["method_label"], p["price"], p["min"],
       [x["label"] for x in q["parts"] if x.get("kind") == "shipping"]),
      ("PRINTFUL_FAST", 23.14, "PRINTFUL_FAST", "Express", 10.39, "2026-12-18", ["Shipping (Printful, Express)"]))
q = quote([pf_line], {"printful": "OVERNIGHT_MAGIC"})
check("the cart asking for a speed Printful doesn't list -> Standard is shown and priced (the cart adopts it)",
      (q["ok"], q["ship_methods"], q["total"]), (True, {"printful": "STANDARD"}, 18.10))
q = quote([pf_line], None, dict(SHIP, phone=""))
check("no phone number -> only Standard, with a hint that Express needs one",
      ([o["id"] for o in q["packages"][0]["options"]], "phone number" in q["packages"][0]["hint"]), (["STANDARD"], True))

q = quote([py_line])
p = q["packages"][0]
check("Printify package: Standard and Priority at Printify's prices",
      [(o["id"], o["label"], o["price"]) for o in p["options"]], [("standard", "Standard", 5.79), ("priority", "Priority", 14.39)])
# 4 business days to make (Dec 18), then 2-5 in the post (Dec 22 - 28: Christmas isn't a working day); Priority 2-3
check("...dates are an ESTIMATE from Printify's own numbers, in business days, and are labelled so",
      [(o["min"], o["max"], o["estimated"]) for o in p["options"]],
      [("2026-12-22", "2026-12-28", True), ("2026-12-22", "2026-12-23", True)])
check("...and the package says how the estimate was made",
      ("estimate" in p["basis"], "4 business days to make" in p["basis"], "2\u20135 business days" in p["basis"]), (True, True, True))
q = quote([py_line], {"printify": "priority"})
check("Priority picked -> Printify's priority price is in the total and on the line",
      (q["total"], q["ship_methods"], [x["label"] for x in q["parts"] if x.get("kind") == "shipping"]),
      (round(py_item + 14.39, 2), {"printify": "priority"}, ["Shipping (Printify, Priority)"]))
q = quote([pf_line, py_line], {"printful": "PRINTFUL_FAST"})
check("two vendors = two packages, each with its own speed", [(x["key"], x["method"]) for x in q["packages"]],
      [("printful", "PRINTFUL_FAST"), ("printify", "standard")])

# the picked speed rides to each vendor's order, and only when it isn't the default
SENT = {}


def _pf_order(items, rcpt, external_id=None, **kw):
    SENT["printful"] = kw
    return 200, {"result": {"id": 1, "external_id": external_id, "costs": {"total": "23.14"}}}


def _py_order(external_id, lines, ship, **kw):
    SENT["printify"] = kw
    return 200, {"id": "py-1", "status": "on-hold"}


printful.create_order, printify.create_order = _pf_order, _py_order
printify.wait_until_ready = lambda pid, max_wait=12: "on-hold"
printify.get_order = lambda pid: (200, {"status": "on-hold", "total_price": int(round(py_item * 100)),
                                        "total_shipping": 1439, "total_tax": 0})
printify.cancel = printify.send_to_production = lambda pid: (200, {})
as_user("boss@mms.com", "manager")
r = c.post("/api/checkout", json={"items": [pf_line, py_line], "context": CTX, "payment": "company", "ship": SHIP,
                                  "ship_methods": {"printful": "PRINTFUL_FAST", "printify": "priority"}})
j = r.get_json()
sw = next((o for o in j.get("orders", []) if o.get("kind") == "swag"), {})
check("checkout with Express + Priority -> placed", (r.status_code, sw.get("status")), (200, "placed"))
check("...Printful's order carries Express, Printify's carries Priority",
      (SENT.get("printful"), SENT.get("printify")), ({"shipping": "PRINTFUL_FAST"}, {"shipping": "priority"}))
check("...Printify's code for Priority is 2 (Standard is 1)", (printify.SHIPPING["priority"], printify.SHIPPING["standard"]), (2, 1))
check("...the shopper is told each package's speed and arrival",
      [(d["vendor"], d["speed"], d["when"]) for d in sw.get("deliveries", [])],
      [("Printful", "Express", "Arrives Dec 18"), ("Printify", "Priority", "Estimated Dec 22 \u2013 23")])
SENT.clear()
r = c.post("/api/checkout", json={"items": [pf_line, py_line], "context": CTX, "payment": "company", "ship": SHIP})
check("no pick -> the vendors' orders are sent exactly as before (no shipping field at all)",
      (r.status_code, SENT.get("printful"), SENT.get("printify")), (200, {}, {}))
SENT.clear()
printify.shipping_rates = lambda lines, ship: ({"standard": 5.79, "priority": None}, None)
r = c.post("/api/checkout", json={"items": [py_line], "context": CTX, "payment": "company", "ship": SHIP,
                                  "ship_methods": {"printify": "priority"}})
check("a speed that is no longer offered at checkout -> refused (409), nothing ordered, never swapped",
      (r.status_code, r.get_json().get("ok"), SENT), (409, False, {}))
printify.shipping_rates = lambda lines, ship: ({"standard": 5.79, "priority": 14.39}, None)

# a request waiting for approval keeps its speed; its dates are worded by when it was quoted
as_user("emp@mms.com", "employee")
r = c.post("/api/checkout", json={"items": [pf_line], "context": CTX, "payment": "company", "ship": SHIP,
                                  "ship_methods": {"printful": "PRINTFUL_FAST"}})
jr = r.get_json()
sw = next((o for o in jr.get("orders", []) if o.get("kind") == "swag"), {})
check("an employee's Express request waits for approval, and says the date depends on it",
      (sw.get("status"), [d["when"] for d in sw.get("deliveries", [])]), ("pending", ["Arrives Dec 18 if approved today"]))
key = jr.get("approval_key")
as_user("mgr@mms.com", "manager")
page = c.get("/approvals?order=%s" % key).get_data(as_text=True)
check("...the approver sees the speed, what it costs and when it would arrive",
      ("Express" in page, "$10.39" in page, "Arrives Dec 18 if approved today" in page), (True, True, True))
SENT.clear()
r = c.post("/approvals/%s/decide" % key, data={"t": app._decide_token("mgr@mms.com", key), "action": "approve"})
check("...and once approved, Printful's order still carries Express (the pick survives the wait)",
      (r.status_code, (app._load_pending(sw.get("order_id")) or {}).get("status"), SENT.get("printful")),
      (303, "placed", {"shipping": "PRINTFUL_FAST"}))
pkg = {"vendor": "Printful", "min": "2026-12-18", "max": "2026-12-18", "estimated": False}
check("...looked at a day later, the approver is told the date has moved",
      app._arrival_text(pkg, "2026-12-13", placed=False),
      "Arrives Dec 18 if it had been approved on Dec 13; approving later moves this out")
order = {"oid": "SWAG-T", "quoted_on": "2026-12-11", "_ship": SHIP, "items": [dict(pf_line, name="Tee", price=12.75)],
         "packages": [dict(pkg, key="printful", method="PRINTFUL_FAST", min="2026-12-16", max="2026-12-16")]}
app._refresh_arrivals(order)
check("approved on a later day -> the receipt carries Printful's NEW date, not the one from the request",
      (order["packages"][0]["min"], app._delivery_rows(order)[0]["when"]), ("2026-12-18", "Arrives Dec 18"))
printful.shipping_rates = lambda items, rcpt: (0, {"error": "down"})
order["packages"][0].update(min="2026-12-16", max="2026-12-16")
app._refresh_arrivals(order)
check("...and if Printful can't say, the old date is shown as old (never passed off as current)",
      app._delivery_rows(order)[0]["when"], "Arrives Dec 16 as quoted on Dec 11, before it was approved; it may arrive later")

# anniversary gifts ship Standard (MMS pays the shipping on a gift)
printful.shipping_rates = lambda items, rcpt: (200, {"result": PF_RATES})
q, _why = app._swag_quote(SHIP, [dict(pf_line, name="Tee", price=12.75)], {"printful": "PRINTFUL_FAST"}, choice=False)
check("an anniversary gift ships Standard: no faster speed is offered or charged",
      (q["ship_methods"], [o["id"] for o in q["packages"][0]["options"]], q["total"]), ({"printful": "STANDARD"}, ["STANDARD"], 18.10))
(config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY,
 printful.estimate_costs, printful.shipping_rates, printful.resolve_variant, printful.create_order,
 printify.shipping_rates, printify.production_days, printify.create_order, printify.wait_until_ready,
 printify.get_order, printify.cancel, printify.send_to_production, app._today, app._send_receipts) = _saved

print("\n=== VENDORS MUST BE IN THE SAME MODE ===")
_saved = (config.GELATO_MODE, config.GELATO_API_KEY, config.AUTH_ENABLED, gelato.create_order, app._fulfill_swag)
PLACED = []
gelato.create_order = lambda p: PLACED.append(p) or (201, {"id": "g"})
app._fulfill_swag = lambda o: PLACED.append(o) or {}
config.GELATO_MODE, config.GELATO_API_KEY = "live", "test-key"
as_user("boss@mms.com", "manager")
CARD = {"type": "card", "name": "Jane Smith", "title": "AE", "email": "jsmith@x.com", "phone": "515-555-0100",
        "qty": 50, "territory": "south"}
r = c.post("/api/checkout", json={"items": [CARD, pf_line], "context": CTX, "payment": "company", "ship": SHIP})
check("Gelato live + Printful test -> refused, nothing ordered",
      (r.status_code, len(PLACED), "not all set the same way" in (r.get_json() or {}).get("error", "")), (503, 0, True))
config.GELATO_MODE = "draft"
config.AUTH_ENABLED = True
check("on the real server all three must match (a draft rehearsal with Printify still dry is refused)",
      bool(app._mode_problem({"Gelato"})), config.PRINTIFY_MODE != "draft" or config.PRINTFUL_MODE != "draft")
_m = (config.PRINTFUL_MODE, config.PRINTIFY_MODE)
config.PRINTFUL_MODE = config.PRINTIFY_MODE = "draft"
check("...and all three in draft is fine", app._mode_problem({"Gelato"}), "")
config.PRINTFUL_MODE, config.PRINTIFY_MODE = _m
(config.GELATO_MODE, config.GELATO_API_KEY, config.AUTH_ENABLED, gelato.create_order, app._fulfill_swag) = _saved

print("\n=== BUSINESS CARDS: FILLED IN FROM MICROSOFT 365, NEVER THE SAMPLE PERSON ===")
T = card_profile.territory
check("territory from the profile: IA / NE / IL -> south, MN / WI / Dakotas -> north",
      [T({"state": s_})[0] for s_ in ("IA", "Iowa", "NE", "Illinois", "MN", "Wisconsin", "North Dakota", "South Dakota", "SD")],
      ["south", "south", "south", "south", "north", "north", "north", "north", "north"])
check("...'South Dakota' is NOT the south territory", T({"state": "South Dakota"})[0], "north")
check("...from the office when the state is empty", T({"officeLocation": "Des Moines, IA"})[0], "south")
check("...technicians get both line cards", T({"jobTitle": "Service Technician", "state": "IA"})[0], "both")
check("...nothing recognisable -> no guess", (T({"state": ""}), T({"officeLocation": "Remote"})), (("", ""), ("", "")))
check("phone numbers come out as 515-555-0100",
      [card_profile.phone(p) for p in ("+1 (515) 555-0100", "515.555.0100", "5155550100", "ext 12")],
      ["515-555-0100"] * 3 + ["ext 12"])
pf = card_profile.from_graph({"givenName": "Steph", "surname": "Example", "jobTitle": "Inside Sales",
                              "mail": "steph@x.com", "businessPhones": ["+1 515 555 0199"], "state": "IA"})
check("a full profile fills every field", (pf["name"], pf["title"], pf["email"], pf["phone"], pf["territory"], pf["missing"]),
      ("Steph Example", "Inside Sales", "steph@x.com", "515-555-0199", "south", []))
check("an empty profile says what's missing",
      card_profile.from_graph({"displayName": "New Person", "mail": "n@x.com"})["missing"],
      ["job title", "phone", "territory (state or office)"])

_saved = (config.AUTH_ENABLED, card_profile.profile)
config.AUTH_ENABLED = True
card_profile.profile = lambda e: dict(pf)
as_user("steph@x.com", "employee", name="Steph Example")
page = c.get("/cards").get_data(as_text=True)
check("the card page opens with their own details and back, and says where they came from",
      ('value="Steph Example"' in page, 'value="Inside Sales"' in page, 'value="515-555-0199"' in page,
       '"territory": "south"' in page, "Filled in from your Microsoft 365 profile" in page), (True,) * 5)
check("...the sample person is only a grey placeholder now, never a value",
      ('value="John Doe"' in page, 'placeholder="e.g. John Doe"' in page), (False, True))
card_profile.profile = lambda e: None
page = c.get("/cards").get_data(as_text=True)
check("Microsoft 365 unreachable -> the sign-in name + email, and no territory picked",
      ('value="Steph Example"' in page, 'value="steph@x.com"' in page, '"territory": ""' in page), (True, True, True))
(config.AUTH_ENABLED, card_profile.profile) = _saved

as_user("emp@mms.com", "employee")
for label, card in (("name", dict(CARD, name="John Doe")), ("email", dict(CARD, email="jdoe@mmsinconline.com")),
                    ("phone", dict(CARD, phone="555-123-4567"))):
    r = c.post("/api/checkout", json={"items": [card], "context": CTX, "payment": "company", "ship": SHIP})
    check("checkout refuses cards with the sample %s" % label,
          (r.status_code, "John Doe" in (r.get_json() or {}).get("error", "")), (400, True))
r = c.get("/admin/cardprofiles?token=mms-discover")
check("the contact list page is refused while ADMIN_TOKEN is the public default", r.status_code, 403)

print("\n=== LOGO EDITION: 75TH-ANNIVERSARY LOGO FOR 2027, THE STANDARD LOGO AGAIN IN 2028 ===")
# Jayce 2026-12-14: every MMS logo on business cards, apparel and swag becomes the 75th
# logo for 2027 only; documents keep the standard logo. This suite runs in either edition.
branding = app.branding
ED = branding.EDITION
print("logo edition in force:", ED)
_saved = (config.LOGO_EDITION, config.LOGO_EDITION_UNTIL)
config.LOGO_EDITION, config.LOGO_EDITION_UNTIL = "auto", "2027-12-31"
check("by date: the 75th logo through Dec 31 2027, the standard logo from Jan 1 2028",
      [branding.pick_edition(D(2026, 12, 14)), branding.pick_edition(D(2027, 12, 31)), branding.pick_edition(D(2028, 1, 1))],
      ["75th", "75th", "standard"])
config.LOGO_EDITION = "standard"
check("...and LOGO_EDITION in Render overrides the date either way", branding.pick_edition(D(2027, 6, 1)), "standard")
config.LOGO_EDITION, config.LOGO_EDITION_UNTIL = _saved

RAW = json.load(open(os.path.join(config.BASE_DIR, "swag_catalog.json"), encoding="utf-8"))
raw_pub = sorted(i["id"] for i in RAW if i.get("published") and i.get("fulfillment") in ("printful", "printify"))
check("every item in the store is sold in this edition (none dropped for a missing logo build or picture)",
      [i for i in raw_pub if not app.SWAG_BY_ID[i].get("published")], [])
bad = []
for it in app.SWAG:
    if not it.get("published") or it.get("fulfillment") not in ("printful", "printify"):
        continue
    for col in it.get("colors") or []:
        opts = branding.item_logo_options(it, col)
        if not opts or any(k not in branding.EDITIONS[ED] for k in opts):
            bad.append((it["id"], col, opts))
        for k in opts:
            url = (it.get("img_variants", {}).get(col) or {}).get(k)
            if not url or not os.path.exists(app._asset_path(url)):
                bad.append((it["id"], col, k, "no picture"))
            elif ("__%s." % k) not in url:
                bad.append((it["id"], col, k, "picture of another logo", url))
    hero = it.get("image") or ""
    if not os.path.exists(app._asset_path(hero)):
        bad.append((it["id"], "store picture missing", hero))
    elif ED != "standard" and not any(("__%s." % k) in hero for k in branding.EDITIONS[ED]):
        bad.append((it["id"], "store picture shows another edition's logo", hero))
check("every colour offers only this edition's logos, each with its own picture of exactly that logo", bad, [])

bad = []
for it in RAW:
    for name, over in (it.get("editions") or {}).items():
        if it.get("fulfillment") == "printify" and it.get("published"):
            base, mine = it.get("printify") or {}, over.get("printify") or {}
            if not mine.get("product_id") or mine.get("product_id") == base.get("product_id"):
                bad.append((it["id"], name, "must be its own Printify product (the standard one is kept for 2028)"))
            extra = set(mine.get("variants") or {}) - set(base.get("variants") or {})
            if extra or not mine.get("variants"):
                bad.append((it["id"], name, "sizes/colours the standard product doesn't have", sorted(extra)[:3]))
            sold = branding.for_edition(it, name)
            for col in sold.get("colors") or []:
                if (sold.get("fixed_logo") or {}).get(col) not in branding.EDITIONS[name]:
                    bad.append((it["id"], name, col, "no %s logo for this colour" % name))
                if not any(k.startswith(col + "|") for k in sold["printify"]["variants"]):
                    bad.append((it["id"], name, col, "colour offered but not on the %s product" % name))
check("each Printify item's 75th version is its own product, with only real sizes and a 75th logo per colour", bad, [])

other = "white" if ED == "75th" else "mms75_white"
as_user("boss@mms.com", "manager")
r = c.post("/api/checkout", json={"items": [dict(pf_line, logo=other)], "context": CTX, "payment": "company", "ship": SHIP})
check("a cart line saved with the other edition's logo is refused (it can't be made as pictured), not re-logoed",
      (r.get_json().get("ok"), "add it again" in (r.get_json().get("error") or "")), (False, True))
import mail_design                                                    # noqa: E402
want_site = {"75th": "header_logo_75th.png"}.get(ED, "header_logo.png")
want_mail = {"75th": "mms75_red_black.png"}.get(ED, "mms_red_black.png")
home = c.get("/").get_data(as_text=True)
check("the site header and the emails carry this edition's logo",
      (("/asset/%s?" % want_site) in home, os.path.basename(mail_design.LOGO_FILE)), (True, want_mail))
for t in ("swag.jpg", "cards.jpg"):
    url = app.tile_url(t) or ""
    check("homepage tile %s is this edition's" % t,
          (os.path.exists(app._asset_path(url.split("?")[0])), ("/tiles/%s/" % ED) in url), (True, ED != "standard"))
check("the Documents tile keeps the standard MMS logo (documents don't change)",
      "/tiles/documents.jpg" in (app.tile_url("documents.jpg") or ""), True)
import card_render                                                    # noqa: E402
check("business cards are drawn on this edition's front",
      os.path.basename(card_render.blank_path()), {"75th": "front_blank_75th.png"}.get(ED, "front_blank.png"))

print("\n=== INTERNAL STORE: KEPT OUT OF SEARCH ENGINES ===")
r = c.get("/robots.txt")
check("robots.txt tells every crawler to stay out", (r.status_code, r.get_data(as_text=True).split()), (200, ["User-agent:", "*", "Disallow:", "/"]))
check("every response says noindex (pages, files, the health check)",
      ["noindex" in (c.get(p).headers.get("X-Robots-Tag") or "") for p in ("/", "/health", "/asset/header_logo.png", "/robots.txt")],
      [True] * 4)

print("\n=== ACT AS ANOTHER PERSON: TEST IN THEIR NAME (ROLE-PREVIEW USERS ONLY) ===")
# Jayce, 2026-12-14: pretend to be a colleague; the approval email says the colleague placed it.
_saved = (set(config.ROLE_PREVIEW_EMAILS), card_profile.profile, app.graph.get_manager_email)
config.ROLE_PREVIEW_EMAILS.add("previewer@mms.com")
card_profile.profile = lambda e: ({"name": "Stand In", "email": "standin@mms.com", "title": "Coordinator",
                                   "phone": "", "territory": "south", "territory_from": "", "missing": []}
                                  if (e or "").lower() == "standin@mms.com" else None)
app.graph.get_manager_email = lambda e: "standinboss@mms.com" if (e or "").lower() == "standin@mms.com" else ""
TOK = app._decide_token("previewer@mms.com", "actas")


def acting():
    with c.session_transaction() as s:
        return s.get("act_as")


as_user("other@mms.com", config.ROLE_MANAGER, "Not Allowed")
check("someone NOT on the preview list cannot act as anyone (404)",
      c.post("/actas", data={"email": "standin@mms.com", "t": app._decide_token("other@mms.com", "actas")}).status_code, 404)
as_user("previewer@mms.com", config.ROLE_MANAGER, "Real Person")
with c.session_transaction() as s:
    s["admin_tools"] = True                       # the hidden testing tools, switched on
c.post("/actas", data={"email": "standin@mms.com", "t": "forged", "next": "/"})
check("a form without the right token changes nothing", acting(), None)
r = c.post("/actas", data={"email": "nobody@mms.com", "t": TOK, "next": "/"})
check("an email Microsoft 365 doesn't know is refused, with the reason", (r.status_code, b"not found" in r.data.lower() or b"was found" in r.data, acting()), (400, True, None))
r = c.post("/actas", data={"email": "standin@mms.com", "t": TOK, "next": "/swag"})
check("acting starts and returns to the page", (r.status_code, r.headers.get("Location", "").endswith("/swag")), (303, True))
with c:
    c.get("/health")
    ME = app.auth.current_user()
check("while acting: their name and email, the Employee rules, their own manager, and who really is at the keyboard",
      (ME["name"], ME["email"], ME["role"], ME["manager_email"], ME["acted_by"], ME.get("acting_as")),
      ("Stand In", "standin@mms.com", config.ROLE_EMPLOYEE, "standinboss@mms.com", "previewer@mms.com", True))
check("while acting: their approval request goes to THEIR manager", app.approver_for(ME), "standinboss@mms.com")
_o = app._mk_order("Swag & Apparel", "SWAG-T1", ME, "company", 1, [], {}, {"email": "x@mms.com"}, "Stand In", "pending")
check("while acting: the order is in their name, and records who really placed it",
      (_o["orderer"], _o["orderer_email"], _o["acted_by"]), ("Stand In", "standin@mms.com", "previewer@mms.com"))
check("a normal order has no acted_by at all",
      "acted_by" in app._mk_order("Swag & Apparel", "SWAG-T2", {"name": "A", "email": "a@mms.com", "role": "employee"},
                                  "company", 1, [], {}, {"email": "a@mms.com"}, "A", "pending"), False)
check("while acting: never their anniversary credit", app._anniv_for(ME), None)
r = c.post("/api/checkout", json={"payment": "personal", "items": [pf_line], "ack_not_reimbursable": True,
                                  "context": CTX, "ship": SHIP})
check("while acting: their anniversary credit or a personal card is refused at checkout",
      (r.status_code, "acting as someone else" in (r.get_json() or {}).get("error", "")), (400, True))
r = c.post("/approvals/APRV-TEST-1/decide", data={"action": "approve", "t": app._decide_token("standin@mms.com", "APRV-TEST-1")})
check("while acting: nothing can be approved or rejected",
      (r.status_code, "msg=acting" in r.headers.get("Location", "")), (303, True))
page = c.get("/").get_data(as_text=True)
check("the top bar says who you're acting as, their approver, and has Stop",
      ("Acting as" in page, "Stand In" in page, "standinboss@mms.com" in page, 'name="stop"' in page), (True, True, True, True))
c.post("/actas", data={"stop": "1", "t": TOK, "next": "/"})
with c:
    c.get("/health")
    ME = app.auth.current_user()
check("Stop: back to yourself", (acting(), ME["email"], ME.get("acting_as")), (None, "previewer@mms.com", None))
page = c.get("/").get_data(as_text=True)
check("your profile menu offers 'Test as another person'", 'action="/actas"' in page and "Test as another person" in page, True)
as_user("other@mms.com", config.ROLE_EMPLOYEE, "Not Allowed")
check("nobody else sees that form", 'action="/actas"' in c.get("/").get_data(as_text=True), False)
config.ROLE_PREVIEW_EMAILS.clear(); config.ROLE_PREVIEW_EMAILS.update(_saved[0])
card_profile.profile, app.graph.get_manager_email = _saved[1], _saved[2]

print("\n=== ADDRESSES: A TYPED STATE NAME WORKS FOR EVERY VENDOR ===")
# 2026-12-14: "Iowa" in the State box made Printful refuse the price check ("state and ZIP
# code don't match"), and the cart said "try again in a minute", blocking the whole checkout.
check("state names and codes become the two-letter code",
      [app._us_state(x) for x in ("Iowa", "iowa", " IOWA ", "IA", "ia", "Ia.", "I.A.", "North Dakota", "district of columbia")],
      ["IA", "IA", "IA", "IA", "IA", "IA", "IA", "ND", "DC"])
_r, _ = app._recipient({"addressLine1": "1 Main", "city": "Des Moines", "state": "Iowa", "postCode": "50309"})
check("the address every vendor gets has the code", _r["state"], "IA")
_pfi, _rc = app._printful_parts({"_ship": _r}, [])
check("Printful's recipient gets the code", _rc.get("state_code"), "IA")
check("a non-US address is left as typed",
      app._recipient({"addressLine1": "1 Rd", "city": "Toronto", "state": "Ontario", "country": "CA"})[0]["state"], "Ontario")
check("an unknown state or a bad ZIP gets a clear message, a good address none",
      [bool(app._address_problem(dict(_r, state="Iowx"))), bool(app._address_problem(dict(_r, postCode="5030"))),
       app._address_problem(_r), app._address_problem(dict(_r, postCode="50309-1234"))],
      [True, True, "", ""])
check("Printful's own words are read from its error reply",
      app._printful_reason({"error": '{"code":400,"result":"Recipient: Shipping address state and ZIP code don\'t match.","error":{"message":"x"}}'}),
      "Recipient: Shipping address state and ZIP code don't match.")
_saved = (config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, printful.estimate_costs, printful.shipping_rates, printful.resolve_variant)
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY = "draft", "test-key"
printful.shipping_rates = lambda items, rcpt: (200, {"result": []})
printful.resolve_variant = lambda *a, **k: 1
printful.estimate_costs = lambda items, rcpt, **k: (400, {"error": '{"code":400,"result":"Recipient: Shipping address state and ZIP code don\'t match. Enter the correct state or ZIP code."}'})
_items, _e = app._price_items([pf_line])
_q, _why = app._swag_quote(_r, _items)
check("an address Printful refuses says so (not 'try again in a minute')",
      (_q, "can't ship to this address" in _why, "try again" in _why), (None, True, False))
printful.estimate_costs = lambda items, rcpt, **k: (500, {"error": "boom"})
_q, _why = app._swag_quote(_r, _items)
check("a Printful hiccup still says try again", "try again in a minute" in _why, True)
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, printful.estimate_costs, printful.shipping_rates, printful.resolve_variant = _saved
as_user("addr@mms.com", config.ROLE_MANAGER, "Addr Test")
r = c.post("/api/quote/swag", json={"items": [pf_line], "ship": dict(SHIP, state="Iowx"), "payment": "company"})
check("the cart's swag quote refuses an unknown state with the reason", (r.status_code, "two-letter" in (r.get_json() or {}).get("error", "")), (400, True))
r = c.post("/api/checkout", json={"payment": "company", "items": [pf_line], "context": CTX, "ship": dict(SHIP, state="Iowx")})
check("checkout refuses an unknown state before anything is ordered", (r.status_code, "two-letter" in (r.get_json() or {}).get("error", "")), (400, True))

print("\n=== RECEIPTS: ACCOUNTING GETS WHAT THE VENDORS REALLY BILLED ===")
# 2026-12-14: a receipt went out $2.50 short (Printify's sales tax wasn't known yet), and
# Gelato's $0.77 tax showed as "Vendors' final bill was above the price at checkout".
SENT, ALERTS = [], []
_saved = (app._send, app._alert_ops, app._run_later, app.RECEIPT_POLL, app.RECEIPT_WAIT, printify.get_order,
          config.PRINTIFY_MODE, config.PRINTIFY_API_KEY, config.GELATO_MODE, app.budget.add_spend)
app._send = lambda msg: (SENT.append(msg) or True, "sent")
app._alert_ops = lambda o, what, detail, placed=False: ALERTS.append((o.get("oid"), what))
app._run_later = lambda fn: fn()
app.RECEIPT_POLL, app.RECEIPT_WAIT = 0, 600
config.PRINTIFY_MODE, config.PRINTIFY_API_KEY = "live", "test-key"
SPENT = []
app.budget.add_spend = lambda email, amt: SPENT.append((email, round(amt, 2)))


def py_order(oid, role="employee"):
    items, _e = app._price_items([py_line])
    o = app._mk_order("Swag & Apparel", oid, {"name": "Sam Test", "email": "sam@mms.com", "role": role},
                      "company", 1, [{"desc": "Items", "qty": "", "line": "$35.74"},
                                     {"desc": "Shipping (Printify)", "qty": "", "line": "$5.79"}],
                      CTX, dict(SHIP), "Sam Test", "placed", total="$41.53")
    o.update(items=items, _total_usd=41.53, printify_order_id="PFY-" + oid, printify_result={"status": 200})
    return o


CALLS = []
def fake_get(pid):
    """What Printify really reports (2026-12-17): a total with NO tax seconds after the order, the tax later."""
    CALLS.append(pid)
    if len(CALLS) < 3:
        return 200, {"status": "cost-calculation"}
    return 200, {"status": "on-hold", "total_price": 3574, "total_shipping": 579, "total_tax": 0 if len(CALLS) < 6 else 250}
printify.get_order = fake_get
o = py_order("SWAG-20261214-212633-001", role=config.ROLE_FSE)
app._send_receipts([o])
check("a live Printify bill still being calculated: the receipt WAITS for it, then goes out once",
      (len(SENT), len(CALLS) >= 3, os.path.exists(app._receipt_todo_path(o["oid"]))), (1, True, False))
check("...and a total that shows no tax YET is not taken as the final bill", len(CALLS), 7)
html = SENT[-1]["html"] if SENT else ""
check("...with Printify's real bill and its sales tax on its own line",
      ("$44.03" in html, "Sales tax (Printify)" in html, "$2.50" in html, "final bill was" in html), (True, True, True, False))
check("...and an FSE's budget carries the extra tax", SPENT, [("sam@mms.com", 2.5)])

SENT.clear(); CALLS.clear()
printify.get_order = lambda pid: (200, {"status": "cost-calculation"})
app.RECEIPT_WAIT = 0
o = py_order("SWAG-20261214-212633-002")
app._send_receipts([o])
html = SENT[-1]["html"] if SENT else ""
check("a vendor that never reports: the receipt still goes, marked NOT CONFIRMED, and ops is told",
      (len(SENT), "Not confirmed yet" in html, "Printify" in html, [a[0] for a in ALERTS]),
      (1, True, True, ["SWAG-20261214-212633-002"]))

# 2026-12-17: the receipt said $48.78, Printify charged $49.56. Its record was read 3 seconds
# after the order ("on-hold", tax 0) and taken as final.
REC = lambda **k: dict({"status": "on-hold", "total_price": 3570, "total_shipping": 1308, "total_tax": 0}, **k)
check("Printify's bill is final only in production, or with its tax AND unchanged since the last look",
      [printify.bill_final(REC()), printify.bill_final(REC(), 48.78), printify.bill_final(REC(total_tax=78), 48.78),
       printify.bill_final(REC(total_tax=78), 49.56), printify.bill_final(REC(sent_to_production_at="2026-12-17")),
       printify.bill_final({"status": "cost-calculation"}, 1)], [False, False, False, True, True, False])

SENT.clear(); ALERTS.clear()
printify.get_order = lambda pid: (200, {"status": "on-hold", "total_price": 3574, "total_shipping": 579, "total_tax": 0})
o = py_order("SWAG-20261217-212747-004")
o["lines"].append(app._est_tax_line("Printify", 2.5))
o.update(total="$44.03", _total_usd=44.03)
app._send_receipts([o])
html = SENT[-1]["html"] if SENT else ""
check("tax expected but never reported: the receipt keeps our estimate, marked NOT CONFIRMED, never $0 tax",
      ("$44.03" in html, "estimated" in html, "Not confirmed yet" in html, len(ALERTS)), (True, True, True, 1))
SENT.clear(); ALERTS.clear()
o = py_order("SWAG-20261217-212747-005")
app._send_receipts([o])
html = SENT[-1]["html"] if SENT else ""
check("no tax expected there (Oregon, clothing in Minnesota) and none billed: a normal receipt, no alarm",
      (len(SENT), "$41.53" in html, "Not confirmed" in html, ALERTS), (1, True, False, []))

SENT.clear(); ALERTS.clear()
config.PRINTIFY_MODE = "draft"
o = py_order("SWAG-20261214-212633-003")
app._send_receipts([o])
check("a test (draft) order never waits: nothing is billed", (len(SENT), "Not confirmed" in SENT[-1]["html"]), (1, False))

config.GELATO_MODE = "live"
g = {"payment": "company", "print_lines": [{"kind": "card"}], "_total_usd": 10.91, "total": "$10.91", "status": "placed",
     "lines": [{"desc": "Printing", "qty": "", "line": "$4.53"}, {"desc": "Shipping - Standard", "qty": "", "line": "$6.38"}],
     "gelato_charged": 11.68, "gelato_tax": 0.77}
d1 = app._settle_actual(g)
d2 = app._settle_actual(g)
check("Gelato's tax is named 'Sales tax (Gelato)', not 'final bill was above'",
      ([l["desc"] for l in g["lines"]], g["total"]), (["Printing", "Shipping - Standard", "Sales tax (Gelato)"], "$11.68"))
check("settling twice changes nothing the second time (no double lines, no double budget)", (d1, d2, len(g["lines"])), (0.77, 0, 3))
g2 = dict(g, gelato_charged=12.18, gelato_tax=0.77, lines=list(g["checkout_lines"]), _total_usd=10.91, total="$10.91")
for k in ("checkout_usd", "checkout_total", "checkout_lines"):
    g2.pop(k, None)
app._settle_actual(g2)
check("anything beyond the tax still gets its own 'final bill' line",
      [(l["desc"].split(" (")[0], l["line"]) for l in g2["lines"][2:]],
      [("Sales tax", "$0.77"), ("Vendor's final bill was above the price at checkout", "+$0.50")])
check("a Gelato order record gives its tax", (gelato.tax({"receipts": [{"type": "contract", "total": 10.91, "totalVat": 0.77}]}),
                                             gelato.charged({"receipts": [{"type": "contract", "total": 10.91, "totalVat": 0.77}]})),
      (0.77, 11.68))
(app._send, app._alert_ops, app._run_later, app.RECEIPT_POLL, app.RECEIPT_WAIT, printify.get_order,
 config.PRINTIFY_MODE, config.PRINTIFY_API_KEY, config.GELATO_MODE, app.budget.add_spend) = _saved

print("\n=== SALES TAX IS IN THE CART, NOT A SURPRISE ON THE RECEIPT ===")
# 2026-12-16: Gelato and Printify quote no sales tax, so a $130.97 cart would have billed
# about $139. salestax.py works the rate out from Printful's own estimates for that ZIP.
import salestax                                                       # noqa: E402
STATES = {"IA": (0.07, 0.07, False), "MN": (0.09025, 0.0, True), "IL": (0.105, 0.105, True), "OR": (0.0, 0.0, False)}
ESTS = []


def fake_est(items, rcpt, **k):
    """Printful's estimate, as it really behaves (checked live 2026-12-16)."""
    ESTS.append(rcpt)
    goods, clothing, taxed = STATES[rcpt["state_code"]]
    v, n = items[0]["variant_id"], items[0]["quantity"]
    sub, ship, r = (3.49 * n, 5.09 + (n - 1) * 0.99, goods) if v == salestax.COOLER else (10.37 * n, 5.35 + (n - 1), clothing)
    tax = round(r * (sub + (ship if taxed and r else 0)), 2)
    return 200, {"result": {"costs": {"shipping": ship, "tax": tax, "total": round(sub + ship + tax, 2)}}}


_saved = (printful.estimate_costs, config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY,
          printify.shipping_rates, gelato.quote, config.GELATO_MODE, config.GELATO_API_KEY)
at = lambda st, zip_: dict(SHIP, state=st, postCode=zip_)
check("test mode asks no vendor about tax", (salestax.rates(at("IA", "50309")), ESTS), (None, []))
printful.estimate_costs = fake_est
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY = "draft", "test-key"
salestax._mem.clear()
check("the rate is right where clothing or shipping is taxed differently",
      [salestax.rates(at(s, z)) for s, z in (("IA", "50309"), ("MN", "55343"), ("IL", "60606"), ("OR", "97205"))],
      [{"goods": 0.07, "clothing": 0.07, "shipping": False}, {"goods": 0.0902, "clothing": 0.0, "shipping": True},
       {"goods": 0.105, "clothing": 0.105, "shipping": True}, {"goods": 0.0, "clothing": 0.0, "shipping": False}])
check("it gives the two real bills to Des Moines to the cent (Printify $2.50, Gelato $0.77)",
      (salestax.printify_tax(at("IA", "50309"), 0, 35.74, 5.79), salestax.gelato_tax(at("IA", "50309"), 4.93, 5.98)), (250, 77))
check("Minnesota: clothing isn't taxed, and shipping only for the mug's share of the order "
      "(a real bill: $0.78; taxing all of the shipping gave $1.76)",
      abs(salestax.printify_tax(at("MN", "55343"), 6.40, 29.30, 13.08) - 78) <= 1, True)
n_est = len(ESTS)
salestax._mem.clear()
salestax.rates(at("IA", "50309"))
check("a ZIP is worked out once and remembered, even after a restart", len(ESTS), n_est)
check("the person's street is never sent for it", {e["address1"] for e in ESTS}, {"1 Main St"})

config.PRINTIFY_MODE, config.PRINTIFY_API_KEY = "draft", "test-key"
printify.shipping_rates = lambda lines, ship: ({"standard": 5.79, "priority": 14.39}, None)
IASHIP = at("IA", "50309")
tax_ = round(py_item * 0.07 + 1e-9, 2)
q = c.post("/api/quote/swag", json={"items": [py_line], "ship": IASHIP, "payment": "company"}).get_json()
check("the cart's Printify total has its sales tax in it, marked as an estimate",
      (q["total"], [(p["label"], p["amount"]) for p in q["parts"] if p["kind"] == "tax"], q["untaxed"]),
      (round(py_item + 5.79 + tax_, 2), [("Sales tax (Printify, estimated)", tax_)], []))

two = [line_for(app.SWAG_BY_ID["mm1014"]), line_for(app.SWAG_BY_ID["ev20"])]
q = c.post("/api/quote/swag", json={"items": two, "ship": IASHIP, "payment": "company"}).get_json()
one = c.post("/api/quote/swag", json={"items": [two[0], line_for(app.SWAG_BY_ID["cs418"])], "ship": IASHIP, "payment": "company"}).get_json()
check("a Printify polo + tumbler come from two print shops: the cart says two packages (two polos: one)",
      ([p["parcels"] for p in q["packages"]], [p["parcels"] for p in one["packages"]]), ([2], [1]))
check("...and so do the approval, the receipt and the Approvals page",
      app._delivery_rows({"packages": app._order_packages(q["packages"])})[0]["what"].endswith("(in 2 separate packages)"), True)

config.GELATO_MODE, config.GELATO_API_KEY = "draft", "test-key"
gelato.quote = lambda *a, **k: (200, {"quotes": [{"products": [{"price": 4.93}], "shipmentMethods": [
    {"shipmentMethodUid": "std", "name": "UPS", "type": "normal", "price": 5.98, "minDeliveryDays": 3, "maxDeliveryDays": 5},
    {"shipmentMethodUid": "exp", "name": "UPS Air", "type": "express", "price": 20.0, "minDeliveryDays": 1, "maxDeliveryDays": 2}]}]})
doc = {"type": "doc", "id": app.DOCS[0]["id"], "qty": 25} if hasattr(app, "DOCS") else {"type": "doc", "id": "doc2", "qty": 25}
q = c.post("/api/quote/print", json={"items": [doc], "ship": IASHIP}).get_json()
check("the print quote has Gelato's tax for EVERY shipping speed (it taxes shipping too)",
      (q["tax"], q["total"], [(o["uid"], o["tax"]) for o in q["options"]]), (0.77, 11.68, [("std", 0.77), ("exp", 1.75)]))

# From checkout to receipt: the vendor's own tax REPLACES the estimate, never adds to it.
base = [{"desc": "Printing", "qty": "", "line": "$4.93"}, {"desc": "Shipping", "qty": "", "line": "$5.98"}]


def billed(charged, tax, est=0.77, total=11.68):
    o = {"payment": "company", "print_lines": [{"kind": "doc"}], "_total_usd": total, "total": app._money(total), "status": "placed",
         "lines": base + [app._est_tax_line("Gelato", est)], "gelato_charged": charged, "gelato_tax": tax}
    d = app._settle_actual(o)
    return d, o["total"], [(l["desc"], l["line"]) for l in o["lines"][2:]], app._settle_actual(o)


check("tax as estimated: same total, one tax line, no longer called estimated",
      billed(11.68, 0.77), (0, "$11.68", [("Sales tax (Gelato)", "$0.77")], 0))
check("tax a cent off: the receipt shows the vendor's cents, and nothing looks like an overcharge",
      billed(11.69, 0.78), (0.01, "$11.69", [("Sales tax (Gelato)", "$0.78")], 0))
check("the vendor charged no tax at all: the estimate comes off", billed(10.91, 0.0), (-0.77, "$10.91", [], 0))
check("the vendor billed more than its tax explains: that part still gets its own line",
      [x[1] for x in billed(12.18, 0.77)[2]], ["$0.77", "+$0.50"])
check("not billed yet: the estimate stays, and says it is one",
      billed(None, None), (0, "$11.68", [("Sales tax (Gelato, estimated)", "$0.77")], 0))

printful.estimate_costs = lambda *a, **k: (500, {"error": "down"})
salestax._mem.clear()
NOSHIP = at("IA", "52240")
q = c.post("/api/quote/swag", json={"items": [py_line], "ship": NOSHIP, "payment": "company"}).get_json()
check("no rate available: the order isn't blocked, and the cart is told which vendor's tax is missing",
      (q["ok"], q["total"], q["untaxed"]), (True, round(py_item + 5.79, 2), ["Printify"]))
check("...the order says so too, and the real tax still replaces that line",
      (app._est_tax_line("Gelato", None)["desc"], billed(11.68, 0.77, est=None, total=10.91)),
      ("Sales tax (Gelato) - added after ordering, not in this total", (0.77, "$11.68", [("Sales tax (Gelato)", "$0.77")], 0)))
salestax._mem.clear()
(printful.estimate_costs, config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY,
 printify.shipping_rates, gelato.quote, config.GELATO_MODE, config.GELATO_API_KEY) = _saved

print("\n=== TIMES ARE MMS LOCAL TIME ===")
check("an order number's UTC time shows as Central time",
      (app._when("PRNT-20261214-222228-087"), app._when("X-20260715-170000-001")),
      ("Dec 14, 2026 at 4:22 PM CST", "Jul 15, 2026 at 12:00 PM CDT"))
check("an approved order's receipt says when it was requested AND when it was approved",
      app._placed_facts({"oid": "PRNT-20261214-222228-087", "decided_at": "2026-12-14T23:28:50"}),
      [("Requested", "Dec 14, 2026 at 4:22 PM CST"), ("Approved", "Dec 14, 2026 at 5:28 PM CST")])
check("new order numbers are UTC, whatever the server's clock zone",
      abs((app._utcnow() - datetime.datetime.strptime(app._oid("T")[2:17], "%Y%m%d-%H%M%S")).total_seconds()) < 5, True)

print("\n=== TESTING TOOLS ARE HIDDEN UNTIL SWITCHED ON ===")
# Jayce, 2026-12-14: "remove the switch between FSE/EMPLOYEE/MANAGER at the top unless I
# press something hidden somewhere that only I can find ... I obv need to retain admin access"
config.ROLE_PREVIEW_EMAILS.add("previewer@mms.com")
as_user("previewer@mms.com", config.ROLE_MANAGER, "Real Person")
with c.session_transaction() as s_:
    for k in ("admin_tools", "role_override", "act_as"):
        s_.pop(k, None)                           # a fresh sign-in: nothing switched on
page = c.get("/").get_data(as_text=True)
check("switched off (the default): no View-as switch and no 'Test as another person'",
      ('aria-label="Role preview' in page, 'action="/actas"' in page), (False, False))
c.get("/setrole/employee")
with c:
    c.get("/health"); ME = app.auth.current_user()
check("...and a role preview can't be switched on behind its back", ME["role"], config.ROLE_MANAGER)
check("the hidden way in is in your pages only (double-click the bottom logo)", "location.href='/admin/tools'" in page, True)
TT = app._decide_token("previewer@mms.com", "admintools")
c.post("/admin/tools", data={"on": "1", "t": "forged"})
with c.session_transaction() as s:
    check("a forged form changes nothing", s.get("admin_tools"), None)
r = c.post("/admin/tools", data={"on": "1", "t": TT, "next": "/"})
page = c.get("/").get_data(as_text=True)
check("switched on: the View-as switch and 'Test as another person' appear",
      (r.status_code, 'aria-label="Role preview' in page, 'action="/actas"' in page), (303, True, True))
c.get("/setrole/employee")
with c.session_transaction() as s:
    s["act_as"] = {"email": "standin@mms.com", "name": "Stand In", "manager_email": "b@mms.com"}
c.post("/admin/tools", data={"on": "0", "t": TT, "next": "/"})
with c:
    c.get("/health"); ME = app.auth.current_user()
check("switched off again: back to your real role, not acting as anyone",
      (ME["role"], ME["email"], ME.get("acting_as"), ME.get("admin_tools")), (config.ROLE_MANAGER, "previewer@mms.com", None, False))
as_user("other@mms.com", config.ROLE_EMPLOYEE, "Not Allowed")
page = c.get("/").get_data(as_text=True)
check("nobody else can open it or sees the way in",
      (c.get("/admin/tools").status_code, "/admin/tools" in page), (404, False))
config.ROLE_PREVIEW_EMAILS.discard("previewer@mms.com")

print("\n" + ("ALL LAUNCH-SAFETY CHECKS PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
sys.exit(1 if FAILS else 0)
