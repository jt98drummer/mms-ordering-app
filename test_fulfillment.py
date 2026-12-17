"""Hands-off fulfillment guarantees — run after ANY change to checkout,
approvals, shipping or the vendor clients.

    DATA_DIR=/tmp/ft MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_fulfillment.py

Offline: Gelato's quote + order calls are stubbed with the REAL shape of a live
quote (captured 2026-11-16, 250 cards + 25 sheets to Mendota Heights, MN).

Locks in:
  * the orderer picks the shipping speed, and the order uses EXACTLY that method
  * a pick that is no longer offered is refused (never silently swapped)
  * a vendor rejection is never reported as "placed": no receipt, ops alerted,
    lines stay in the cart; in a mixed cart the placed half is reported honestly
  * an approval link can only place an order once (double-click safe), and a
    vendor rejection on approval accrues no budget
  * /files serves ONLY business-card PDFs — never order records
  * personal card: the EMPLOYEE pays everything — the vendor's exact charge
    (items, shipping, fees, sales tax) + the card fee; MMS nets the vendor
    charge; overpayment is refunded, a shortfall alerts ops; with no Stripe
    and a live vendor the option is refused/hidden (never a free order on MMS)
"""
import os, sys, json, threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAIL_MODE", "off")
os.environ.setdefault("GELATO_MODE", "dry")
os.environ.setdefault("PRINTFUL_MODE", "dry")

import app, budget, config, gelato                                # noqa: E402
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


SHIP = {"firstName": "J", "lastName": "T", "addressLine1": "1501 42nd St",
        "city": "West Des Moines", "state": "IA", "postCode": "50266",
        "country": "US", "email": "j@x.com", "phone": "5155551234"}
CTX = {"purpose": "Sales \u2013 Customer visit / gift", "recipient": "ACME", "justification": "why"}
CARD = {"type": "card", "name": "Jane Doe", "title": "AE", "email": "j@x", "phone": "5", "qty": 250}
DOC = {"type": "doc", "id": "doc1", "qty": 25}
# the logo the store offers for this colour today (standard or 75th-anniversary edition)
TEE = {"type": "swag", "id": "ap3", "color": "Navy", "size": "L", "qty": 1,
       "logo": app.branding.item_logo_options(app.SWAG_BY_ID["ap3"], "Navy")[0]}

# Real live-quote shipment methods (2026-11-16).
LIVE_METHODS = [
    {"type": "normal", "name": "USPS Ground Advantage", "price": 7.96, "minDeliveryDays": 7, "maxDeliveryDays": 9,
     "shipmentMethodUid": "usps_ground_advantage", "minDeliveryDate": "2026-11-25", "maxDeliveryDate": "2026-11-27"},
    {"type": "express", "name": "USPS Priority Mail Standard", "price": 10.22, "minDeliveryDays": 4, "maxDeliveryDays": 7,
     "shipmentMethodUid": "usps_priority_mail_standard", "minDeliveryDate": "2026-11-20", "maxDeliveryDate": "2026-11-25"},
    {"type": "normal", "name": "UPS Ground Commercial", "price": 11.34, "minDeliveryDays": 7, "maxDeliveryDays": 7,
     "shipmentMethodUid": "ups_ground_commercial"},
    {"type": "normal", "name": "UPS Surepost", "price": 11.47, "minDeliveryDays": 7, "maxDeliveryDays": 8,
     "shipmentMethodUid": "ups_surepost"},
    {"type": "normal", "name": "UPS Ground Residential", "price": 15.18, "minDeliveryDays": 4, "maxDeliveryDays": 7,
     "shipmentMethodUid": "ups_ground_residential"},
    {"type": "express", "name": "UPS 2 Day", "price": 25.54, "minDeliveryDays": 4, "maxDeliveryDays": 4,
     "shipmentMethodUid": "ups_2_day", "minDeliveryDate": "2026-11-20", "maxDeliveryDate": "2026-11-20"},
    {"type": "express", "name": "USPS Priority Mail Express", "price": 35.36, "minDeliveryDays": 4, "maxDeliveryDays": 7,
     "shipmentMethodUid": "usps_priority_mail_express"},
]
QUOTE = {"quotes": [{"currency": "USD", "products": [{"price": 40.83}, {"price": 17.50}],
                     "shipmentMethods": LIVE_METHODS}]}

PLACED = []          # every Gelato create_order payload
GELATO_REPLY = {"v": (201, {"id": "gel-123"})}
gelato.quote = lambda *a, **k: (200, json.loads(json.dumps(QUOTE)))


def _fake_create(payload):
    PLACED.append(payload)
    return GELATO_REPLY["v"]


gelato.create_order = _fake_create
ALERTS = []
_real_alert = app._alert_ops
app._alert_ops = lambda o, what, detail, placed=False: ALERTS.append((o.get("oid"), what))
MAILS = []          # every email the app sends: {subject, html, to, cc}
RECEIPTS = []       # subjects of receipt emails only


def _fake_mail(subject, html, to, cc=None, bcc=None, sender=None, images=None):
    MAILS.append({"subject": subject, "html": html, "to": list(to or []), "cc": list(cc or []),
                  "images": list(images or [])})
    if subject.startswith(("[MMS Order] ", "[MMS Receipt]")) and "not approved" not in subject:
        RECEIPTS.append(subject)
    return True, "sent"


