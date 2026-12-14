"""Work-anniversary credit guarantees — run after ANY change to checkout,
the anniversary ledger or its emails.

    DATA_DIR=/tmp/at MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_anniversary.py

Locks in (Jayce 2026-11-20):
  * every role gets $75 in each work-anniversary MONTH (first one the hire month
    a year after hire), from the Microsoft 365 hire date; it opens on the 1st and
    closes at the end of the month (a 2-month window spans New Year)
  * USE IT OR LOSE IT: across any number of orders, then it's gone
  * the credit pays the ITEMS only; MMS covers shipping + tax on top; items over
    the remaining credit are refused before anything is placed
  * no manager approval, no personal card, never touches the FSE budget
  * the credit can't be overspent by concurrent orders, and is given back if the
    vendor rejects the order
  * accounting's receipt labels it an anniversary gift
  * the daily sweep emails "happy anniversary" once and "expiring soon" once,
    never twice, retries failures, and lists people with no hire date
"""
import os, sys, json, threading, datetime, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAIL_MODE", "off")
os.environ.setdefault("GELATO_MODE", "dry")
os.environ.setdefault("PRINTFUL_MODE", "dry")

import app, anniversary, budget, config, gelato, printful         # noqa: E402
# Offline: a test never asks a vendor for shipping speeds or production times (each test
# that needs them puts its own stand-in in place).
import printful as _pf_offline, printify as _py_offline              # noqa: E402
_pf_offline.shipping_rates = lambda items, rcpt: (0, {"error": "offline test"})
_py_offline.production_days = lambda bp, pp, fallback=None: fallback

D = datetime.date
c = app.app.test_client()
FAILS = []


def check(label, got, want):
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + label + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILS.append(label)


def reset_ledger():
    for p in (anniversary.STORE, config.HIRE_CACHE):
        try:
            os.remove(p)
        except OSError:
            pass


# ---------------- stubs: no network, no real orders, capture every email ----------------
TODAY = {"d": D(2026, 11, 20)}
anniversary._today = lambda: TODAY["d"]
HIRES = {}
anniversary.hire_date_for = lambda e: anniversary.parse_hire(HIRES.get((e or "").lower()))
PF = {"calls": [], "reply": None}


def _pf_create(items, rcpt, external_id=None):
    PF["calls"].append(items)
    return PF["reply"] or (0, {"mode": "dry"})


printful.create_order = _pf_create
printful.resolve_variant = lambda *a: 4012
config.PRINTFUL_ENABLED = True
gelato.quote = lambda *a, **k: (0, {"mode": "dry"})
gelato.create_order = lambda payload: (201, {"id": "gel-1"})
ALERTS = []
app._alert_ops = lambda o, what, detail, placed=False: ALERTS.append(o.get("oid"))
MAILS = []


def _fake_mail(subject, html, to, cc=None, bcc=None, sender=None, images=None):
    MAILS.append({"subject": subject, "html": html, "to": list(to or []), "cc": list(cc or []),
                  "images": list(images or [])})
    return True, "sent"


app.graph.send_mail = _fake_mail
anniversary.graph.send_mail = _fake_mail

SHIP = {"firstName": "J", "lastName": "T", "addressLine1": "1501 42nd St", "city": "West Des Moines",
        "state": "IA", "postCode": "50266", "country": "US", "email": "j@x.com", "phone": "5155551234"}
CTX = {"purpose": "Sales \u2013 Customer visit / gift", "recipient": "", "justification": "work anniversary"}
# the logo the store offers for this colour today (standard or 75th-anniversary edition)
TEE = {"type": "swag", "id": "ap3", "color": "Navy", "size": "L", "qty": 1,
       "logo": app.branding.item_logo_options(app.SWAG_BY_ID["ap3"], "Navy")[0]}
CARD = {"type": "card", "name": "Jane Doe", "title": "AE", "email": "j@x", "phone": "5", "qty": 100}
TEE_PRICE = app.SWAG_BY_ID["ap3"]["price"]


def as_user(email, role):
    with c.session_transaction() as s:
        s["user"] = {"name": "Pat " + email.split("@")[0], "email": email, "initials": "X",
                     "role": role, "manager_email": "mgr@mms.com"}


