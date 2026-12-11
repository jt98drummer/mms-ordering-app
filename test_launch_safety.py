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
          printful.estimate_costs, printify.shipping_quote, printful.resolve_variant)
config.PRINTFUL_MODE = config.PRINTIFY_MODE = "draft"
config.PRINTFUL_API_KEY = config.PRINTIFY_API_KEY = "test-key"
# Printful's real estimate for the rehearsal order (PF194438067): embroidery fee + shipping
printful.estimate_costs = lambda items, rcpt: (200, {"result": {"costs": {
    "subtotal": "35.38", "shipping": "9.78", "digitization": "13.00", "tax": "0.00", "vat": "0", "total": "58.16"}}})
printify.shipping_quote = lambda lines, ship: (5.79, None)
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
 printful.estimate_costs, printify.shipping_quote, printful.resolve_variant) = _saved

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

print("\n" + ("ALL LAUNCH-SAFETY CHECKS PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
sys.exit(1 if FAILS else 0)