app.graph.send_mail = _fake_mail


def mails_to(addr):
    return [m for m in MAILS if addr in m["to"]]


def as_user(email, role):
    with c.session_transaction() as s:
        s["user"] = {"name": email.split("@")[0], "email": email, "initials": "X",
                     "role": role, "manager_email": "mgr@mms.com"}
        s.pop("role_override", None)


def co(items, ship_method=None, payment="company"):
    r = c.post("/api/checkout", json={"items": items, "context": CTX, "payment": payment,
                                      "ack_not_reimbursable": True, "ship": SHIP,
                                      "ship_method": ship_method})
    return r.status_code, r.get_json()


def client_as(email, role="manager"):
    """A separate browser signed in as someone else (the approver), so the
    orderer's own session in `c` is left alone."""
    cl = app.app.test_client()
    with cl.session_transaction() as s:
        s["user"] = {"name": email.split("@")[0].title(), "email": email, "initials": "X",
                     "role": role, "manager_email": "boss@mms.com"}
    return cl


def decide(key, action="approve", who="mgr@mms.com", reason="", cl=None, role="manager"):
    """Press Approve / Reject on the Approvals page, as `who`."""
    cl = cl or client_as(who, role)
    return cl.post("/approvals/%s/decide" % key,
                   data={"t": app._decide_token(who, key), "action": action, "reason": reason})


def status_of(oid):
    return (app._load_pending(oid) or {}).get("status")


print("\n=== SHIPPING OPTIONS from a real Gelato quote ===")
opts = gelato.shipping_options(LIVE_METHODS)
check("three clear choices", [o["label"] for o in opts], ["Standard", "Expedited", "Fastest"])
check("standard = cheapest ground", opts[0]["uid"], "usps_ground_advantage")
check("expedited = cheapest express", opts[1]["uid"], "usps_priority_mail_standard")
check("fastest = earliest arrival", opts[2]["uid"], "ups_2_day")
check("cheapest first", [o["price"] for o in opts], sorted(o["price"] for o in opts))
dom = gelato.shipping_options([
    {"type": "normal", "name": "A", "price": 5, "maxDeliveryDays": 5, "shipmentMethodUid": "a"},
    {"type": "express", "name": "B", "price": 9, "maxDeliveryDays": 6, "shipmentMethodUid": "b"}])
check("an option that is pricier AND slower is dropped", [o["uid"] for o in dom], ["a"])

as_user("fse@mms.com", "fse")
q = c.post("/api/quote/print", json={"items": [CARD, DOC], "ship": SHIP}).get_json()
check("quote defaults to standard", q.get("method_uid"), "usps_ground_advantage")
check("quote total = print + standard shipping", q.get("total"), round(40.83 + 17.50 + 7.96, 2))
q = c.post("/api/quote/print", json={"items": [CARD, DOC], "ship": SHIP,
                                     "ship_method": "ups_2_day"}).get_json()
check("quote honours a picked speed", (q.get("method_uid"), q.get("shipping")), ("ups_2_day", 25.54))

print("\n=== ORDER USES EXACTLY THE PICKED SHIPPING ===")
PLACED.clear(); RECEIPTS.clear()
st, j = co([CARD, DOC], ship_method="ups_2_day")
check("FSE print order placed", (st, [o["status"] for o in j.get("orders", [])]), (200, ["placed"]))
check("Gelato got the picked method", PLACED[-1]["shipmentMethodUid"] if PLACED else None, "ups_2_day")
check("receipt sent for a placed order", len(RECEIPTS), 1)
st, j = co([CARD], ship_method=None)
check("no pick -> standard method sent", PLACED[-1]["shipmentMethodUid"], "usps_ground_advantage")
n = len(PLACED)
st, j = co([CARD], ship_method="pigeon_post")
check("a pick that's no longer offered is refused", st, 409)
check("...and nothing was sent to the printer", len(PLACED), n)

print("\n=== VENDOR REJECTION IS NEVER 'PLACED' ===")
GELATO_REPLY["v"] = (400, {"error": "file could not be downloaded"})
RECEIPTS.clear(); ALERTS.clear()
st, j = co([CARD, DOC])
check("print rejection -> checkout fails", (st, j.get("ok")), (502, False))
check("no receipt to accounting", RECEIPTS, [])
check("ops alerted", [w for _, w in ALERTS], ["Gelato"])
budget._save({})
st, j = co([CARD, TEE])
check("mixed cart: printer rejection stops BEFORE swag", (st, budget.spent("fse@mms.com")), (502, 0.0))
GELATO_REPLY["v"] = (201, {"id": "gel-456"})

# print OK, swag vendor down -> print reported placed, swag reported failed + kept
_real_fulfill = app._fulfill_swag
app._fulfill_swag = lambda o: (_ for _ in ()).throw(RuntimeError("vendor down"))
budget._save({}); RECEIPTS.clear(); ALERTS.clear()
st, j = co([CARD, TEE])
check("mixed: response ok (print went through)", (st, j.get("ok")), (200, True))
check("mixed: print placed, swag failed",
      sorted((o["kind"], o["status"]) for o in j.get("orders", [])),
      [("print", "placed"), ("swag", "failed")])