def co(items, payment="anniversary"):
    r = c.post("/api/checkout", json={"items": items, "context": CTX, "payment": payment,
                                      "ack_not_reimbursable": True, "ship": SHIP})
    return r.status_code, r.get_json() or {}


def left(email):
    st = anniversary.status(email, HIRES.get(email))
    return st and st["remaining"]


# =====================================================================
print("\n=== WHEN THE CREDIT IS OPEN (use it or lose it) ===")
W = anniversary.window
check("hired 2020-11-20: open from Nov 1 to Nov 30 (6 years)",
      (lambda w: (w["years"], w["start"], w["last_day"]))(W("2020-11-20", D(2026, 11, 20))),
      (6, D(2026, 11, 1), D(2026, 11, 30)))
check("...open on the 1st, before the exact anniversary date", bool(W("2020-11-20", D(2026, 11, 1))), True)
check("...still open on the last day of the month", bool(W("2020-11-20", D(2026, 11, 30))), True)
check("...GONE on Dec 1", W("2020-11-20", D(2026, 12, 1)), None)
check("...not open the day before the month", W("2020-11-20", D(2026, 10, 31)), None)
check("same key for everyone hired that month (one $75 per anniversary)",
      (W("2020-11-20", D(2026, 11, 5))["key"], W("2019-11-02", D(2026, 11, 5))["key"]), ("2026-11-01", "2026-11-01"))
check("December hire: Dec 1-31", (lambda w: (w["start"], w["last_day"]))(W("2018-12-20", D(2026, 12, 31))),
      (D(2026, 12, 1), D(2026, 12, 31)))
check("...and gone Jan 1", W("2018-12-20", D(2027, 1, 1)), None)
_wm = config.ANNIV_WINDOW_MONTHS
config.ANNIV_WINDOW_MONTHS = 2
check("2-month setting: a December window runs to Jan 31 (spans New Year)",
      (lambda w: w and (w["key"], w["last_day"]))(W("2018-12-20", D(2027, 1, 31))), ("2026-12-01", D(2027, 1, 31)))
check("...and is gone Feb 1", W("2018-12-20", D(2027, 2, 1)), None)
config.ANNIV_WINDOW_MONTHS = _wm
check("no credit in the year they were hired", W("2026-01-05", D(2026, 11, 20)), None)
check("first credit: the hire month a year later",
      (lambda w: w and (w["years"], w["start"]))(W("2025-12-20", D(2026, 12, 3))), (1, D(2026, 12, 1)))
check("Feb 29 hire -> all of February, leap year or not",
      (bool(W("2020-02-29", D(2027, 2, 28))), (lambda w: w and w["last_day"])(W("2020-02-29", D(2028, 2, 29)))),
      (True, D(2028, 2, 29)))
check("no hire date / future hire date -> no credit", (W(None), W("2030-01-01", D(2026, 11, 20))), (None, None))
check("Microsoft 365 hire date strings parse to the calendar date",
      [anniversary.parse_hire(v) for v in ("2019-03-15T00:00:00Z", "2019-03-15T05:00:00Z", "junk", "")],
      [D(2019, 3, 15), D(2019, 3, 15), None, None])

# =====================================================================
print("\n=== THE LEDGER CAN'T BE OVERSPENT ===")
reset_ledger()
k = "2026-11-01"
check("spend $50", anniversary.try_spend("a@mms.com", k, 50)[0], True)
check("then $30 more is refused (only $25 left) and nothing is taken",
      (anniversary.try_spend("a@mms.com", k, 30)[0], anniversary.spent("a@mms.com", k)), (False, 50.0))
check("exactly the last $25 is allowed", anniversary.try_spend("a@mms.com", k, 25), (True, 25.0, 0.0))
anniversary.release("a@mms.com", k, 25)
check("release gives it back", anniversary.spent("a@mms.com", k), 50.0)
reset_ledger()
oks = []
ts = [threading.Thread(target=lambda: oks.append(anniversary.try_spend("b@mms.com", k, 10)[0])) for _ in range(12)]
[t.start() for t in ts]
[t.join() for t in ts]
check("12 simultaneous $10 orders on $75 -> exactly 7 go through, $70 taken",
      (oks.count(True), anniversary.spent("b@mms.com", k)), (7, 70.0))
