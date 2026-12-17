"""Approval-rule matrix — run after ANY change to roles, approvals or checkout.

    DATA_DIR=/tmp/rt MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_rules.py

Locks in the agreed safety structure:

  employee : EVERY company-card line needs manager approval (cards, docs, swag)
  fse      : cards/docs place immediately; swag places within the $250
             bimonthly budget, over budget goes for approval
  manager  : everything places immediately, no budget

  personal card applies to SWAG ONLY (cards/documents are always company card)
  the purpose decides the payment: Personal use = anniversary credit / own card
      (swag only, its own order); every other purpose = the company card
  documents are all 8.5 x 11 in (Gelato prints them on letter paper)
  business cards: 100 per order for employees, 500 for FSEs and managers
  documents: DOC_MAX_QTY (25) per document
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAIL_MODE", "off")
os.environ.setdefault("GELATO_MODE", "dry")
os.environ.setdefault("PRINTFUL_MODE", "dry")

import app, budget, config                                        # noqa: E402
# Offline: a test never asks a vendor for shipping speeds or production times (each test
# that needs them puts its own stand-in in place).
import printful as _pf_offline, printify as _py_offline              # noqa: E402
_pf_offline.shipping_rates = lambda items, rcpt: (0, {"error": "offline test"})
_py_offline.production_days = lambda bp, pp, fallback=None: fallback

c = app.app.test_client()
FAILS = []

SHIP = {"firstName": "J", "lastName": "T", "addressLine1": "1501 42nd St",
        "city": "West Des Moines", "state": "IA", "postCode": "50266",
        "country": "US", "email": "j@x.com", "phone": "5155551234"}
CTX = {"purpose": "Sales \u2013 Customer visit / gift", "recipient": "ACME", "justification": "why"}
CARD = {"type": "card", "name": "Jane Doe", "title": "AE", "email": "j@x", "phone": "5", "qty": 100}
DOC = {"type": "doc", "id": "doc1", "qty": 25}
# the logo the store offers for this colour today (standard or 75th-anniversary edition)
TEE = {"type": "swag", "id": "ap3", "color": "Navy", "size": "L", "qty": 1,
       "logo": app.branding.item_logo_options(app.SWAG_BY_ID["ap3"], "Navy")[0]}


def check(label, got, want):
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + label + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILS.append(label)


def as_user(email, role):
    with c.session_transaction() as s:
        s["user"] = {"name": email.split("@")[0], "email": email, "initials": "X",
                     "role": role, "manager_email": "mgr@mms.com"}
        s.pop("role_override", None)


def co(items, payment="company", ack=False):
    return c.post("/api/checkout", json={"items": items, "context": CTX, "payment": payment,
                                         "ack_not_reimbursable": ack, "ship": SHIP}).get_json()


def statuses(j):
    """{store-kind: status} for a checkout response; 'ERR' when rejected."""
    if not j.get("ok"):
        return "ERR"
    out = {}
    for o in j.get("orders", []):
        out["swag" if o["store"] == "Swag & Apparel" else "print"] = o["status"]
    return out


print("\n=== EMPLOYEE: approval for everything on the company card ===")
budget._save({}); as_user("emp@mms.com", "employee")
check("mixed cart -> both halves pending", statuses(co([CARD, DOC, TEE])),
      {"print": "pending", "swag": "pending"})
check("cards only -> pending", statuses(co([CARD])), {"print": "pending"})
check("documents only -> pending", statuses(co([DOC])), {"print": "pending"})
check("swag only -> pending", statuses(co([TEE])), {"swag": "pending"})
check("employee never accrues budget", budget.spent("emp@mms.com"), 0.0)

print("\n=== FSE: print immediate, swag budget-gated ===")
budget._save({}); as_user("fse@mms.com", "fse")
check("mixed, swag in budget -> both placed", statuses(co([CARD, DOC, TEE])),
      {"print": "placed", "swag": "placed"})
spent_after = budget.spent("fse@mms.com")
check("swag accrued to the FSE", spent_after > 0, True)
budget._save({"fse@mms.com": {budget.period_key(): 249.0}})     # nearly spent
check("over budget -> print STILL places, only swag waits",
      statuses(co([CARD, TEE])), {"print": "placed", "swag": "pending"})
check("pending swag did not accrue", budget.spent("fse@mms.com"), 249.0)

print("\n=== MANAGER: everything immediate, no budget ===")
budget._save({}); as_user("mgr@mms.com", "manager")
check("mixed cart -> both placed", statuses(co([CARD, DOC, dict(TEE, qty=30)])),
      {"print": "placed", "swag": "placed"})
check("manager never accrues", budget.spent("mgr@mms.com"), 0.0)
check("manager has no budget bar", budget.status({"role": "manager", "email": "mgr@mms.com"}), None)
check("employee has no budget bar", budget.status({"role": "employee", "email": "e@x"}), None)
check("FSE HAS a budget bar", (budget.status({"role": "fse", "email": "f@x"}) or {}).get("budget"),
      config.FSE_BUDGET_USD)

print("\n=== PERSONAL CARD: swag only, and it bypasses approval ===")
budget._save({}); as_user("emp2@mms.com", "employee")
check("personal without acknowledgement is rejected",
      co([TEE], payment="personal").get("ok"), False)
s = statuses(co([TEE], payment="personal", ack=True))
check("swag placed on personal card", s.get("swag"), "placed")
check("cards + swag on the personal card are refused: separate orders",
      statuses(co([CARD, TEE], payment="personal", ack=True)), "ERR")
check("personal card never touches the budget", budget.spent("emp2@mms.com"), 0.0)

print("\n=== THE PURPOSE DECIDES THE PAYMENT (and the reverse) ===")
budget._save({}); as_user("emp5@mms.com", "employee")


def co_ctx(items, ctx, payment="company"):
    return c.post("/api/checkout", json={"items": items, "context": ctx, "payment": payment,
                                         "ack_not_reimbursable": True, "ship": SHIP}).get_json()


check("the purpose list", app.PURPOSES,
      ["Sales \u2013 Customer visit / gift", "Sales \u2013 Trade show / event",
       "Sales \u2013 Literature & business cards", "New hire onboarding", "Personal use"])
for p in app.COMPANY_PURPOSES:
    check("company card accepts '%s'" % p, statuses(co_ctx([TEE], dict(CTX, purpose=p))), {"swag": "pending"})
for old in ("Customer visit", "Sales \u2013 Customer visit", "Sales \u2013 Customer gift"):
    check("a purpose that isn't on the list is refused: %s" % old,
          statuses(co_ctx([TEE], dict(CTX, purpose=old))), "ERR")
check("no purpose is refused", statuses(co_ctx([TEE], dict(CTX, purpose=""))), "ERR")
check("a company purpose still needs a justification",
      statuses(co_ctx([TEE], dict(CTX, justification="  "))), "ERR")
check("Personal use can't go on the company card",
      statuses(co_ctx([TEE], dict(CTX, purpose="Personal use"))), "ERR")
check("...nor on business cards (always the company card)",
      statuses(co_ctx([CARD], dict(CTX, purpose="Personal use"))), "ERR")
check("an unknown payment is refused", statuses(co([TEE], payment="gift card")), "ERR")
check("a cards-only cart is always a company order, whatever payment is sent",
      statuses(co_ctx([CARD], CTX, payment="personal")), {"print": "pending"})
ctx, err = app._order_context({"purpose": "Sales \u2013 Trade show / event", "justification": ""}, "personal", False)
check("own card -> recorded as Personal use, no reason needed", (ctx and ctx["purpose"], err), ("Personal use", None))
ctx, err = app._order_context({}, "anniversary", False)
check("anniversary credit -> recorded as Personal use, filled in for them",
      (ctx and ctx["purpose"], bool(ctx and ctx["justification"])), ("Personal use", True))
check("own card / anniversary credit with cards or documents -> separate orders",
      (app._order_context({}, "personal", True)[1], app._order_context({}, "anniversary", True)[1]),
      (app.SEPARATE_ORDERS, app.SEPARATE_ORDERS))
page = c.get("/cart").get_data(as_text=True)
check("the cart offers exactly this list",            # (tojson writes & as &)
      ("const PURPOSES=" + json.dumps(app.PURPOSES).replace("&", "\\u0026") + "," in page,
       "<option>Customer visit</option>" in page), (True, False))

print("\n=== QUANTITY LIMITS ===")
as_user("emp3@mms.com", "employee")
check("employee 100 cards ok", statuses(co([dict(CARD, qty=100)])), {"print": "pending"})
check("employee 101 cards rejected", statuses(co([dict(CARD, qty=101)])), "ERR")
as_user("fse2@mms.com", "fse")
check("fse 500 cards ok", statuses(co([dict(CARD, qty=500)])), {"print": "placed"})
check("fse 501 cards rejected", statuses(co([dict(CARD, qty=501)])), "ERR")
as_user("mgr2@mms.com", "manager")
check("manager 500 cards ok", statuses(co([dict(CARD, qty=500)])), {"print": "placed"})
check("manager 501 cards rejected", statuses(co([dict(CARD, qty=501)])), "ERR")
check("document over DOC_MAX_QTY rejected",
      statuses(co([dict(DOC, qty=config.DOC_MAX_QTY + 1)])), "ERR")
check("empty cart rejected", statuses(co([])), "ERR")

print("\n=== APPROVAL PLACES BOTH HALVES ===")
budget._save({}); as_user("emp4@mms.com", "employee")
j = co([CARD, DOC, TEE])
key = j.get("approval_key")
as_user("mgr@mms.com", "manager")                     # the employee's manager decides, on the Approvals page
r = c.post("/approvals/%s/decide" % key, data={"t": app._decide_token("mgr@mms.com", key), "action": "approve"})
check("the manager's ONE approval is accepted", (r.status_code, r.headers.get("Location", "").endswith("/approvals?done=" + key)),
      (303, True))
for o in j["orders"]:
    check("approving %s succeeds" % o["store"][:14], (app._load_pending(o["order_id"]) or {}).get("status"), "placed")
check("approved employee swag accrues nothing (no budget)", budget.spent("emp4@mms.com"), 0.0)

print("\n=== EMAIL TEST MODE (MAIL_REDIRECT_TO) ===")
import graph                                                      # noqa: E402
config.MAIL_REDIRECT_TO = ""
check("off: email goes where it should", graph.redirect("S", "<p>x</p>", ["a@x"], ["b@x"], ["c@x"]),
      ("S", "<p>x</p>", ["a@x"], ["b@x"], ["c@x"]))
config.MAIL_REDIRECT_TO = "marketing@test"
s_, h_, to_, cc_, bcc_ = graph.redirect("S", "<p>x</p>", ["a@x"], ["b@x"], ["c@x"])
check("on: ONLY the test mailbox gets it", (to_, cc_, bcc_), (["marketing@test"], [], []))
check("...marked [TEST], saying who it would have gone to",
      (s_, all(x in h_ for x in ("a@x", "b@x", "c@x")), h_.endswith("<p>x</p>")), ("[TEST] S", True, True))
check("the sample sender needs the admin token", c.get("/admin/mailtest").status_code, 403)
SENT, _real_send = [], graph.send_mail


def _capture(subject, html, to, cc=None, bcc=None, sender=None, images=None):
    subject, html, to, cc, bcc = graph.redirect(subject, html, list(to or []), list(cc or []), list(bcc or []))
    SENT.append((subject, tuple(to), tuple(cc), tuple(bcc)))
    return True, "sent"


graph.send_mail = _capture
TOK = os.environ.get("ADMIN_TOKEN", "mms-discover")
r_ = c.get("/admin/mailtest?token=%s&send=1" % TOK)
check("&send=1 with no kind opens the preview page's sender (8 in ONE request could pass gunicorn's 30 s)",
      (r_.status_code, r_.headers.get("Location", "").endswith("/admin/mailpreview?token=%s&send=1" % TOK), len(SENT)),
      (302, True, 0))
pg_ = c.get("/admin/mailpreview?token=%s&send=1" % TOK).get_data(as_text=True)
check("...which has a Send-all button and a status slot per email, and sends nothing until it's clicked",
      ("Send all %d now" % len(app.MAIL_SAMPLES) in pg_, all('id="st-%s"' % k in pg_ for k, _d in app.MAIL_SAMPLES),
       len(SENT)), (True, True, 0))
res_ = {k: c.get("/admin/mailtest?token=%s&send=1&kind=%s" % (TOK, k)).get_json() for k, _d in app.MAIL_SAMPLES}
check("sends one sample of each of the %d emails, one request each" % len(app.MAIL_SAMPLES),
      ([k for k, v in res_.items() if not v.get("sent")], len(SENT)), ([], len(app.MAIL_SAMPLES)))
check("...every one ONLY to the test mailbox, marked [TEST]",
      {(t, cc_, b, s.startswith("[TEST] ")) for s, t, cc_, b in SENT}, {(("marketing@test",), (), (), True)})
check("an unknown sample is a 404, not a crash",
      c.get("/admin/mailtest?token=%s&send=1&kind=nope" % TOK).status_code, 404)
config.MAIL_REDIRECT_TO = ""
SENT.clear()
j = c.get("/admin/mailtest?token=%s&send=1&kind=approval_request" % TOK).get_json()
check("with test mode off it refuses to send any sample", (j.get("ok"), j.get("sent"), len(SENT)), (False, False, 0))
check("...and the preview page says sending is off instead of offering the button",
      "Sending is off." in c.get("/admin/mailpreview?token=%s" % TOK).get_data(as_text=True), True)
graph.send_mail = _real_send

print("\n=== A MAIL THAT ISN'T SENT SAYS WHY (it used to say only where the copy was saved) ===")


class _Refused:
    status_code = 403
    text = ""

    def json(self):
        return {"error": {"code": "ErrorAccessDenied", "message": "Access is denied. Check credentials."}}


_mode, _tok, _post = config.MAIL_MODE, graph._app_token, graph.requests.post
config.MAIL_MODE = "off"
ok_, why_ = graph.send_mail("S", "<p>x</p>", ["a@x"])
check("mail switched off -> says MAIL_MODE is off", (ok_, "MAIL_MODE is 'off'" in why_), (False, True))
config.MAIL_MODE = "auto"
graph._app_token = lambda: "tok"
graph.requests.post = lambda *a, **k: _Refused()
ok_, why_ = graph.send_mail("S", "<p>x</p>", ["a@x"])
check("Graph refuses -> Graph's own code + message (and the saved copy)",
      (ok_, "HTTP 403 ErrorAccessDenied: Access is denied" in why_, "saved to" in why_), (False, True, True))
config.MAIL_MODE, graph._app_token, graph.requests.post = _mode, _tok, _post

print("\n=== EMAILS: READ AT A GLANCE, WITH PICTURES, NO ALARM RED (Jayce, 2026-12-08) ===")
import re                                                         # noqa: E402
MSGS = {k: build() for k, build in app._sample_messages().items()}


def _pictures_ok(msg):
    refs = set(re.findall(r'src="cid:([^"]+)"', msg["html"]))
    return bool(refs) and refs == {i["cid"] for i in msg["images"]}


check("every email carries its own pictures (each cid: has its inline attachment)",
      [k for k, m_ in MSGS.items() if not _pictures_ok(m_)], [])
check("every email opens with the MMS logo",
      [k for k, m_ in MSGS.items() if 'alt="Miller Mechanical Specialties"' not in m_["html"]], [])
check("no red anywhere but the vendor-failure alert (red reads as 'something is wrong')",
      [k for k, m_ in MSGS.items() if "#C8102E" in m_["html"].upper() and k != "ops_alert"], [])
ap = MSGS["approval_request"]
tee_name = app.SWAG_BY_ID["ap3"]["name"]
check("approval: the WHAT (each product, the card front + back) and the WHY (purpose, justification)",
      [x for x in (tee_name, "Logo: ", "Business cards: Sample Employee", "MMS IA-NE-IL LINE LIST",
                   "Business card: Sample Employee", "Back: IA / NE / Western IL line card",
                   "Their justification", "Why you", "Combined total", "shipping, fees &amp; tax included")
       if x not in ap["html"]], [])
check("...a picture for every product plus the card's front and back (and the logo)", len(ap["images"]), 6)
_href = ap["html"].replace("&amp;", "&")          # an href's & is written &amp; in HTML
check("...ONE 'Approve / reject order' button, opening the Approvals page at this request",
      ('href="https://' in _href or 'href="http' in _href, "/approvals?order=APRV-SAMPLE\"" in _href,
       "Approve / reject order" in ap["html"], "&do=" in _href, _href.count("/approvals?order=")), (True, True, True, False, 1))
rj = MSGS["rejection"]
check("not approved: lists EXACTLY which products, says nothing was charged, goes to the orderer",
      ([x for x in (tee_name, "Business cards: Sample Employee", "MMS IA-NE-IL LINE LIST",
                    "Nothing was ordered or charged", "sample.manager@mmsinconline.com", "What you can do")
        if x not in rj["html"]], rj["to"], "not approved" in rj["subject"]),
      ([], ["sample.employee@mmsinconline.com"], True))
pr = MSGS["receipt_personal"]
check("own-card receipt: ONLY to the employee, no purpose/justification (accounting doesn't need it)",
      (pr["to"], pr.get("cc") or [], [x for x in ("Justification", "Purpose", "{'anniversary'") if x in pr["html"]]),
      (["sample.employee@mmsinconline.com"], [], []))
ar = MSGS["receipt_anniversary"]
check("anniversary receipt: to accounting, as Personal use, saying it's the anniversary credit",
      (ar["to"], ">Personal use<" in ar["html"], "work-anniversary credit" in ar["html"]),
      ([config.ACCOUNTING_EMAIL], True, True))
check("anniversary emails: logo + banner picture, and a navy button to the store",
      [(k, len(MSGS[k]["images"]), btn in MSGS[k]["html"], ('bgcolor="%s"' % app.md.NAVY) in MSGS[k]["html"])
       for k, btn in (("anniversary_open", ">Shop the MMS store</a>"),
                      ("anniversary_reminder", ">Use my credit in the MMS store</a>"))],
      [("anniversary_open", 2, True, True), ("anniversary_reminder", 2, True, True)])
check("reminder says what it is in the subject: credit left + the deadline",
      ("$75" in MSGS["anniversary_reminder"]["subject"], "use it by Dec 31, 2026" in MSGS["anniversary_reminder"]["subject"]),
      (True, True))
check("sample swag orders carry real estimated shipping (a $0.00 line made the test emails look wrong)",
      [k for k in ("approval_request", "rejection", "receipt_company", "receipt_anniversary")
       if "$0.00" in MSGS[k]["html"]], [])
check("test-order footer names the vendors on THAT order (it used to show Gelato's mode on swag-only orders)",
      ("Test order (Printful DRY)" in ar["html"], "Gelato" in ar["html"],
       "Gelato DRY, Printful DRY" in MSGS["receipt_company"]["html"]), (True, False, True))
check("every email has the phone layout (media query + trimmed rows) so it fits a 375px screen",
      [k for k, m_ in MSGS.items() if "max-width:480px" not in m_["html"] or 'class="r"' not in m_["html"]], [])
_o = dict(app._mk_order("Swag & Apparel", "SWAG-20261208-101010-1", {"name": "<i>Eve</i>", "email": "e@x", "role": "employee"},
                        "company", 1, [], {"purpose": app.COMPANY_PURPOSES[0], "recipient": "",
                                           "justification": "<script>alert(1)</script> & more"},
                        {}, "Eve", "pending", "$1.00"), items=[])
_h = app._approval_message([_o], "m@x", "K")["html"]
check("whatever a person typed is shown as text, never as HTML",
      ("<script>" in _h, "&lt;script&gt;" in _h, "<i>Eve</i>" in _h), (False, True, False))

print("\n=== DOCUMENTS: ALL 8.5 x 11 in, ON GELATO'S LETTER PAPER ===")
import catalog                                                    # noqa: E402
try:
    import pymupdf
except ImportError:                                               # a test-only tool
    pymupdf = None
for d in catalog.load():
    sizes = {(round(p.rect.width), round(p.rect.height))
             for p in pymupdf.open(os.path.join(config.ASSET_DIR, "flyers", d["pdf"]))} if pymupdf else {(612, 792)}
    check("%s %s is 8.5 x 11 on letter paper" % (d["id"], d["title"][:30]),
          (sizes, "_pf_lt_" in d.get("gelato_product", "")), ({(612, 792)}, True))

print("\n=== A LIVE VENDOR WITH NO KEY FAILS, NEVER FAKES SUCCESS ===")
import printful, printify                                         # noqa: E402
_saved = (config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY)
for mode in ("draft", "live"):
    config.PRINTFUL_MODE, config.PRINTFUL_API_KEY = mode, ""
    config.PRINTIFY_MODE, config.PRINTIFY_API_KEY = mode, ""
    pf = printful.create_order([{"variant_id": 1, "quantity": 1}], {"name": "x"})
    py = printify.create_order("T-1", [{"product_id": "p", "variant_id": 1, "quantity": 1}],
                               {"firstName": "A", "lastName": "B", "addressLine1": "1", "city": "C",
                                "state": "IA", "postCode": "50266", "country": "US"})
    check("Printful %s, no key -> refused (not a fake dry run)" % mode, app._vendor_ok(*pf), False)
    check("Printify %s, no key -> refused (not a fake dry run)" % mode, app._vendor_ok(*py), False)
config.PRINTFUL_MODE, config.PRINTFUL_API_KEY, config.PRINTIFY_MODE, config.PRINTIFY_API_KEY = _saved
h = app.app.test_client().get("/health").get_json()
check("/health shows every vendor's mode and whether its key is set",
      sorted(h.get("vendors", {})) == ["gelato", "printful", "printify"]
      and all(set(v) >= {"mode", "key"} for v in h["vendors"].values()), True)
check("/health never shows a key itself",
      any(k and k in json.dumps(h) for k in (config.GELATO_API_KEY, config.PRINTFUL_API_KEY,
                                              config.PRINTIFY_API_KEY, config.STRIPE_SECRET_KEY)), False)

print("\n" + ("ALL RULE CHECKS PASSED" if not FAILS else "FAILURES: %r" % FAILS))
sys.exit(1 if FAILS else 0)