check("mixed: swag lines flagged to stay in cart", j.get("failed_kinds"), ["swag"])
check("mixed: failed swag refunded the budget", budget.spent("fse@mms.com"), 0.0)
check("mixed: only the print half got a receipt", len(RECEIPTS), 1)
check("mixed: ops alerted about swag", len(ALERTS), 1)
app._fulfill_swag = _real_fulfill

print("\n=== APPROVALS: once only, honest on failure ===")
as_user("emp@mms.com", "employee")
st, j = co([dict(CARD, qty=100)], ship_method="usps_priority_mail_standard")
oid, key = j["orders"][0]["order_id"], j.get("approval_key")
check("employee print order pending", j["orders"][0]["status"], "pending")
PLACED.clear()
results = []
ts = [threading.Thread(target=lambda: results.append(decide(key).headers.get("Location", ""))) for _ in range(4)]
[t.start() for t in ts]; [t.join() for t in ts]
check("4 simultaneous approve clicks -> exactly ONE Gelato order", len(PLACED), 1)
check("approved order kept the picked shipping", PLACED[0]["shipmentMethodUid"] if PLACED else None,
      "usps_priority_mail_standard")
check("one click placed it, the other three did nothing",
      sorted(r.endswith("/approvals?done=" + key) for r in results), [False, False, False, True])
r = decide(key, "reject")
check("reject after approve is refused", (r.headers.get("Location", "").endswith("done=" + key), status_of(oid)),
      (False, "placed"))

# approved FSE over-budget swag where the vendor rejects -> no budget accrual
as_user("fse2@mms.com", "fse")
budget._save({})
st, j = co([dict(TEE, qty=30)])
sw = next(o for o in j["orders"] if o["kind"] == "swag")
check("over-budget swag pending", sw["status"], "pending")
app._fulfill_swag = lambda o: (_ for _ in ()).throw(RuntimeError("vendor down"))
ALERTS.clear()
mc = client_as("mgr@mms.com")
r = decide(j["approval_key"], cl=mc)
page = mc.get(r.headers.get("Location", "/approvals")).get_data(as_text=True)
check("approver told it was NOT placed", "NOT placed" in page and "couldn" in page, True)
check("failed approval accrues no budget", budget.spent("fse2@mms.com"), 0.0)
check("ops alerted on failed approval", len(ALERTS), 1)
check("order marked failed", status_of(sw["order_id"]), "failed")
app._fulfill_swag = _real_fulfill

print("\n=== ONLY THE APPROVER DECIDES: never the orderer, never a stranger ===")
as_user("emp10@mms.com", "employee")
st, j = co([dict(CARD, qty=100)])
oid, key = j["orders"][0]["order_id"], j["approval_key"]
PLACED.clear()
own = decide(key, who="emp10@mms.com", role="employee")
other = decide(key, who="mgr2@mms.com")
forged = client_as("mgr@mms.com").post("/approvals/%s/decide" % key, data={"t": "0" * 24, "action": "approve"})
check("the orderer can't approve their own order, another manager can't, a forged form does nothing",
      (len(PLACED), status_of(oid), forged.headers.get("Location", "").endswith("msg=expired")), (0, "pending", True))
listed = lambda who, role="manager": ("/approvals/%s/decide" % key) in client_as(who, role).get("/approvals").get_data(as_text=True)
check("only the approver's Approvals page lists it",
      (listed("mgr@mms.com"), listed("mgr2@mms.com"), listed("emp10@mms.com", "employee")), (True, False, False))
pg = client_as("emp10@mms.com", "employee").get("/approvals?order=%s&do=approve" % key).get_data(as_text=True)
check("the orderer opening the link is told it's their own request", "your own request" in pg, True)
check("the approver sees an Approvals link with a count in the menu",
      'href="/approvals"' in client_as("mgr@mms.com").get("/").get_data(as_text=True), True)
old = c.get("/approve/%s/%s" % (oid, "0" * 16))
oldp = c.post("/reject/%s/%s" % (oid, "0" * 16))
check("an old email's Approve / Reject link only opens the Approvals page, it never acts",
      (old.status_code, old.headers.get("Location", "").endswith("/approvals?order=%s&do=approve" % oid),
       oldp.status_code, oldp.headers.get("Location", "").endswith("/approvals?order=%s&do=reject" % oid),
       len(PLACED), status_of(oid)), (303, True, 303, True, 0, "pending"))
_saved_backup = set(config.APPROVAL_BACKUP_EMAILS)
config.APPROVAL_BACKUP_EMAILS = {"backup@mms.com"}
decide(key, who="backup@mms.com")
check("a backup approver (APPROVAL_BACKUP_EMAILS) can approve", (len(PLACED), status_of(oid)), (1, "placed"))
check("...and the order records THEM as the approver, not the manager it was sent to",
      (app._load_pending(oid) or {}).get("approver"), "backup@mms.com")
as_user("backup@mms.com", "employee")
st, j = co([dict(CARD, qty=100)])
check("a backup approver's OWN order still goes to someone else",
      (app._load_pending(j["approval_key"]) or {}).get("approver_pending") not in ("backup@mms.com", None), True)