check("each anniversary is its own $75 (no carry-over)", anniversary.spent("b@mms.com", "2025-11-01"), 0.0)

# =====================================================================
print("\n=== CHECKOUT: ITEMS ON THE CREDIT, SHIPPING + TAX ON MMS, NO APPROVAL ===")
reset_ledger()
budget._save({})
EMP = "emp@mms.com"
HIRES[EMP] = "2020-11-20"
as_user(EMP, "employee")
MAILS.clear(); PF["calls"].clear()
st, j = co([dict(TEE, qty=2, price=0.01)])                 # a tampered client price is ignored
check("employee anniversary order places immediately",
      (st, [o["status"] for o in j.get("orders", [])]), (200, ["placed"]))
check("...with NO approval email to the manager",
      [m for m in MAILS if m["subject"].startswith("[MMS Approval]")], [])
check("...sent to the vendor", len(PF["calls"]), 1)
check("...the credit paid the ITEMS at the real price (not shipping, not the tampered price)",
      anniversary.spent(EMP, "2026-11-01"), round(2 * TEE_PRICE, 2))
o = next((x for x in j.get("orders", [])), {})
check("...the order total includes shipping, which MMS covers",
      float(o.get("total", "$0").strip("$")) > 2 * TEE_PRICE, True)
rc = [m for m in MAILS if m["subject"].startswith("[MMS Order]")]
check("accounting gets ONE receipt, labelled an anniversary gift",
      ([m["to"] for m in rc], bool(rc) and "Anniversary gift" in rc[0]["subject"]),
      ([[config.ACCOUNTING_EMAIL]], True))
check("...explaining the credit used, what's left and the deadline",
      bool(rc) and all(x in rc[0]["html"] for x in ("Work-anniversary", "$75.00", "Nov 30, 2026")), True)
check("shopper is told what's left and the deadline",
      "left to spend by Nov 30, 2026" in (o.get("note") or ""), True)

st, j = co([TEE])
check("a second order spends more of the same credit",
      anniversary.spent(EMP, "2026-11-01"), round(3 * TEE_PRICE, 2))