k2 = j["approval_key"]
decide(k2, who="backup@mms.com")
check("...and they can't approve it themselves", status_of(j["orders"][0]["order_id"]), "pending")
config.APPROVAL_BACKUP_EMAILS = _saved_backup
check("a manager's order never goes to the manager themselves",
      app.approver_for({"email": "mgr@mms.com", "role": config.ROLE_MANAGER, "manager_email": "mgr@mms.com"})
      != "mgr@mms.com", True)

print("\n=== /files SERVES ONLY BUSINESS-CARD PDFs ===")
pdfs = sorted(f for f in os.listdir(config.PRINT_DIR) if f.endswith(".pdf"))
check("card PDFs land on the persistent print dir", len(pdfs) > 0, True)
check("card PDF names are unguessable", all(len(f.rsplit("-", 1)[-1]) == 16 for f in pdfs), True)
if pdfs:
    check("a card PDF is downloadable (Gelato fetches it)", c.get("/files/" + pdfs[0]).status_code, 200)
rec = sorted(os.listdir(config.ORDERS_DIR))
check("order records are written privately", len(rec) > 0, True)
check("order record NOT reachable via /files", c.get("/files/" + rec[0]).status_code, 404)
check("no path traversal via /files", c.get("/files/..%2Fpending%2Fx.json").status_code, 404)
check("outbox mail NOT reachable via /files", c.get("/files/outbox/x.html").status_code, 404)
check("order log lives on the persistent disk",
      os.path.dirname(os.path.abspath(app.ORDER_LOG)), os.path.abspath(config.DATA_DIR))

print("\n=== WHAT WE SHOW == WHAT THE CARD IS CHARGED ===")
# Gelato bills order-level surcharges on top of the carrier rate (live quotes:
# $0.40 carrier surcharge everywhere, +$7.26 territory surcharge to Alaska).
SUR = json.loads(json.dumps(QUOTE))
SUR["quotes"][0]["carrierSurcharge"] = {"title": "Carrier-imposed surcharge", "price": 0.4, "currency": "USD"}
SUR["quotes"][0]["territorySurcharge"] = {"title": "Shipping surcharge", "price": 7.26, "currency": "USD"}
gelato.quote = lambda *a, **k: (200, json.loads(json.dumps(SUR)))
as_user("fse@mms.com", "fse")
q = c.post("/api/quote/print", json={"items": [CARD, DOC], "ship": SHIP}).get_json()
check("surcharges are included in shipping", q.get("shipping"), round(7.96 + 0.40 + 7.26, 2))
check("...and in every shipping option", [o["price"] for o in q.get("options", [])],
      [round(p + 7.66, 2) for p in (7.96, 10.22, 25.54)])
check("...and in the total", q.get("total"), round(40.83 + 17.50 + 7.96 + 7.66, 2))
gelato.quote = lambda *a, **k: (200, json.loads(json.dumps(QUOTE)))

# ---------- Personal card: the EMPLOYEE pays everything, MMS nothing (Jayce 2026-11-17) ----------
print("\n=== PERSONAL CARD: THE EMPLOYEE PAYS EVERYTHING ===")
import stripe_pay, printful                                        # noqa: E402
SESS, REFUNDS, ESTIMATES, PF_ORDERS = [], [], [], []
# Real shape of Printful's /orders/estimate-costs (live 2026-11-17, Des Moines IA).
# Printful returns these as strings on orders and as floats on estimates; both are handled.
EST = {"tee2": {"currency": "USD", "subtotal": "23.84", "discount": "0.00", "shipping": "7.84",
                "digitization": "0.00", "additional_fee": "0.00", "fulfillment_fee": "0.00",
                "retail_delivery_fee": "0.00", "tax": "2.21", "vat": "0.00", "total": "33.89"},
       "cap": {"currency": "USD", "subtotal": 18.25, "discount": 0.0, "shipping": 5.09,
               "digitization": 6.5, "additional_fee": 0.0, "fulfillment_fee": 0.0,
               "retail_delivery_fee": 0.0, "tax": 1.74, "vat": 0.0, "total": 31.58}}
ESTV = {"v": (200, {"code": 200, "result": {"costs": EST["tee2"]}})}
PFV = {"v": None}          # what Printful says it charged when the order is created (None = the quote)


def _fake_estimate(items, rcpt):
    ESTIMATES.append((items, rcpt))
    return ESTV["v"]


def _fake_pf_create(items, rcpt, external_id=None):
    PF_ORDERS.append((items, rcpt))
    total = PFV["v"] if PFV["v"] is not None else ESTV["v"][1]["result"]["costs"]["total"]
    return 200, {"code": 200, "result": {"id": 999, "costs": {"total": str(total)}}}


class _Sess:
    @staticmethod
    def create(**kw):
        SESS.append(kw)
        return type("S", (), {"url": "https://checkout.stripe.test/x", "id": "cs_test"})()


class _Ref:
    @staticmethod
    def create(**kw):
        REFUNDS.append(kw)
        return type("R", (), {"id": "re_1"})()


_saved = (stripe_pay.enabled, stripe_pay._client, printful.estimate_costs, printful.create_order,
          printful.resolve_variant, config.PRINTFUL_ENABLED)
stripe_pay.enabled = lambda: True
stripe_pay._client = lambda: type("C", (), {"checkout": type("K", (), {"Session": _Sess}), "Refund": _Ref})()
printful.estimate_costs, printful.create_order = _fake_estimate, _fake_pf_create
printful.resolve_variant = lambda pid, color, size: 4012
config.PRINTFUL_ENABLED = True


def stripe_total(kw):
    return sum(l["price_data"]["unit_amount"] * l["quantity"] for l in kw["line_items"])


def stripe_names(kw):
    return [l["price_data"]["product_data"]["name"] for l in kw["line_items"]]


def paid(oid, pi):
    return app._finalize_paid(oid, {"id": "cs_test", "payment_status": "paid", "payment_intent": pi})


as_user("fse@mms.com", "fse")
budget._save({})
SHIP2 = dict(SHIP, addressLine2="Suite 200")
RECEIPTS.clear()
j = c.post("/api/checkout", json={"items": [dict(TEE, qty=2)], "context": CTX, "payment": "personal",
                                  "ack_not_reimbursable": True, "ship": SHIP2}).get_json()
sw = next((o for o in j.get("orders", []) if o.get("checkout_url")), {})
kw = SESS[-1] if SESS else {"line_items": []}
check("Stripe lines: items, shipping, sales tax, card processing fee",
      stripe_names(kw), ["Items", "Shipping", "Sales tax", "Card processing fee"])
check("...items/shipping/tax are the VENDOR's exact numbers, not the catalog's",
      [l["price_data"]["unit_amount"] for l in kw["line_items"]][:3], [2384, 784, 221])
check("...Stripe total == the total shown to the employee", "$%.2f" % (stripe_total(kw) / 100), sw.get("total"))
check("...== the vendor's charge + the card fee", stripe_total(kw), 3389 + 133)
check("after Stripe's 2.9% + 30c, MMS nets at least the vendor's charge",
      stripe_total(kw) - round(stripe_total(kw) * 0.029 + 30) >= 3389, True)
check("the quote used the SAME address, suite included",
      (ESTIMATES[-1][1].get("address2"), ESTIMATES[-1][1].get("zip")) if ESTIMATES else None, ("Suite 200", "50266"))
check("nothing ordered and no receipt before the employee pays", (PF_ORDERS, RECEIPTS), ([], []))

q = c.post("/api/quote/swag", json={"items": [dict(TEE, qty=2)], "ship": SHIP2}).get_json()
check("cart quote == what Stripe charges", round(q.get("total", 0) * 100), stripe_total(kw))
check("cart quote lists the same parts", [p["label"] for p in q.get("parts", [])], stripe_names(kw))


def _nets_ok(a):                       # a = vendor charge in cents
    g = a + round(app._card_fee(a / 100.0) * 100)
    return 0 <= g - round(g * 0.029 + 30) - a <= 2


check("card fee: MMS nets the vendor's charge (within 2c) for every amount $0.50-$2,000",
      [a for a in range(50, 200001, 37) if not _nets_ok(a)], [])

MAILS.clear(); RECEIPTS.clear(); ALERTS.clear()
paid(sw.get("order_id"), "pi_123")
check("after payment: Printful gets exactly the items + address that were quoted",
      PF_ORDERS[-1] == ESTIMATES[-1] if PF_ORDERS else False, True)
check("vendor charged exactly the quote -> no refund, no alert", (REFUNDS, ALERTS), ([], []))
rc = [m for m in MAILS if m["subject"].startswith("[MMS Receipt]")]
check("ONE receipt, emailed TO the employee", [m["to"] for m in rc], [["fse@mms.com"]])
check("...and NOT to accounting: it's their own purchase (Jayce, 2026-12-08)",
      rc[0]["cc"] if rc else None, [])
check("...with no purpose or justification on it",
      any(x in (rc[0]["html"] if rc else "") for x in ("Justification", "Purpose", "Personal use")), False)
h = rc[0]["html"] if rc else ""
check("...itemizes sales tax + card fee and the total charged to their card",
      all(x in h for x in ("Sales tax", "Card processing fee", "Charged to your card", "$35.22")), True)
check("...says it's the full amount, not 'before sales tax'",
      ("MMS pays none of it" in h, "before sales tax" in h), (True, False))
check("...NOT reimbursable + carries the card payment ref", "NOT reimbursable" in h and "pi_123" in h, True)

# Embroidery: Printful's one-time setup fee is part of what the employee pays.
_cap = app.SWAG_BY_ID["ap10"]
_cc = _cap["colors"][0]
CAP = {"type": "swag", "id": "ap10", "color": _cc, "size": (_cap.get("sizes") or [""])[0], "qty": 1,
       "logo": app.branding.item_logo_options(_cap, _cc)[0]}
CAP_PAID = 3158 + round(app._card_fee(31.58) * 100)
ESTV["v"] = (200, {"code": 200, "result": {"costs": EST["cap"]}})
j = co([CAP], payment="personal")[1]
kw = SESS[-1]
check("embroidery: the vendor's setup fee is on the employee's charge",
      ("Embroidery setup (vendor fee)" in stripe_names(kw), stripe_total(kw)), (True, CAP_PAID))