rem = left(EMP)
n_pf = len(PF["calls"])
big = dict(TEE, qty=int(rem // TEE_PRICE) + 1)
st, j = co([big])
check("items over the remaining credit -> refused, nothing ordered, nothing taken",
      (st, len(PF["calls"]) - n_pf, left(EMP)), (400, 0, rem))
check("...and the message says how much to remove", "Remove" in (j.get("error") or ""), True)

TODAY["d"] = D(2026, 12, 1)                                # the month is over
st, j = co([TEE])
check("after the anniversary month the credit is gone (use it or lose it)", st, 400)
TODAY["d"] = D(2026, 11, 20)

as_user("nohire@mms.com", "employee")
st, j = co([TEE])
check("no hire date in Microsoft 365 -> no credit", st, 400)

FSE = "fse@mms.com"
HIRES[FSE] = "2015-11-01"
as_user(FSE, "fse")
st, j = co([TEE])
check("an FSE gets it too (November anniversary, still open Nov 20)",
      [x["status"] for x in j.get("orders", [])], ["placed"])
check("...and it never touches their $250 swag budget", budget.spent(FSE), 0.0)

MGR = "boss@mms.com"
HIRES[MGR] = "2010-11-20"
as_user(MGR, "manager")
st, j = co([TEE])
check("a manager gets it too", [x["status"] for x in j.get("orders", [])], ["placed"])

E4 = "emp4@mms.com"
HIRES[E4] = "2022-11-20"
as_user(E4, "employee")
r = c.post("/api/checkout", json={"items": [TEE], "context": {}, "payment": "anniversary", "ship": SHIP})
check("anniversary-only order needs no purpose/justification (it's a gift)",
      [x["status"] for x in (r.get_json() or {}).get("orders", [])], ["placed"])
r = c.post("/api/checkout", json={"items": [CARD, TEE], "context": {}, "payment": "anniversary", "ship": SHIP})
check("...but business cards in the same order are refused (a company order of their own)",
      (r.status_code, (r.get_json() or {}).get("error")), (400, app.SEPARATE_ORDERS))

print("\n=== PERSONAL AND COMPANY PURCHASES ARE SEPARATE ORDERS ===")
E2 = "emp2@mms.com"
HIRES[E2] = "2019-11-20"
as_user(E2, "employee")
MAILS.clear()
st, j = co([CARD, TEE])
check("cards + swag on the credit -> refused: nothing ordered, no credit used, no email",
      (st, left(E2), len(MAILS)), (400, 75.0, 0))
st, j = co([TEE])
check("the swag alone goes through on the credit", [x["status"] for x in j.get("orders", [])], ["placed"])
rc = [m for m in MAILS if m["subject"].startswith("[MMS Order]")]
check("...and accounting's receipt says Personal use",
      bool(rc) and ">Personal use<" in rc[0]["html"]
      and "Paid from the employee&#x27;s work-anniversary credit" in rc[0]["html"], True)
MAILS.clear()
st, j = co([CARD], payment="company")
check("then the cards go as their own company order (employee: approval)",
      [x["status"] for x in j.get("orders", [])], ["pending"])
ap = [m for m in MAILS if m["subject"].startswith("[MMS Approval]")]
check("...ONE approval email, for the cards only",
      (len(ap), bool(ap) and "Swag" not in ap[0]["html"]), (1, True))

print("\n=== THE VENDOR SAYS NO -> THE CREDIT COMES BACK ===")
E3 = "emp3@mms.com"
HIRES[E3] = "2021-11-20"
as_user(E3, "employee")
PF["reply"] = (400, {"error": "variant out of stock"})
ALERTS.clear()
st, j = co([TEE])
PF["reply"] = None
check("vendor rejection -> not placed, ops alerted, credit untouched",
      (st, len(ALERTS), left(E3)), (502, 1, 75.0))

print("\n=== OTHER PAYMENT METHODS ARE UNCHANGED ===")
st, j = co([TEE], payment="company")
check("employee + company card still goes for approval",
      [x["status"] for x in j.get("orders", [])], ["pending"])
check("...and spends no anniversary credit", left(E3), 75.0)

print("\n=== THE CART SHOWS IT ONLY WHEN IT'S OPEN ===")
as_user(E3, "employee")
page = c.get("/cart").get_data(as_text=True)
check("cart carries the open credit", '"remaining": 75.0' in page and "Nov 30, 2026" in page, True)
check("site banner announces it", "Work anniversary credit" in page, True)
as_user("nohire@mms.com", "employee")
page = c.get("/cart").get_data(as_text=True)
check("no credit -> no option, no banner",
      ("const ANNIV=null" in page, "Work anniversary credit" in page), (True, False))

# =====================================================================
print("\n=== DAILY EMAILS: ONCE EACH, RETRIED ON FAILURE, NEVER TWICE ===")
reset_ledger()
USERS = [
    {"email": "today@mms.com", "name": "Ana Lee", "hire": "2021-11-20T00:00:00Z"},    # November: opens Nov 1
    {"email": "nohire@mms.com", "name": "Cy Moe", "hire": None},                      # missing in M365
    {"email": "spent@mms.com", "name": "Di Fox", "hire": "2019-11-15T00:00:00Z"},     # spent it all
    {"email": "closed@mms.com", "name": "Ed Kim", "hire": "2019-10-01T00:00:00Z"},    # October: closed
]
anniversary.try_spend("spent@mms.com", "2026-11-01", 75)
SENT = []
OK = {"v": True}


def _send(kind, user, st):
    SENT.append((user["email"], kind, st["remaining"], st["last_day_h"]))
    return OK["v"]


check("anniversary emails are OFF unless ANNIV_EMAILS is set (held until launch)", config.ANNIV_EMAILS, False)
res = anniversary.sweep(today=D(2026, 11, 1), users=USERS, send=_send)
check("switch off: nothing sent and nothing marked sent (it reports who WOULD get one)",
      (SENT, anniversary.sent_notices("today@mms.com", "2026-11-01"), [x["email"] for x in res["sent"]],
       res["emails"].startswith("off")), ([], [], ["today@mms.com"], True))
config.ANNIV_EMAILS = True                                 # launch day: switched on
res = anniversary.sweep(today=D(2026, 11, 1), users=USERS, send=_send, dry=True)
check("dry run reports what it would send and sends nothing",
      (sorted((x["email"], x["kind"]) for x in res["sent"]), SENT), ([("today@mms.com", "start")], []))
res = anniversary.sweep(today=D(2026, 11, 1), users=USERS, send=_send)
check("switched on: 'happy anniversary' to everyone whose month it is (incl. what was held)",
      sorted((e, k) for e, k, _, _ in SENT), [("today@mms.com", "start")])
check("people with no hire date are listed for HR", res["missing_hire_date"], ["nohire@mms.com"])
check("nobody with $0 left or a closed window is emailed",
      [e for e, _, _, _ in SENT if e in ("spent@mms.com", "closed@mms.com")], [])
SENT.clear()
anniversary.sweep(today=D(2026, 11, 1), users=USERS, send=_send)
anniversary.sweep(today=D(2026, 11, 2), users=USERS, send=_send)
check("re-running the same day / next day sends nothing again", SENT, [])
OK["v"] = False
anniversary.sweep(today=D(2026, 11, 24), users=USERS, send=_send)
check("7 days left (Nov 24) -> reminder attempted (send fails)",
      [(e, k) for e, k, _, _ in SENT], [("today@mms.com", "reminder")])
SENT.clear(); OK["v"] = True
anniversary.sweep(today=D(2026, 11, 25), users=USERS, send=_send)
check("...a failed email is retried on the next run", [(e, k) for e, k, _, _ in SENT], [("today@mms.com", "reminder")])
SENT.clear()
anniversary.sweep(today=D(2026, 12, 1), users=USERS, send=_send)
check("after the month: silence", SENT, [])
LATE = [{"email": "late@mms.com", "name": "Bo Diaz", "hire": "2020-11-09T00:00:00Z"}]
anniversary.sweep(today=D(2026, 11, 26), users=LATE, send=_send)
anniversary.sweep(today=D(2026, 11, 27), users=LATE, send=_send)
check("a late catch-up (5 days left, never emailed) sends only the reminder, once",
      [(e, k) for e, k, _, _ in SENT], [("late@mms.com", "reminder")])
SENT.clear()

st = anniversary.status("today@mms.com", "2021-11-20", D(2026, 11, 1))
subj, html = anniversary.email_for("start", "Ana Lee", st)
check("anniversary email: greeting, $75, deadline, use-it-or-lose-it",
      ("Happy work anniversary, Ana" in subj and "$75" in subj,
       all(x in html for x in ("5-year", "Use it by Nov 30, 2026", "use it or lose it", "/swag"))), (True, True))
anniversary.try_spend("today@mms.com", st["key"], 42.5)
st = anniversary.status("today@mms.com", "2021-11-20", D(2026, 11, 25))
subj, html = anniversary.email_for("reminder", "Ana Lee", st)
check("reminder email: what's left + days left", ("$32.50" in subj, "6 more days" in html), (True, True))

print("\n=== THE DAILY TRIGGER RUNS ONCE A DAY ===")
CALLS = []
_sw, _auth = anniversary.sweep, config.AUTH_ENABLED
anniversary.sweep = lambda **kw: CALLS.append(1) or {"ok": True}
config.AUTH_ENABLED = True
TODAY["d"] = D(2031, 1, 2)                                 # a day no earlier test claimed
config.ANNIV_EMAILS = False
for _ in range(3):
    app._maybe_sweep()
time.sleep(0.3)
check("emails switched off: /health starts no sweep (and claims no day)", len(CALLS), 0)
config.ANNIV_EMAILS = True
for _ in range(3):
    app._maybe_sweep()
time.sleep(0.3)
check("switched on: three /health pings in one day -> one sweep", len(CALLS), 1)
anniversary.sweep, config.AUTH_ENABLED = _sw, _auth
TODAY["d"] = D(2026, 11, 20)
check("admin view needs the token", c.get("/admin/anniversaries").status_code, 403)

print("\n" + ("ALL ANNIVERSARY CHECKS PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
sys.exit(1 if FAILS else 0)