cap_oid = next((o for o in j.get("orders", []) if o.get("checkout_url")), {}).get("order_id")

# The vendor charges LESS than quoted (e.g. setup fee waived): refund the difference automatically.
PFV["v"] = 25.08
MAILS.clear(); ALERTS.clear(); REFUNDS.clear()
paid(cap_oid, "pi_cap")
check("vendor charged LESS than quoted -> difference refunded to the employee automatically",
      [(r.get("payment_intent"), r.get("amount")) for r in REFUNDS], [("pi_cap", 650)])
check("...exactly once per order (idempotency key)",
      REFUNDS[0].get("idempotency_key") if REFUNDS else None, "mms-adjust-%s" % cap_oid)
h = next((m["html"] for m in MAILS if m["subject"].startswith("[MMS Receipt]")), "")
check("...receipt shows the refund and the lower total",
      ("Refund to your card" in h, "$%.2f" % ((CAP_PAID - 650) / 100) in h), (True, True))
paid(cap_oid, "pi_cap")
check("...a second payment confirmation refunds nothing more", len(REFUNDS), 1)

# The vendor charges MORE than quoted: never charge their card again silently -> ops.
j = co([CAP], payment="personal")[1]
oid2 = next((o for o in j.get("orders", []) if o.get("checkout_url")), {}).get("order_id")
PFV["v"] = 33.00
ALERTS.clear(); REFUNDS.clear()
paid(oid2, "pi_more")
check("vendor charged MORE than quoted -> ops alerted, nothing refunded",
      (len(ALERTS), REFUNDS), (1, []))
PFV["v"] = None

# A vendor discount lowers the items line (Stripe has no negative lines).
ESTV["v"] = (200, {"code": 200, "result": {"costs": dict(EST["tee2"], discount="2.00", total="31.89")}})
ch, _why = app._personal_charge(SHIP, [dict(TEE, qty=2)])
check("a vendor discount is passed on to the employee",
      (ch or {}).get("items"), 21.84)

# The vendor can't give the full cost (incl. tax): refuse BEFORE anything is placed.
ESTV["v"] = (500, {"error": "boom"})
n_pl, n_s = len(PLACED), len(SESS)
st, j = co([TEE], payment="personal")
check("no full quote from the vendor -> refused before ANYTHING is ordered or charged",
      (st, len(PLACED) - n_pl, len(SESS) - n_s), (502, 0, 0))
ESTV["v"] = (200, {"code": 200, "result": {"costs": EST["tee2"]}})
ch, _why = app._personal_charge(SHIP, [{"id": "sw2", "color": "White", "qty": 1}])
check("items whose vendor can't quote tax up front can't go on a personal card", ch, None)

(stripe_pay.enabled, stripe_pay._client, printful.estimate_costs, printful.create_order,
 printful.resolve_variant, config.PRINTFUL_ENABLED) = _saved

print("\n=== PERSONAL CARD WITHOUT STRIPE: never a free order paid by MMS ===")
MAILS.clear()
st, j = co([TEE], payment="personal")
check("test mode (vendors not live): demo order, receipt TO the employee",
      [m["to"] for m in MAILS if m["subject"].startswith("[MMS Receipt]")], [["fse@mms.com"]])
check("...and the cart offers 'My own card'", "PERSONAL='demo'" in c.get("/cart").get_data(as_text=True), True)
_mode, _key, _pc = config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, printful.create_order
PF_CALLS = []
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY = "live", (_key or "test-key")
printful.create_order = lambda *a, **k: PF_CALLS.append(a) or (200, {})
n_pl = len(PLACED)
st, j = co([TEE], payment="personal")
check("vendor LIVE but no Stripe -> refused before anything is ordered",
      (st, len(PLACED) - n_pl, PF_CALLS), (400, 0, []))
check("...and the cart hides 'My own card'", "PERSONAL='off'" in c.get("/cart").get_data(as_text=True), True)
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, printful.create_order = _mode, _key, _pc

print("\n=== THE MANAGER GETS EXACTLY ONE EMAIL PER CHECKOUT ===")
MGR = "mgr@mms.com"
as_user("emp9@mms.com", "employee")
MAILS.clear(); RECEIPTS.clear()
st, j = co([dict(CARD, qty=100), DOC, TEE])
m = mails_to(MGR)
check("employee, both vendors -> ONE approval email", len(m), 1)
_shown = lambda h: __import__("html").unescape(h)   # the text a mail client shows (& is &amp; in the HTML)
check("...listing BOTH vendor orders",
      bool(m) and "Business Cards & Documents" in _shown(m[0]["html"]) and "Swag & Apparel" in _shown(m[0]["html"]),
      True)
check("...with a combined total", bool(m) and "Combined total" in m[0]["html"], True)
check("...and says the total includes shipping, fees and tax", bool(m) and "shipping, fees &amp; tax included" in m[0]["html"], True)
check("no receipts while waiting for approval", RECEIPTS, [])
key = j.get("approval_key")
html_ = m[0]["html"].replace("&amp;", "&") if m else ""
check("...its ONE button, 'Approve / reject order', opens the Approvals page at this request",
      ('/approvals?order=%s"' % key in html_, "Approve / reject order" in html_, "&do=" in html_), (True, True, False))
# MMS mail goes through Microsoft Defender Safe Links: scanners OPEN the links in an email.
# Opening them, even signed in as the approver, must only SHOW the request.
PLACED.clear(); MAILS.clear(); RECEIPTS.clear()
_scan_fulfilled = []
app._fulfill_swag = lambda o: _scan_fulfilled.append(o["oid"]) or {}
mc = client_as(MGR)
seen = [mc.get(u_).get_data(as_text=True) for u_ in ("/approvals?order=%s" % key, "/approvals?order=%s&do=reject" % key)]
check("opening Approve + Reject places and rejects NOTHING",
      (len(PLACED), len(_scan_fulfilled), RECEIPTS, MAILS, sorted(status_of(o["order_id"]) for o in j["orders"])),
      (0, 0, [], [], ["pending", "pending"]))
form = 'action="/approvals/%s/decide"' % key
check("...the page shows who asked, what, and ONE Approve / Reject form for this request",
      [("emp9" in x, x.count(form), "Business cards" in x, any(w in x for w in ("T-Shirt", "Tee", "Bella")),
        'value="approve"' in x, 'value="reject"' in x) for x in seen],
      [(True, 1, True, True, True, True)] * 2)
app._fulfill_swag = _real_fulfill
PLACED.clear(); MAILS.clear(); RECEIPTS.clear()
fulfilled = []
app._fulfill_swag = lambda o: fulfilled.append(o["oid"]) or {}
r = decide(key, cl=mc)
page = mc.get(r.headers.get("Location", "/approvals")).get_data(as_text=True)
check("ONE approve click places the Gelato order", len(PLACED), 1)
check("...AND the swag order", len(fulfilled), 1)
check("...and sends ONE combined receipt", len(RECEIPTS), 1)
check("...that lists both vendor orders", bool(MAILS) and "This checkout made 2 orders" in MAILS[-1]["html"], True)
check("...and names the manager who pressed Approve", bool(MAILS) and MGR in MAILS[-1]["html"], True)
_banner = page.split('class="ap-banner', 1)[-1].split("</div>", 1)[0]
check("approver page says Approved", ("Approved and placed" in _banner, "NOT placed" in _banner), (True, False))
r2 = decide(key, cl=mc)
check("pressing Approve again does nothing",
      (r2.headers.get("Location", "").endswith("done=" + key), len(PLACED), len(fulfilled)), (False, 1, 1))
check("both orders are now placed", sorted(status_of(o["order_id"]) for o in j["orders"]), ["placed", "placed"])
check("...each recorded as approved by the manager who clicked",
      [(app._load_pending(o["order_id"]) or {}).get("approver") for o in j["orders"]], [MGR, MGR])
hist = mc.get("/approvals?tab=history").get_data(as_text=True)
check("...and it moves to the History tab: who, what, total, 'Approved', decided by 'You'",
      ('id="req-%s"' % key in hist, "emp9" in hist, 'class="st approved">Approved<' in hist, ">You<" in hist,
       "/approvals/%s/decide" % key in hist), (True, True, True, True, False))
check("...and is gone from Waiting for you", "/approvals/%s/decide" % key in mc.get("/approvals").get_data(as_text=True), False)
app._fulfill_swag = _real_fulfill

MAILS.clear()
st, j = co([TEE])
m = mails_to(MGR)
check("employee, swag only -> ONE email", len(m), 1)
check("...listing ONLY the swag order",
      bool(m) and "Swag & Apparel" in _shown(m[0]["html"]) and "Business Cards" not in m[0]["html"], True)
MAILS.clear()
st, j = co([dict(CARD, qty=100)])
m = mails_to(MGR)
check("employee, cards only -> ONE email listing only cards",
      (len(m), bool(m) and "Business Cards" in m[0]["html"] and "Swag" not in m[0]["html"]), (1, True))

MAILS.clear()
st, j = co([dict(CARD, qty=100), DOC, TEE])
MAILS.clear()
decide(j["approval_key"], "reject", reason="Not in this quarter's plan")
check("ONE reject click rejects both orders", sorted(status_of(o["order_id"]) for o in j["orders"]), ["rejected", "rejected"])
em = mails_to("emp9@mms.com")
check("...and the employee gets ONE 'not approved' email", len(em), 1)
check("...with the manager's reason", bool(em) and "Not in this quarter" in __import__("html").unescape(em[0]["html"]), True)
hist = client_as(MGR).get("/approvals?tab=history&order=%s" % j["approval_key"]).get_data(as_text=True)
check("...History shows it Rejected, with the reason, opened at that request",
      ('class="st rejected">Rejected<' in hist, "Not in this quarter" in __import__("html").unescape(hist),
       ('id="req-%s" open' % j["approval_key"]) in hist), (True, True, True))

print("\n=== THE APPROVALS TAB ===")
nav = lambda cl: 'href="/approvals"' in cl.get("/swag").get_data(as_text=True)
pv = app.app.test_client()
with pv.session_transaction() as s_:
    s_["user"] = {"name": "Preview", "email": "someone@mms.com", "initials": "P", "role": config.ROLE_EMPLOYEE,
                  "manager_email": "mgr@mms.com"}
    s_["role_override"] = config.ROLE_MANAGER
    s_["admin_tools"] = True                      # the testing tools are switched on
_saved_pv = set(config.ROLE_PREVIEW_EMAILS)
config.ROLE_PREVIEW_EMAILS = {"someone@mms.com"}
check("a manager sees the Approvals tab (also when previewing the Manager role)",
      (nav(client_as("newmgr@mms.com")), nav(pv)), (True, True))
config.ROLE_PREVIEW_EMAILS = _saved_pv
check("an employee who is nobody's approver doesn't", nav(client_as("emp55@mms.com", "employee")), False)
check("an approver with no Manager role in the store still does (Microsoft 365 says they're someone's manager)",
      nav(client_as("mgr@mms.com", "employee")), True)

print("\n=== HISTORY INCLUDES APPROVALS FROM BEFORE THE PAGE EXISTED ===")
old_oid = "PRNT-20261210-222822-280"
json.dump({"oid": old_oid, "store": "Business Cards & Documents", "status": "placed", "orderer": "Old Requester",
           "orderer_email": "oldreq@mms.com", "approver_pending": "mgr@mms.com", "approver": "mgr@mms.com",
           "print_lines": [{"kind": "card", "qty": 25, "emp": {"name": "Old Requester"}}], "items": [],
           "total": "$15.16", "lines": []}, open(os.path.join(config.PENDING_DIR, old_oid + ".json"), "w"))
mark = os.path.join(config.PENDING_DIR, "approvals-index.backfilled")
os.path.exists(mark) and os.remove(mark)
hist = client_as(MGR).get("/approvals?tab=history").get_data(as_text=True)
check("an order approved from the old email buttons shows in History as Approved",
      ('id="req-%s"' % old_oid in hist, "Old Requester" in hist, "25 business cards" in hist), (True, True, True))
check("...added once (the backfill doesn't run again)", os.path.exists(mark), True)

print("\n=== REHEARSING ALONE: approve your own request ONLY while nothing is live ===")
_saved_pv = set(config.ROLE_PREVIEW_EMAILS)
config.ROLE_PREVIEW_EMAILS = {"tester@mms.com"}
as_user("tester@mms.com", "employee")
PLACED.clear()
st, j = co([dict(CARD, qty=100)])
key, oid = j["approval_key"], j["orders"][0]["order_id"]
_mode = config.GELATO_MODE
config.GELATO_MODE, _gk = "live", config.GELATO_API_KEY
page = client_as("tester@mms.com", "employee").get("/approvals").get_data(as_text=True)
decide(key, who="tester@mms.com", role="employee")
check("a vendor is LIVE -> the tester can't approve their own order (not listed, form refused)",
      ("/approvals/%s/decide" % key in page, len(PLACED), status_of(oid)), (False, 0, "pending"))
config.GELATO_MODE = _mode
page = client_as("tester@mms.com", "employee").get("/approvals").get_data(as_text=True)
check("nothing live -> it's listed for them, marked as their own test request",
      ("/approvals/%s/decide" % key in page, "Test mode: this is your own request" in page), (True, True))
decide(key, who="tester@mms.com", role="employee")
check("...and approving it places it (in test mode), recorded as approved by the tester",
      (len(PLACED), status_of(oid), (app._load_pending(oid) or {}).get("approver")), (1, "placed", "tester@mms.com"))
as_user("notpreview@mms.com", "employee")
st, j = co([dict(CARD, qty=100)])
decide(j["approval_key"], who="notpreview@mms.com", role="employee")
check("anyone else still can't approve their own, even in test mode", status_of(j["orders"][0]["order_id"]), "pending")
config.ROLE_PREVIEW_EMAILS = _saved_pv

as_user("fse7@mms.com", "fse")
budget._save({"fse7@mms.com": {budget.period_key(): 249.0}})
MAILS.clear(); RECEIPTS.clear()
st, j = co([CARD, DOC, TEE])
check("FSE over budget: print places, swag waits",
      sorted((o["kind"], o["status"]) for o in j["orders"]), [("print", "placed"), ("swag", "pending")])
m = mails_to(MGR)
check("...manager gets ONE email, for the swag only",
      (len(m), bool(m) and "Swag" in m[0]["html"] and "Business Cards" not in m[0]["html"]), (1, True))
check("...accounting gets ONE receipt, for the print only", len(RECEIPTS), 1)

as_user("mgr2@mms.com", "manager")
MAILS.clear(); RECEIPTS.clear()
st, j = co([CARD, DOC, TEE])
check("manager, both vendors: ONE combined receipt", len(RECEIPTS), 1)
check("...no approval email at all", [x for x in MAILS if x["subject"].startswith("[MMS Approval]")], [])

print("\n=== CART SAYS ITS TOTAL IS WHAT THE VENDORS BILL ===")
check("cart page says the total is the vendors' full bill (the receipt's total)",
      "This is the total accounting" in c.get("/cart").get_data(as_text=True), True)

print("\n" + ("ALL FULFILLMENT CHECKS PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
sys.exit(1 if FAILS else 0)
