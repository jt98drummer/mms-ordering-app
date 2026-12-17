"""
MMS Material Ordering Hub - ordering app (v3).
Three INDEPENDENT stores, each with its own checkout:
  - Business Cards : company card only, own checkout, receipt auto-sent to accounting
  - Documents      : company card only, max 25 sheets/doc, receipt auto-sent to accounting
  - Swag/Apparel   : cart + role-based checkout with an approval safety net
M365 (Entra) sign-in gates the store; the signed-in role drives the swag rules.
Run:  pip install -r requirements.txt && python app.py   (http://localhost:8000)
Modes (env GELATO_MODE): dry | draft | live
"""
import os, json, csv, time, datetime, hmac, hashlib, re, secrets, math, threading
from flask import (Flask, render_template, request, jsonify, send_from_directory,
                   abort, Response, redirect, session)
import config, gelato, printful, catalog, card_render, auth, graph, stripe_pay, branding, budget, popularity
import anniversary, printify, card_profile, salestax
from card_engine import generate_card_pdf, pick_back
import mail_design as md

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
for d in (config.FILES_DIR, config.OUTBOX_DIR, config.PENDING_DIR,
          config.PRINT_DIR, config.ORDERS_DIR):
    os.makedirs(d, exist_ok=True)
ORDER_LOG = config.ORDER_LOG          # on the persistent disk — survives redeploys
# Every item as it is sold in the logo edition in force (branding.EDITION: the 75th-
# anniversary logos for 2027, the standard MMS logos otherwise). From here on an item's
# logos, print position, Printify product and previews are that edition's, and an item
# that was never built for the edition is not sold in it.
SWAG = [branding.for_edition(s) for s in
        json.load(open(os.path.join(config.BASE_DIR, "swag_catalog.json"), encoding="utf-8"))]
SWAG_BY_ID = {s["id"]: s for s in SWAG}
# precompute the per-colour logo choices, colour chips, and the pre-rendered
# colour x logo mockup image map so the product page can preview any combination.
_VAR_DIR = os.path.join(config.ASSET_DIR, "products", "variants")
# More pictures of the same colour x logo (gen_views.py): the vendor's other camera
# angles and a close-up of the logo cut from its own hi-res mockup, as
# views/<id>__<colour>__<logo>__<view>.jpg, plus one size chart per item. Kept out of
# variants/ so nothing that scans that folder for THE preview picks up a back view.
_VIEW_DIR = os.path.join(config.ASSET_DIR, "products", "views")
_CHART_DIR = os.path.join(config.ASSET_DIR, "products", "sizecharts")
VIEW_ORDER = ["closeup", "folded", "person", "left-front", "right-front", "left", "right",
              "back", "opened", "scene", "details", "details-2", "details-3"]
VIEW_LABELS = {"closeup": "Logo close-up", "folded": "Folded", "person": "Worn", "left-front": "Left front",
               "right-front": "Right front", "left": "Left side", "right": "Right side", "back": "Back",
               "opened": "Lid open", "scene": "In use",
               "details": "Detail", "details-2": "Detail", "details-3": "Detail"}
try:
    _VIEW_FILES = sorted(f for f in os.listdir(_VIEW_DIR) if f.endswith(".jpg"))
except OSError:
    _VIEW_FILES = []
_VIEWS = {}                                          # (id, colour slug, logo) -> [view, ...]
for _f in _VIEW_FILES:
    _parts = _f[:-4].split("__")
    if len(_parts) == 4:
        _VIEWS.setdefault(tuple(_parts[:3]), []).append(_parts[3])

def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")

def _ship_group(prod):
    """Which shipment an item travels in: each vendor (and each Printify print
    provider) ships, and bills shipping, separately."""
    f = prod.get("fulfillment") or ""
    pp = (prod.get("printify") or {}).get("print_provider_id")
    return "%s:%s" % (f, pp) if f == "printify" and pp else f


for _s in SWAG:
    _cols = _s.get("colors", [])
    _s["ship_group"] = _ship_group(_s)
    # Printify doesn't stock every colour in every size: offer only the real combos.
    _pv = (_s.get("printify") or {}).get("variants")
    if _pv:
        _s["sizes_by_color"] = {c: [z for z in _s.get("sizes", []) if "%s|%s" % (c, z) in _pv] for c in _cols}
    _s["logo_by_color"] = {c: branding.item_logo_options(_s, c) for c in _cols}
    _s["logo_default"] = {c: branding.item_logo_options(_s, c)[0] for c in _cols}
    _s["color_hex"] = {c: branding.item_hex(_s, c) for c in _cols}
    _s["color_family"] = {c: branding.colour_family(c, _s["color_hex"][c]) for c in _cols}
    _iv = {}
    for _c in _cols:
        _m = {}
        for _lk in branding.item_logo_options(_s, _c):
            for _ext in ("png", "jpg"):                 # Printify mockups are saved as .jpg
                _fn = "%s__%s__%s.%s" % (_s["id"], _slug(_c), _lk, _ext)
                if os.path.exists(os.path.join(_VAR_DIR, _fn)):
                    _m[_lk] = "/asset/products/variants/" + _fn
                    break
        if _m:
            _iv[_c] = _m
    _s["img_variants"] = _iv
    _vw = {}
    for _c, _m in _iv.items():
        for _lk in _m:
            _names = _VIEWS.get((_s["id"], _slug(_c), _lk)) or []
            _names.sort(key=lambda v: (VIEW_ORDER.index(v) if v in VIEW_ORDER else len(VIEW_ORDER), v))
            if _names:
                _vw.setdefault(_c, {})[_lk] = [
                    {"src": "/asset/products/views/%s__%s__%s__%s.jpg" % (_s["id"], _slug(_c), _lk, v),
                     "label": VIEW_LABELS.get(v, v.replace("-", " ").capitalize())} for v in _names]
    _s["img_views"] = _vw
    _s["size_chart"] = ("/asset/products/sizecharts/%s.jpg" % _s["id"]
                        if os.path.exists(os.path.join(_CHART_DIR, "%s.jpg" % _s["id"])) else None)
    if branding.EDITION != "standard" and _cols:
        # The item's main picture = this edition's default colour x logo preview (the
        # catalog's `image` file shows the standard logo).
        _hero = _iv.get(_cols[0], {}).get(_s["logo_default"][_cols[0]])
        if _hero:
            _s["image"] = _hero
        elif _s.get("published") and _s.get("fulfillment") in ("printful", "printify"):
            _s["published"] = False        # no preview with this edition's logo: don't sell it blind
            app.logger.error("%s has no %s preview for %s: hidden from the store", _s["id"], branding.EDITION, _cols[0])


def _file_v(folder, name):
    """Cache-buster for a static file: its modification time. When the file changes,
    its URL changes, so a browser can never keep using an old stylesheet or image."""
    try:
        return int(os.path.getmtime(os.path.join(folder, name)))
    except OSError:
        return 0


def edition_asset(name):
    """URL of an asset as the logo edition in force shows it: assets/<name> for the
    standard edition, assets/<stem>_<edition>.<ext> for another one when that file
    exists (the 75th-anniversary site logo), else the standard file. Cache-busted."""
    stem, ext = os.path.splitext(name)
    alt = "%s_%s%s" % (stem, branding.EDITION, ext)
    if branding.EDITION != "standard" and os.path.exists(os.path.join(config.ASSET_DIR, alt)):
        name = alt
    return "/asset/%s?v=%d" % (name, _file_v(config.ASSET_DIR, name))


def tile_url(name):
    """URL of a homepage / category tile. Tiles show products and the logo, so an
    edition has its own set in assets/tiles/<edition>/ (gen_swag_tile.py,
    gen_category_tiles.py, gen_tiles.py); a tile it doesn't have falls back to the
    standard one. None when there is no such tile at all."""
    for sub in ([branding.EDITION] if branding.EDITION != "standard" else []) + [""]:
        rel = "/".join(x for x in ("tiles", sub, name) if x)
        if os.path.exists(os.path.join(config.ASSET_DIR, *rel.split("/"))):
            return "/asset/%s?v=%d" % (rel, _file_v(config.ASSET_DIR, rel))
    return None


# Internal store, not a public shop (Jayce 2026-12-14): never in a search engine.
# Sign-in already keeps the pages private; this also keeps the address and the
# public bits (sign-in page, /health, print files) out of search results.
@app.after_request
def _no_index(resp):
    resp.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return resp


@app.route("/robots.txt")
def robots_txt():
    return app.response_class("User-agent: *\nDisallow: /\n", mimetype="text/plain")


@app.context_processor
def inject_globals():
    u = auth.current_user()
    return {
        "static_v": lambda name: _file_v(app.static_folder, name),
        "asset_v": lambda name: _file_v(config.ASSET_DIR, name),
        "tile": tile_url,
        "site_logo": edition_asset("header_logo.png"),
        "mode": config.GELATO_MODE,
        "user": u,
        "auth_enabled": config.AUTH_ENABLED,
        "stripe_enabled": config.STRIPE_ENABLED,
        "personal_pay": personal_pay_mode(),
        "anniv": _anniv_for(u),
        "card_fee_txt": "%g%% + %d¢" % (config.STRIPE_FEE_PCT, round(config.STRIPE_FEE_FIXED * 100)),
        "brand_logos": branding.client_logos(),
        "PRIVILEGED": list(config.PRIVILEGED_ROLES),
        "budget": budget.status(u),
        "approvals_nav": _approvals_nav(u),
        "actas_t": _decide_token((session.get("user") or {}).get("email", ""), "actas")
                   if (u and u.get("admin_tools") and session.get("user")) else "",
        "tools_t": _decide_token(((session.get("user") or {}).get("email") or "").strip().lower(), "admintools")
                   if (u and u.get("admin_tools") and session.get("user")) else "",
        "caps": {"doc_max": config.DOC_MAX_QTY,
                 "card_emp": config.CARD_MAX_QTY_EMPLOYEE,
                 "card_fse": config.CARD_MAX_QTY_FSE},
    }


def _approvals_nav(u):
    """The header's Approvals tab, with how many requests are waiting. Shown to every
    manager (their real role OR the role they're previewing), backup approvers, and
    anyone who is someone's approver in Microsoft 365 (a request was ever sent to
    them, or they decided one), whatever their role in the store."""
    try:
        if not u or not u.get("email"):
            return None
        me = u["email"].strip().lower()
        idx = _aidx_load()
        n = len(_waiting_for(me, idx))
        show = (n > 0 or config.ROLE_MANAGER in (u.get("role"), u.get("real_role"))
                or me in config.APPROVAL_BACKUP_EMAILS
                or any(me in (e.get("approver"), e.get("decided_by")) for e in idx.values()))
        return {"n": n} if show else None
    except Exception:
        app.logger.exception("approvals count failed")
        return None


# ---------------- helpers ----------------
def _utcnow():
    """Now in UTC (no tzinfo). Order numbers and stored times are UTC; people see
    MMS local time (_to_local). Render runs in UTC, a dev PC doesn't, so never use
    datetime.now() for a time someone will read."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _to_local(t):
    """A UTC time (no tzinfo) -> (MMS local time, its short zone name), config.LOCAL_TZ.
    The receipt said 'Placed 10:22 PM' for a 4:22 PM order (2026-12-14): UTC."""
    try:
        from zoneinfo import ZoneInfo
        lt = t.replace(tzinfo=datetime.timezone.utc).astimezone(ZoneInfo(config.LOCAL_TZ))
        return lt.replace(tzinfo=None), lt.tzname() or ""
    except Exception:            # no tz database (bare Windows dev box): US Central + US DST rules
        def sunday(month, n):
            d = datetime.datetime(t.year, month, 1)
            return d + datetime.timedelta(days=(6 - d.weekday()) % 7, weeks=n - 1)
        dst = sunday(3, 2) + datetime.timedelta(hours=8) <= t < sunday(11, 1) + datetime.timedelta(hours=7)
        return t - datetime.timedelta(hours=5 if dst else 6), ("CDT" if dst else "CST")


def _oid(prefix):
    return "%s-%s-%03d" % (prefix, _utcnow().strftime("%Y%m%d-%H%M%S"),
                           int(time.time() * 1000) % 1000)

def _sig(oid):
    return hmac.new(config.SECRET_KEY.encode(), oid.encode(), hashlib.sha256).hexdigest()[:16]

def _money(x):
    try:
        return "$%.2f" % float(x)
    except Exception:
        return "$0.00"

_LOG_LOCK = threading.Lock()          # gunicorn runs threads: one CSV row at a time


def _log(order, gstatus="", gid=""):
    with _LOG_LOCK:
        _log_row(order, gstatus, gid)
    try:
        graph.log_to_sharepoint(order)
    except Exception:
        pass


def _log_row(order, gstatus, gid):
    new = not os.path.exists(ORDER_LOG)
    with open(ORDER_LOG, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["timestamp", "order_id", "store", "orderer", "orderer_email", "role",
                        "payment", "qty", "amount_est", "purpose", "recipient", "justification",
                        "status", "approver", "mode", "gelato_status", "gelato_order_id"])
        w.writerow([_utcnow().isoformat(timespec="seconds"), order["oid"],
                    order["store"], order["orderer"], order["orderer_email"], order["role"],
                    order["payment"], order["qty"], order.get("total", ""), order["purpose"],
                    order.get("recipient_ctx", ""), order.get("justification", ""),
                    order["status"], order.get("approver", ""), config.GELATO_MODE, gstatus, gid])

# The cart's State box is free text. Printful refuses anything but the two-letter code
# ("Iowa" -> 400 "state and ZIP code don't match", 2026-12-14: it blocked a whole test
# checkout), so every address is normalised here, for every vendor.
US_STATES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
    "connecticut": "CT", "delaware": "DE", "district of columbia": "DC", "washington dc": "DC", "florida": "FL",
    "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA",
    "kansas": "KS", "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD", "massachusetts": "MA",
    "michigan": "MI", "minnesota": "MN", "mississippi": "MS", "missouri": "MO", "montana": "MT",
    "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM",
    "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY", "puerto rico": "PR",
}
_STATE_CODES = set(US_STATES.values())


def _us_state(s):
    """'Iowa', 'iowa', 'IA', 'Ia.' -> 'IA'. Anything else is returned as typed."""
    t = re.sub(r"[.\s]+", " ", str(s or "")).strip()
    if t.replace(" ", "").upper() in _STATE_CODES:
        return t.replace(" ", "").upper()
    return US_STATES.get(t.lower(), t)


def _address_problem(ship):
    """A message for the shopper when a US address can't be right, else ''."""
    if (ship.get("country") or "US") != "US":
        return ""
    if ship.get("state") and ship["state"] not in _STATE_CODES:
        return "Please check the state: use its two-letter code, like IA."
    if ship.get("postCode") and not re.fullmatch(r"\d{5}(-?\d{4})?", ship["postCode"].strip()):
        return "Please check the ZIP code: it should be 5 digits, like 50309."
    return ""


def _recipient(d):
    nm = (d.get("firstName", "") + " " + d.get("lastName", "")).strip()
    country = (d.get("country") or "US")[:2].upper()
    if country == "US":
        d = dict(d, state=_us_state(d.get("state")))
    return {
        "firstName": (d.get("firstName") or "MMS")[:25], "lastName": (d.get("lastName") or "Team")[:25],
        "companyName": config.COMPANY_NAME[:60],
        "addressLine1": d.get("addressLine1", "")[:35], "addressLine2": d.get("addressLine2", "")[:35],
        "city": d.get("city", "")[:30], "state": d.get("state", "")[:35],
        "postCode": d.get("postCode", "")[:15], "country": (d.get("country") or "US")[:2].upper(),
        "email": d.get("email", ""), "phone": d.get("phone", ""),
    }, nm

# Order purposes (managers' meeting 2026-12, list picked by Jayce 2026-12-07). Accounting
# codes every "Sales" purpose to Advertising and Personal use to Employee Relations; the
# purpose is printed on the receipt, so no GL codes are needed.
PERSONAL_USE = "Personal use"
PURPOSES = ["Sales – Customer visit / gift", "Sales – Trade show / event",
            "Sales – Literature & business cards", "New hire onboarding", PERSONAL_USE]
COMPANY_PURPOSES = [x for x in PURPOSES if x != PERSONAL_USE]
PAYMENTS = ("company", "anniversary", "personal")
PERSONAL_PAYMENTS = ("anniversary", "personal")          # the employee's own purchase
PERSONAL_JUSTIFICATION = {"anniversary": "Paid from the employee's work-anniversary credit",
                          "personal": "Paid with the employee's own card (not reimbursable)"}
SEPARATE_ORDERS = ("Business cards and documents are company orders, so they can't go on your anniversary "
                   "credit or your own card. Place your swag as one order, then the cards and documents "
                   "as another on the company card.")


def _order_context(ctx, payment, has_print):
    """The purpose decides how an order can be paid, and the payment decides the purpose:
      anniversary credit / own card -> always "Personal use", swag only (cards and
          documents are a separate company order), and no reason needed (accounting
          doesn't need one for these; it's filled in for them)
      company card -> one of the company purposes, never Personal use, plus a justification
    Returns (ctx, error)."""
    ctx = ctx if isinstance(ctx, dict) else {}
    recipient = str(ctx.get("recipient") or "").strip()[:200]
    if payment in PERSONAL_PAYMENTS:
        if has_print:
            return None, SEPARATE_ORDERS
        # (the For whom / event box is hidden for these, so nothing typed there earlier is kept)
        return {"purpose": PERSONAL_USE, "recipient": "",
                "justification": PERSONAL_JUSTIFICATION[payment]}, None
    purpose = str(ctx.get("purpose") or "").strip()
    if purpose == PERSONAL_USE:
        return None, ("Personal use can't go on the company card. Pay for it with your anniversary credit "
                      "or your own card instead.")
    if purpose not in COMPANY_PURPOSES:
        return None, "Please choose a purpose from the list."
    justification = str(ctx.get("justification") or "").strip()[:1000]
    if not justification:
        return None, "Please fill in the purpose and the justification."
    return {"purpose": purpose, "recipient": recipient, "justification": justification}, None

def _mk_order(store, oid, u, payment, qty, lines, ctx, ship, ship_name, status, total="-", approver=""):
    pay_label = {"company": "Company card (MMS)",
                 "personal": "Personal card - NOT reimbursable",
                 "anniversary": "Company card - work-anniversary gift (no approval)"}.get(payment, payment)
    return {
        "store": store, "oid": oid,
        **({"acted_by": u.get("acted_by", "")} if u.get("acting_as") else {}),   # who really placed it
        "orderer": u.get("name", ""), "orderer_email": u.get("email", ""), "role": u.get("role", ""),
        "payment": payment, "payment_label": pay_label,
        "qty": qty, "lines": lines, "total": total,
        "purpose": ctx.get("purpose", ""), "recipient_ctx": ctx.get("recipient", ""),
        "justification": ctx.get("justification", ""),
        "status": status, "approver": approver,
        "ship_summary": "%s, %s, %s %s %s" % (ship_name, ship.get("addressLine1", ""),
                        ship.get("city", ""), ship.get("state", ""), ship.get("postCode", "")),
        "_ship": ship,
        "quoted_on": _today().isoformat(),      # the day its prices and delivery dates were quoted
    }

def _place_print(oid, ship, print_items, shipment_method=None):
    payload = gelato.build_order_payload(oid, ship.get("email") or "mms", print_items, ship,
                                         shipment_method=shipment_method)
    status, result = gelato.create_order(payload)
    gid = (result or {}).get("id", "") if isinstance(result, dict) else ""
    with open(os.path.join(config.ORDERS_DIR, oid + ".json"), "w") as f:
        json.dump({"payload": payload, "status": status, "result": result}, f, indent=2)
    return status, result, gid


def _vendor_ok(status, result):
    """True when a vendor accepted an order (or dry mode simulated it)."""
    if status == 0 and isinstance(result, dict) and result.get("mode") == "dry":
        return True
    return status in (200, 201) and isinstance(result, dict) and "error" not in result


# ---------------- vendor modes must match ----------------
# The first live-site test (2026-12-10) ran with Gelato and Printful in draft and
# PRINTIFY_MODE not set at all (= dry): a Printify item would have been reported
# "placed" while nothing reached Printify. Once real money is involved, one vendor
# in test mode next to live ones means part of an order looks placed but isn't.
def _vendor_modes():
    return {"Gelato": config.GELATO_MODE, "Printful": config.PRINTFUL_MODE, "Printify": config.PRINTIFY_MODE}


def _vendors_of(print_lines, items):
    """The vendors an order uses (by name)."""
    out = {"Gelato"} if print_lines else set()
    for i in items or []:
        ch = SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor")
        if ch in _VENDOR_NAMES and ch != "vendor":
            out.add(_VENDOR_NAMES[ch])
    return out


def _mode_problem(vendors):
    """'' when an order using these vendors may be placed; otherwise why not.
    On the real server (Microsoft sign-in on) all three vendors must be in the SAME
    mode, so a rehearsal can't be half test, half real, and going live means
    switching all three. Locally (tests, dev) only the vendors this order uses
    are checked, and only for live mixed with not-live."""
    modes = _vendor_modes()
    check = modes if config.AUTH_ENABLED else {v: modes[v] for v in vendors if v in modes}
    vals = set(check.values())
    if len(vals) <= 1 or (not config.AUTH_ENABLED and "live" not in vals):
        return ""
    return ("Ordering is paused: the vendors are not all set the same way (%s), so part of this order "
            "could be a test while the rest is real. Nothing was ordered or charged. Please tell the "
            "store admin." % ", ".join("%s %s" % (k, v.upper()) for k, v in sorted(check.items())))


# ---------------- emails (the look lives in mail_design.py) ----------------
# Jayce, 2026-12-08: every email is built to be read at a glance: a chip saying what
# it is, a headline with the number that matters, short facts, then the products
# with pictures (the exact colour + logo ordered; business cards as they'll print).
_ROLE_NAMES = {config.ROLE_EMPLOYEE: "Employee", config.ROLE_FSE: "FSE", config.ROLE_MANAGER: "Manager"}
_BACK_NAMES = {"south": "IA / NE / Western IL line card", "north": "MN / WI / Dakotas line card",
               "both": "Both line cards"}


def _send(msg):
    """Send an email built by one of the *_message() functions."""
    return graph.send_mail(msg["subject"], msg["html"], msg["to"], cc=msg.get("cc"), bcc=msg.get("bcc"),
                           images=msg.get("images"))


def _asset_path(url):
    """/asset/... URL -> the file on disk ('' for anything else)."""
    if url and url.startswith("/asset/"):
        return os.path.join(config.ASSET_DIR, *url[len("/asset/"):].split("/"))
    return ""


def _mailto(addr, subject=""):
    if not addr:
        return ""
    return '<a href="mailto:%s%s" style="color:%s">%s</a>' % (
        md.esc(addr), ("?subject=" + md.esc(subject.replace(" ", "%20"))) if subject else "", md.NAVY, md.esc(addr))


def _when(oid):
    """'Dec 8, 2026 at 3:27 PM CST' from an order id (they carry the UTC time they
    were made), in MMS local time."""
    m = re.search(r"-(\d{8})-(\d{6})", oid or "")
    if not m:
        return ""
    t, zone = _to_local(datetime.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))
    return "%s %d, %d at %d:%02d %s%s" % (t.strftime("%b"), t.day, t.year, (t.hour % 12) or 12, t.minute,
                                          "AM" if t.hour < 12 else "PM", (" " + zone) if zone else "")


def _placed_facts(o):
    """When it happened: an approved order shows when it was asked for AND when it was
    approved (= when the vendors were sent it); anything else when it was placed."""
    if o.get("decided_at"):
        try:
            dec = _when_dt(datetime.datetime.fromisoformat(o["decided_at"]))
        except (TypeError, ValueError):
            dec = ""
        return [("Requested", _when(o["oid"])), ("Approved", dec)]
    return [("Placed", _when(o["oid"]))]


def _card_front(emp, width):
    return card_render.render_front(emp, width=width)


def _order_items(m, o):
    """An order's products as picture rows: business cards (the person's real card),
    documents (their first page), swag (the exact colour + logo ordered)."""
    rows = []
    for l in o.get("print_lines") or []:
        if l.get("kind") == "card":
            emp = l.get("emp") or {}
            pic = m.picture("card-%s" % emp.get("name"),
                            lambda e=emp: md.jpeg_box(_card_front(e, 420), 144, 144))
            rows.append({"img": pic, "name": "Business cards: %s" % md.esc(emp.get("name")),
                         "detail": " &middot; ".join(md.esc(x) for x in (
                             emp.get("title"), "Back: %s" % _BACK_NAMES[pick_back(emp)]) if x),
                         "qty": "%s cards" % l.get("qty")})
        elif l.get("kind") == "doc":
            d = catalog.by_id(l.get("id")) or {}
            path = os.path.join(config.BASE_DIR, "static", "thumbs", d.get("thumb") or "-")
            rows.append({"img": m.picture("doc-%s" % l.get("id"), lambda p=path: md.box_from_file(p, 144, 144)),
                         "name": md.esc(d.get("title") or l.get("title")),
                         "detail": " &middot; ".join(x for x in (md.esc(d.get("division")), "8.5 &times; 11 in") if x),
                         "qty": _copies(l.get("qty"))})
    paid_exact = o.get("payment") == "personal"            # their receipt shows the card charge instead
    for i in o.get("items") or []:
        prod = SWAG_BY_ID.get(i.get("id")) or {}
        url = ((prod.get("img_variants") or {}).get(i.get("color")) or {}).get(i.get("logo")) or prod.get("image")
        path = _asset_path(url)
        q = int(i.get("qty") or 1)
        rows.append({
            "img": m.picture("swag-%s-%s-%s" % (i.get("id"), i.get("color"), i.get("logo")),
                             lambda p=path: md.box_from_file(p, 144, 144)),
            "name": md.esc(i.get("name") or prod.get("name")),
            "detail": " &middot; ".join(md.esc(x) for x in (
                i.get("color"), ("Size %s" % i["size"]) if i.get("size") else "",
                ("Logo: %s" % branding.label(i["logo"])) if i.get("logo") else "") if x),
            "qty": "Qty %d" % q,
            "amount": "" if paid_exact else _money(float(i.get("price") or 0) * q),
            "amount_note": "" if paid_exact or q == 1 else "%s each" % _money(i.get("price"))})
    if not rows:                                           # no product data: the order's own lines
        rows = [{"name": md.esc(l.get("desc")),
                 "qty": "Qty %s" % l["qty"] if l.get("qty") not in ("", None) else "",
                 "amount": l.get("line") if l.get("line") not in ("", "-", None) else ""}
                for l in o.get("lines") or [] if l.get("qty") not in ("", None)]
    return rows


def _order_block(m, o, title=None):
    """One order in an email: its heading, products with pictures, costs and total."""
    paid = o.get("payment") == "personal" and o.get("charge")
    costs = [(md.esc(l.get("desc")), md.esc(l.get("line") or ""))
             for l in o.get("lines") or [] if l.get("qty") in ("", None)]
    return [md.heading(md.esc(title or o["store"]), "Order %s &middot; %s" % (md.esc(o["oid"]), _vendor_of(o))),
            md.items(_order_items(m, o)),
            md.costs(costs, "Charged to your card" if paid else "Order total", md.esc(o.get("total", "-")))
            ] + _delivery_block(o)


def _delivery_block(o):
    """Each package of an order: what's in it, the shipping speed, when it arrives.
    Not shown for an order that was rejected or failed (nothing ships)."""
    if o.get("status") not in ("placed", "pending", "paid", "awaiting_payment"):
        return []
    rows = _delivery_rows(o, placed=o.get("status") != "pending")
    return [md.facts([("%s package" % md.esc(r["vendor"]),
                       "%s<br><b>%s shipping</b>%s &middot; %s%s" % (
                           md.esc(r["what"]), md.esc(r["speed"]),
                           " (%s)" % md.esc(r["price"]) if r["price"] else "", md.esc(r["when"]),
                           '<br><span style="font-size:12px;color:%s">%s</span>' % (md.MUTED, md.esc(r["basis"]))
                           if r["estimated"] and r["basis"] else ""))
                      for r in rows])] if rows else []


def _card_previews(m, orders):
    """Each business card on the order, front and back, as it will print."""
    out = []
    for o in orders:
        for l in o.get("print_lines") or []:
            if l.get("kind") != "card":
                continue
            emp, kind = l.get("emp") or {}, pick_back(l.get("emp") or {})
            front = m.picture("card-front-%s" % emp.get("name"),
                              lambda e=emp: md.jpeg_width(_card_front(e, 528), 528))
            back = m.picture("card-back-%s" % kind, lambda k=kind: md.jpeg_width(
                card_render.preview(card_render.trim(card_render.back_art(k)), 528), 528))
            out += [md.heading("Business card: %s" % md.esc(emp.get("name")), "exactly as it will print"),
                    md.pictures([(front, "Business card front", "Front"),
                                 (back, "Business card back", "Back: %s" % _BACK_NAMES[kind])])]
    return out


def _total_of(orders):
    """The orders' total, as text."""
    if len(orders) == 1:
        return orders[0].get("total", "-")
    if all(o.get("_total_usd") for o in orders):
        return _money(sum(float(o["_total_usd"]) for o in orders))
    return "see each order"


def _stores_text(orders):
    names = [o["store"] for o in orders]
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


def _alert_ops(o, what, detail, placed=False):
    """Something needs a human NOW, so it never fails silently.
    placed=False: a vendor rejected the order — nothing was produced or charged.
    placed=True : the order went through, but its money needs a hand (refund /
                  shortfall on a personal-card order) — `what` says exactly what."""
    try:
        return _send(_ops_message(o, what, detail, placed))
    except Exception as e:
        app.logger.exception("could not send ops alert for %s", o.get("oid"))
        return False, str(e)


def _ops_message(o, what, detail, placed=False):
    """The alert to OPS_EMAIL. The one email that IS red: something really went wrong."""
    m = md.Mail()
    if placed:
        head = "Order %s needs attention" % o.get("oid")
        intro = "<b>This order WAS placed.</b> Action needed: %s." % md.esc(what)
        subj = "[MMS ALERT] Order %s needs attention: %s" % (o.get("oid"), what)
    else:
        head = "Order %s was NOT placed" % o.get("oid")
        intro = ("<b>%s rejected this order</b>, so nothing was produced or charged. "
                 "The orderer was told it failed." % md.esc(what[:1].upper() + what[1:]))
        subj = "[MMS ALERT] Order %s failed at %s" % (o.get("oid"), what)
    blocks = [md.note(intro, "alert"),
              md.facts([("Ordered by", "%s &middot; %s<br>%s" % (md.esc(o.get("orderer")),
                                                                  _ROLE_NAMES.get(o.get("role"), md.esc(o.get("role"))),
                                                                  _mailto(o.get("orderer_email")))),
                        ("Paid with", md.esc(o.get("payment_label", "-"))),
                        ("Total", md.esc(o.get("total", "-"))),
                        ("Ship to", md.esc(o.get("ship_summary", "-")))])]
    blocks += _order_block(m, o)
    blocks += [md.heading("What the vendor said"),
               md.text('<div style="font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap;'
                       'background:%s;padding:12px;border:1px solid %s">%s</div>'
                       % (md.SOFT, md.LINE, md.esc((str(detail) or "-")[:3000])), pad="4px 28px 18px")]
    html = md.page(m, "alert", "Action needed", md.esc(head), md.esc(o.get("store")), blocks,
                   foot="Sent to you because you're the order-problems contact (OPS_EMAIL).")
    return {"subject": subj, "html": html, "images": m.images, "to": [config.OPS_EMAIL]}


_VENDOR_NAMES = {"printful": "Printful", "printify": "Printify", "gelato": "Gelato", "vendor": "vendor PO"}
TAX_NOTE = ("Totals are what the vendors bill MMS: items, shipping, every fee and sales tax. Tax marked "
            "\"estimated\" is worked out by the vendor once the order is placed; the receipt then shows "
            "the exact amount billed.")
TOTAL_SUB = "shipping, fees &amp; tax included"          # (HTML: the email blocks take markup)
PAID_NOTE = ("This is the full amount charged to your card: the items, shipping, the vendor's sales tax "
             "and fees, and the card processing fee. MMS pays none of it.")


def _vendor_of(o):
    """Who bills the company card for this order (named on approvals + receipts)."""
    if o.get("print_lines"):
        return "Gelato"
    chans = sorted({SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor")
                    for i in (o.get("items") or [])})
    return " + ".join(_VENDOR_NAMES.get(c, c) for c in chans) or "vendor"


def _mode_note(orders):
    """'' when every vendor on these orders is live; otherwise says plainly that this
    was a test order, per vendor (the old footer always showed Gelato's mode, even on
    a Printful-only swag order)."""
    modes = {"Gelato": config.GELATO_MODE, "Printful": config.PRINTFUL_MODE, "Printify": config.PRINTIFY_MODE}
    test = []
    for o in orders:
        for v in _vendor_of(o).split(" + "):
            if v in modes and modes[v] != "live" and "%s %s" % (v, modes[v].upper()) not in test:
                test.append("%s %s" % (v, modes[v].upper()))
    return (" <b>Test order (%s): nothing is produced or charged.</b>" % ", ".join(test)) if test else ""


def _receipt_message(orders):
    """ONE receipt email for every order placed together (one checkout, or one
    approval click).

      company card  -> accounting, cc the orderer. A cart that used two vendors
                       is still ONE email, listing each vendor order — i.e. each
                       separate charge on the company card — by its order ID.
                       Anniversary-credit orders are company-card orders too:
                       accounting gets them, as Personal use (Jayce, 2026-12-08).
      personal card -> ONLY the employee who paid. It's their own purchase, so
                       accounting doesn't need it (Jayce, 2026-12-08); it shows
                       no purpose or justification.
    """
    first = orders[0]
    personal = first.get("payment") == "personal"
    ids = ", ".join(o["oid"] for o in orders)
    total = _total_of(orders)
    m = md.Mail()
    who = md.esc(first["orderer"])
    if personal:
        ref = first.get("stripe_payment_intent") or ""
        blocks = [md.facts([("Order", md.esc(ids)), ("Placed", _when(first["oid"])),
                            ("Card payment ref", md.esc(ref)), ("Ship to", md.esc(first.get("ship_summary")))]),
                  md.note("<b>Paid with your personal card. This purchase is NOT reimbursable.</b> "
                          "Keep this email as your receipt.", "warn")]
        for o in orders:
            blocks += _order_block(m, o)
        note = PAID_NOTE if first.get("charge") else TAX_NOTE
        html = md.page(m, "receipt", "Your receipt", "Your MMS store order: %s" % md.esc(total),
                       "Paid with your own card &middot; %s" % md.esc(_stores_text(orders)), blocks, foot=note,
                       preheader="Your receipt for %s, paid with your own card." % md.esc(total))
        subj = "[MMS Receipt] Your personal-card order %s - not reimbursable" % ids
        return {"subject": subj, "html": html, "images": m.images, "to": [first["orderer_email"]],
                "bcc": [config.ARCHIVE_EMAIL]}

    ann = next((o["anniv"] for o in orders if o.get("anniv")), None)
    approver = first.get("approver") or ""
    blocks = [md.tiles([("Total", md.esc(total), TOTAL_SUB),
                        ("Ordered by", who, _ROLE_NAMES.get(first.get("role"), md.esc(first.get("role")))),
                        ("Purpose", md.esc(first.get("purpose")))])]
    if ann:
        blocks.append(md.note(
            "<b>Work-anniversary gift</b> (%d years). %s used %s of their %s anniversary credit on the items "
            "(%s left, use by %s). Anniversary orders don't need approval. MMS pays the shipping and any "
            "sales tax." % (ann["years"], who, _money(ann["used"]), _money(config.ANNIV_CREDIT_USD),
                            _money(ann["remaining"]), ann["last_day_h"]), "gift"))
    blocks.append(md.facts([
        ("Orders" if len(orders) > 1 else "Order",
         "<br>".join("%s &middot; %s &middot; %s" % (md.esc(o["oid"]), md.esc(o["store"]), _vendor_of(o))
                     for o in orders)),
        *_placed_facts(first),
        ("Approved by", _mailto(approver) if "@" in approver else md.esc(approver)),
        ("Paid with", md.esc(first.get("payment_label"))),
        ("For / event", md.esc(first.get("recipient_ctx"))),
        ("Email", _mailto(first.get("orderer_email"))),
        ("Ship to", md.esc(first.get("ship_summary")))]))
    if first.get("justification"):
        blocks.append(md.quote("Justification", md.esc(first["justification"])))
    for o in orders:
        if o.get("bill_unconfirmed"):
            blocks.append(md.note(
                "<b>Not confirmed yet:</b> %s didn't report its final bill for %s in time, so that amount is "
                "the price at checkout and may not include the sales tax %s adds. Check the card statement; "
                "the store team has been alerted." % (md.esc(" and ".join(o["bill_unconfirmed"])), md.esc(o["oid"]),
                                                     "they" if len(o["bill_unconfirmed"]) > 1 else "it"), "warn"))
    if len(orders) > 1:
        blocks.append(md.note("<b>This checkout made %d orders.</b> Each one is a separate charge on the company "
                              "card: %s." % (len(orders), "; ".join(
                                  "%s for %s (%s)" % (_vendor_of(o), md.esc(o.get("total", "-")), md.esc(o["oid"]))
                                  for o in orders)), "info"))
    for o in orders:
        blocks += _order_block(m, o)
    if len(orders) > 1:
        blocks.append(md.costs([], "Combined total", md.esc(total)))
    chip, chip_text = ("gift", "Anniversary gift") if ann else ("placed", "Order placed")
    html = md.page(m, chip, chip_text, "%s ordered %s" % (who, md.esc(total)),
                   "%s &middot; %s%s" % (md.esc(_stores_text(orders)),
                                         "paid from their work-anniversary credit" if ann else "company card",
                                         " &middot; approved by %s" % md.esc(approver) if approver else ""),
                   blocks, foot=TAX_NOTE + _mode_note(orders),
                   preheader="%s ordered %s: %s." % (who, md.esc(total), md.esc(first.get("purpose"))))
    subj = "[MMS Order] %s - %s - %s (%s)" % (" + ".join(o["store"] for o in orders),
                                               first["orderer"], ids, first["status"])
    if ann:
        subj = subj.replace("[MMS Order] ", "[MMS Order] Anniversary gift - ", 1)
    return {"subject": subj, "html": html, "images": m.images, "to": [config.ACCOUNTING_EMAIL],
            "cc": [first["orderer_email"]], "bcc": [config.ARCHIVE_EMAIL]}


def _send_receipts(orders):
    """Send the ONE receipt for these orders (see _receipt_message). Accounting's
    receipt must equal the card charges, so while a LIVE vendor hasn't yet said what
    it bills (Printify needs seconds to minutes to work out sales tax; receipts went out
    $2.50 short on 2026-12-14 and $0.78 short on 12-17), it waits (_hold_receipt)."""
    orders = [o for o in orders if o]
    if not orders:
        return False
    if any(_bill_missing(o) for o in orders):
        return _hold_receipt(orders)
    return _send_receipts_now(orders)


def _send_receipts_now(orders):
    sent, detail = _send(_receipt_message(orders))
    for o in orders:
        o["receipt_sent"] = sent
        o["receipt_detail"] = detail
    return sent


RECEIPT_WAIT = 1800         # seconds a receipt waits for every live vendor's real bill
RECEIPT_POLL = 20           # how often it asks them again (tests set both to 0)


def _receipt_todo_path(oid):
    return os.path.join(config.PENDING_DIR, "receipt-%s.todo" % oid)


def _hold_receipt(orders):
    """Write the receipt job to disk (so a restart can't lose it) and finish it in
    the background: ask the vendors again every RECEIPT_POLL seconds, then settle
    each order to the vendors' bills and send. After RECEIPT_WAIT it is sent anyway,
    marked "not confirmed" for the vendor that never answered, and ops is alerted."""
    path = _receipt_todo_path(orders[0]["oid"])
    with open(path, "w") as f:
        json.dump({"created": time.time(), "orders": orders}, f, default=str)
    for o in orders:
        o["receipt_sent"] = "waiting for the vendors' final bill"
    _run_later(lambda: _receipt_worker(path))
    return True


def _receipt_worker(path):
    while True:
        time.sleep(RECEIPT_POLL)          # first let the request that placed it save its records
        if _receipt_try(path):
            return
        try:
            age = time.time() - json.load(open(path)).get("created", 0)
        except Exception:
            return
        if age >= RECEIPT_WAIT:
            _receipt_try(path, final=True)
            return


def _receipt_try(path, final=False):
    """One pass at a held receipt. True when it is finished (sent, or already gone)."""
    try:
        todo = json.load(open(path))
    except Exception:
        return True
    orders = todo.get("orders") or []
    for o in orders:
        _refresh_bills(o)
        if final:
            _accept_untaxed_bill(o)
    missing = {o["oid"]: _bill_missing(o) for o in orders if _bill_missing(o)}
    if missing and not final:
        with open(path, "w") as f:
            json.dump(todo, f, default=str)
        return False
    if not _claim("receipt-send-" + orders[0]["oid"]):     # the worker and the sweep never both send
        return True
    for o in orders:
        _budget_true_up(o, _settle_actual(o))
        if missing.get(o["oid"]):
            o["bill_unconfirmed"] = [_VENDOR_NAMES.get(c, c) for c in missing[o["oid"]]]
        if os.path.exists(os.path.join(config.PENDING_DIR, o["oid"] + ".json")):
            _save_pending(o)
    _send_receipts_now(orders)
    if missing:
        _alert_ops(orders[0], "the vendors' final bill (receipt sent with an unconfirmed amount)",
                   "No final bill after %d minutes from: %s" % (RECEIPT_WAIT // 60, "; ".join(
                       "%s (%s)" % (k, ", ".join(v)) for k, v in missing.items())), placed=True)
    try:
        os.remove(path)
    except OSError:
        pass
    return True


def _receipt_sweep():
    """Finish held receipts whose background worker died (a restart). Run from the
    health check, which the keep-alive pings every few minutes."""
    import glob
    for path in glob.glob(os.path.join(config.PENDING_DIR, "receipt-*.todo")):
        try:
            age = time.time() - json.load(open(path)).get("created", 0)
        except Exception:
            continue
        if age >= RECEIPT_WAIT + 120:
            _receipt_try(path, final=True)
        elif age >= 60:
            _receipt_try(path)


def _send_receipt(o):
    return _send_receipts([o])

def _approval_link(key):
    """The email's ONE button, "Approve / reject order" (Jayce, 2026-12-10): it opens
    the approver's private Approvals page in the store at this request (sign-in
    required), and they approve or reject it THERE. So a mail scanner opening the
    link does nothing, a forwarded or CC'd copy can't approve, and the receipt names
    who really decided."""
    return config.PUBLIC_BASE_URL + "/approvals?order=" + key


# ---- approvals index: which requests are waiting for whom ----
# Every order is saved in PENDING_DIR, placed ones too, so the Approvals page reads
# this small index instead of opening every file. One entry per request (the group
# key when one checkout made two vendor orders).
def _aidx_path():
    return os.path.join(config.PENDING_DIR, "approvals-index.json")


def _aidx_load():
    try:
        with open(_aidx_path()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _aidx_merge(entries, only_new=False):
    """Add / update requests in the index (file-locked: several threads).
    only_new: never touch a request that is already there."""
    with budget._FileLock(os.path.join(config.PENDING_DIR, "approvals-index.lock")):
        d = _aidx_load()
        for key, fields in entries.items():
            if only_new and key in d:
                continue
            d.setdefault(key, {}).update(fields)
        tmp = _aidx_path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, _aidx_path())


def _aidx_set(key, **fields):
    _aidx_merge({key: fields})


def _short_items(orders):
    """'100 business cards, 1 Instrumentation Training, 2 T-Shirt' for the history list."""
    parts = []
    for o in orders:
        for l in o.get("print_lines") or []:
            if l.get("kind") == "card":
                parts.append("%s business cards" % l.get("qty"))
            elif l.get("kind") == "doc":
                d = catalog.by_id(l.get("id")) or {}
                parts.append("%s %s" % (l.get("qty"), d.get("title") or l.get("title") or "document"))
        for i in o.get("items") or []:
            parts.append("%s %s" % (i.get("qty") or 1, i.get("name") or (SWAG_BY_ID.get(i.get("id")) or {}).get("name", "")))
    text = ", ".join(p for p in parts if p.strip())
    return text if len(text) <= 90 else text[:87].rsplit(",", 1)[0] + ", ..."


def _aidx_entry(key, rec, orders):
    return {"approver": (rec.get("approver_pending") or "").lower(),
            "orderer": (rec.get("orderer_email") or "").lower(),
            "orderer_name": orders[0].get("orderer", "") if orders else "",
            "oids": [o["oid"] for o in orders], "total": _total_of(orders) if orders else "",
            "summary": _short_items(orders),
            "status": rec.get("status", "pending"), "created": _when(orders[0]["oid"]) if orders else ""}


def _when_dt(t):
    return _when("X-%s" % t.strftime("%Y%m%d-%H%M%S"))


def _request_outcome(rec, orders):
    """approved / partial / failed / rejected / pending for a request from its order
    records, or None when it isn't an approval outcome (e.g. awaiting payment)."""
    st = [o.get("status") for o in orders]
    if rec.get("status") == "pending" and all(x == "pending" for x in st):
        return "pending"
    if st and all(x == "rejected" for x in st):
        return "rejected"
    placed = sum(1 for x in st if x == "placed")
    if placed:
        return "approved" if placed == len(st) else "partial"
    if st and all(x in ("failed", "placed", "rejected") for x in st):
        return "failed"
    return None


def _aidx_backfill():
    """Once: add the requests decided before the Approvals page existed (2026-12-10,
    approved straight from the email), so History shows them too."""
    mark = os.path.join(config.PENDING_DIR, "approvals-index.backfilled")
    if os.path.exists(mark):
        return
    try:
        have, found = _aidx_load(), {}
        for fn in sorted(os.listdir(config.PENDING_DIR)):
            if not fn.endswith(".json") or fn.startswith("approvals-index"):
                continue
            try:
                with open(os.path.join(config.PENDING_DIR, fn)) as f:
                    rec = json.load(f)
            except (OSError, ValueError):
                continue
            if (not isinstance(rec, dict) or not rec.get("oid") or rec["oid"] in have
                    or rec.get("approval_group") or not rec.get("approver_pending")):
                continue
            orders = _request_orders(rec)
            out = _request_outcome(rec, orders) if orders else None
            if not out:
                continue
            e = _aidx_entry(rec["oid"], dict(rec, status=out), orders)
            if out != "pending":
                d = next((o for o in orders if o.get("approver")), {})
                when = d.get("decided_at") or datetime.datetime.fromtimestamp(
                    os.path.getmtime(os.path.join(config.PENDING_DIR, fn)), datetime.timezone.utc
                ).replace(tzinfo=None).isoformat(timespec="seconds")
                e.update(decided_by=(d.get("approver") or "").lower(), decided_by_name=d.get("approver_name", ""),
                         decided_at=when, decided_at_h=_when_dt(datetime.datetime.fromisoformat(when)),
                         reason=d.get("reject_reason", ""))
            found[rec["oid"]] = e
        if found:
            _aidx_merge(found, only_new=True)
        with open(mark, "w") as f:
            f.write(datetime.datetime.now().isoformat(timespec="seconds"))
    except Exception:
        app.logger.exception("approvals history backfill failed")


def _approval_reason(orders):
    """Why this order is in the manager's inbox, in one line."""
    over = next((o for o in orders if o.get("over_budget")), None)
    if over:
        left = over.get("budget_left")
        return ("The swag goes over their swag budget%s." %
                (" (%s left of %s this period)" % (_money(left), _money(config.FSE_BUDGET_USD))
                 if left is not None else ""))
    if orders[0].get("role") == config.ROLE_EMPLOYEE:
        return "Employees need a manager's OK for every company-card order."
    return "This order needs a manager's OK."


def _approval_message(orders, approver_email, key=None):
    """The approver's ONE email for a checkout: cards/documents AND swag together
    when the cart used both vendors, or just the one vendor's order when it
    didn't. One Approve link (`key`) places everything listed. Built so a manager
    sees WHAT (pictures: the exact products, the actual business card) and WHY
    (purpose, justification) before the buttons."""
    if isinstance(orders, dict):
        orders = [orders]
    o0 = orders[0]
    review_url = _approval_link(key or o0["oid"])
    m = md.Mail()
    total = _total_of(orders)
    who = md.esc(o0["orderer"])
    blocks = [md.tiles([("Total", md.esc(total), TOTAL_SUB),
                        ("Requested by", who, _ROLE_NAMES.get(o0.get("role"), md.esc(o0.get("role")))),
                        ("Purpose", md.esc(o0.get("purpose")))]),
              md.facts([("Why you", md.esc(_approval_reason(orders))),
                        ("For / event", md.esc(o0.get("recipient_ctx"))),
                        ("Requested", _when(o0["oid"])),
                        ("Email", _mailto(o0.get("orderer_email"), "Your MMS order request")),
                        ("Ship to", md.esc(o0.get("ship_summary")))])]
    if o0.get("justification"):
        blocks.append(md.quote("Their justification", md.esc(o0["justification"])))
    for o in orders:
        blocks += _order_block(m, o)
    if len(orders) > 1:
        blocks.append(md.costs([], "Combined total", md.esc(total), "both orders, %s" % TOTAL_SUB))
    blocks += _card_previews(m, orders)
    blocks.append(md.buttons([("Approve / reject order", review_url, "primary")]))
    html = md.page(m, "approval", "Approval needed", "%s is requesting %s" % (who, md.esc(total)),
                   "%s on the company card" % md.esc(_stores_text(orders)), blocks,
                   foot=("The button opens your <b>Approvals</b> page in the MMS store (sign in with your MMS "
                         "account). Approve or reject the order there; nothing happens until you do. One decision "
                         "covers everything above. Approving places the order and sends accounting the receipt. "
                         "Rejecting tells %s, and nothing is ordered. %s" % (who, TAX_NOTE)),
                   preheader="%s is requesting %s for %s." % (who, md.esc(total), md.esc(o0.get("purpose"))))
    stores = " + ".join(o["store"] for o in orders)
    subj = "[MMS Approval] %s - %s - %s" % (o0["orderer"], stores, total)
    cc = [config.NOTIFY_EMAIL] if (config.NOTIFY_EMAIL or "").lower() != (approver_email or "").lower() else []
    return {"subject": subj, "html": html, "images": m.images, "to": [approver_email], "cc": cc}


def _notify_approver(orders, approver_email, key=None):
    return _send(_approval_message(orders, approver_email, key))


def _request_approval(orders, approver):
    """Save the pending order(s) and send the approver exactly ONE email.

    Two vendor orders from one checkout (cards/documents + swag) share a group
    approval key, so one Approve click places both. A single order is approved
    by its own id."""
    for o in orders:
        o["approver_pending"] = approver
    if len(orders) == 1:
        key = orders[0]["oid"]
    else:
        key = _oid("APRV")
        for o in orders:
            o["approval_group"] = key
        _save_pending({"oid": key, "group": [o["oid"] for o in orders], "status": "pending",
                       "approver_pending": approver, "orderer_email": orders[0].get("orderer_email", "")})
    for o in orders:
        _save_pending(o)
        _log(o)
    rec = {"approver_pending": approver, "orderer_email": orders[0].get("orderer_email", ""), "status": "pending"}
    _aidx_set(key, **_aidx_entry(key, rec, orders))
    sent, _ = _notify_approver(orders, approver, key)
    return key, sent

def _save_pending(o):
    with open(os.path.join(config.PENDING_DIR, o["oid"] + ".json"), "w") as f:
        json.dump(o, f, indent=2)

def _claim(oid):
    """Atomically claim a pending order for placement. O_EXCL makes this a
    single winner across gunicorn workers, so two clicks can't place it twice."""
    try:
        fd = os.open(os.path.join(config.PENDING_DIR, oid + ".claim"),
                     os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, datetime.datetime.now().isoformat().encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False

def _load_pending(oid):
    p = os.path.join(config.PENDING_DIR, oid + ".json")
    return json.load(open(p)) if os.path.exists(p) else None


def _num(v, default=0.0):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return default


def _printful_parts(order, items):
    """(items, recipient) exactly as Printful receives them. Used for BOTH the
    real order and the pre-payment cost estimate, so the employee is charged
    for precisely the order that gets placed."""
    pf_items = []
    for i in items:
        pf = SWAG_BY_ID.get(i.get("id"), {}).get("printful", {})
        pid = pf.get("product_id")
        logo_key = branding.item_valid_logo(SWAG_BY_ID.get(i.get("id")), i.get("color"), i.get("logo"))
        color = (pf.get("color_map") or {}).get(i.get("color"), i.get("color"))
        vid = printful.resolve_variant(pid, color, i.get("size")) if pid else None
        if vid:
            # Use the SAME placement + position the storefront mockup was
            # rendered with (frozen into the catalog by
            # `gen_products.py printspec`), so the printed garment matches
            # the preview. Without these Printful auto-fits the artwork to
            # the whole print area — e.g. a 12" tee print vs the 7.7" shown.
            f = {"type": pf.get("print_placement") or "default",
                 "url": branding.item_logo_url(SWAG_BY_ID.get(i.get("id")), logo_key)}
            if pf.get("print_position"):
                f["position"] = pf["print_position"]
            # A product made of several printed pieces gets the logo on EVERY piece: the
            # Set of Pin Buttons is five pins, one placement each (front, first .. fourth);
            # with only `front` Printful printed ONE logo pin and four blank ones (found
            # 2026-12-15; same price either way, checked with Printful's estimate).
            files = [f] + [dict(f, type=t) for t in pf.get("extra_placements") or []]
            it_item = {"variant_id": vid, "quantity": int(i.get("qty", 1)), "files": files}
            if SWAG_BY_ID.get(i.get("id"), {}).get("decoration") == "embroidery":
                # The option id is PLACEMENT-specific (thread_colors_chest_left,
                # thread_colors_front_large, ...) and the value must come from
                # Printful's fixed thread palette — either wrong is a hard 400.
                it_item["options"] = [{"id": pf.get("thread_option") or "thread_colors",
                                       "value": branding.printful_threads(logo_key)}]
            pf_items.append(it_item)
        else:
            # Never drop a line quietly: an item Printful can't match (discontinued product,
            # colour/size gone) must fail the order, not vanish from it while the shopper
            # is told everything was placed.
            raise RuntimeError("Printful has no variant for %s in %s / %s (product %s)"
                               % (i.get("name") or i.get("id"), i.get("color"), i.get("size"), pid))
    sh = order.get("_ship", {})
    rcpt = {"name": (sh.get("firstName","") + " " + sh.get("lastName","")).strip() or "MMS Team",
            "address1": sh.get("addressLine1",""), "city": sh.get("city",""),
            "state_code": sh.get("state",""), "country_code": (sh.get("country") or "US"),
            "zip": sh.get("postCode",""), "email": sh.get("email",""), "phone": sh.get("phone","")}
    if sh.get("addressLine2"):
        rcpt["address2"] = sh["addressLine2"]          # suite / apt — was being dropped
    return pf_items, rcpt


# ---------------- personal card: the employee pays EVERYTHING ----------------
# Jayce 2026-11-17: a personal-card purchase must cost MMS nothing. The vendor
# always bills MMS's account (their APIs can't charge a different card), so the
# employee pays MMS — via Stripe — the vendor's EXACT charge for the order
# (items at today's price, shipping, one-time fees, sales tax) plus the card fee.
PERSONAL_CARD_VENDORS = ("printful",)   # vendors that quote their full charge, tax included, before ordering

def _card_fee(amount):
    """The card processing fee to add so that, after the card processor takes
    its cut of the WHOLE charge, MMS still nets `amount`."""
    p = config.STRIPE_FEE_PCT / 100.0
    cents = int(round(amount * 100))
    gross = int(math.ceil((cents + config.STRIPE_FEE_FIXED * 100) / (1 - p) - 1e-9))
    return round((gross - cents) / 100.0, 2)


def _personal_charge(ship, items):
    """What the employee pays for these swag items, shipped to `ship`.
    Returns (breakdown, "") or (None, reason for the shopper). When the vendor
    can't give its full cost up front we refuse rather than guess."""
    chans = {SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor") for i in items}
    if not items or not chans <= set(PERSONAL_CARD_VENDORS):
        return None, "These items can't be paid for with your own card. Please use the company card."
    pf_items, rcpt = _printful_parts({"_ship": ship}, items)
    if len(pf_items) != len(items):
        return None, "We couldn't price one of these items. Please try again, or use the company card."
    st, res = printful.estimate_costs(pf_items, rcpt)
    c = ((res or {}).get("result") or {}).get("costs") if (st == 200 and isinstance(res, dict)) else None
    if (not isinstance(c, dict) or _num(c.get("total"), None) is None
            or (c.get("currency") or "USD").upper() != config.CURRENCY.upper()):
        app.logger.warning("Printful estimate failed: %s %s", st, str(res)[:300])
        return None, ("We couldn't get the exact cost (including sales tax) from the vendor, "
                      "so nothing was charged. Please try again in a minute.")
    cents = lambda k: int(round(_num(c.get(k)) * 100))
    vendor, goods, shipc = cents("total"), cents("subtotal"), cents("shipping")
    setup, tax = cents("digitization"), cents("tax") + cents("vat")
    other = vendor - goods - shipc - setup - tax      # remaining vendor fees, less any discount
    if other < 0:                                      # a discount: it lowers the items line
        goods, other = goods + other, 0
    if goods < 0 or vendor <= 0:
        return None, "The vendor returned a price we can't use. Please use the company card."
    fee = int(round(_card_fee(vendor / 100.0) * 100))
    d = lambda x: round(x / 100.0, 2)
    return {"vendor": "printful", "items": d(goods), "shipping": d(shipc), "setup": d(setup),
            "other": d(other), "tax": d(tax), "vendor_total": d(vendor),
            "card_fee": d(fee), "total": d(vendor + fee)}, ""


def _personal_packages(ship, items):
    """Delivery of a personal-card order (Printful, Standard shipping), for the cart
    and the receipt. [] when Printful can't say."""
    if config.PRINTFUL_MODE == "dry" or not config.PRINTFUL_API_KEY:
        return []
    try:
        pf_items, rcpt = _printful_parts({"_ship": ship}, items)
        opts = [o for o in _printful_speeds(pf_items, rcpt) if o["id"] == "STANDARD"]
        return [_package("printful", items, opts, "STANDARD",
                         "Printful's own dates, including the time to make the items.")] if opts else []
    except Exception:
        app.logger.exception("could not get the delivery dates of a personal-card order")
        return []


# ---------------- shipping: one package per vendor, its speeds, its arrival ----------------
# Jayce 2026-12-14: "what people are seeing upon checkout is accurate" and "provide the
# employees options for delivery dates as FSEs may need things expedited, including
# apparel". A cart ships as up to three packages (Gelato: cards + documents; Printful;
# Printify), each with its own speeds, price and arrival:
#   Gelato   -> its quote's methods and dates (gelato.shipping_options; unchanged)
#   Printful -> its own rates for this exact package: Standard, and Express when it
#               offers it, with ITS delivery dates (they include making the items)
#   Printify -> Standard and Priority at its prices. Printify quotes NO delivery date
#               before an order exists, so the store shows an ESTIMATE and says so:
#               Printify's average business days to make the item (read live) + its
#               catalog's transit days.
# The speed picked rides to the vendor's order (order["ship_methods"]) and its price is
# part of the vendors' quote, so the total, the approval and the receipt all carry it.
SHIP_DEFAULT = {"printful": "STANDARD", "printify": "standard"}
SHIP_GONE = ("The shipping option you picked is no longer offered for these items and this address. "
             "Please choose a shipping option again.")
_PF_SPEEDS = {"STANDARD": "Standard", "PRINTFUL_FAST": "Express"}
# Printify's help center: Priority travels in 2-3 business days (making the item takes
# just as long). Its catalog API lists no transit days for priority.
PRINTIFY_PRIORITY_TRANSIT = (2, 3)


def _today():
    return anniversary._today()


def _holidays(year):
    """The days US makers and carriers are closed (observed dates)."""
    d = datetime.date
    def nth(month, weekday, n):                 # n-th weekday of a month; n=-1 = the last
        if n > 0:
            first = d(year, month, 1)
            return first + datetime.timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))
        last = d(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
        return last - datetime.timedelta(days=(last.weekday() - weekday) % 7)
    def observed(day):                          # Saturday -> Friday, Sunday -> Monday
        return day - datetime.timedelta(days=1) if day.weekday() == 5 else \
            day + datetime.timedelta(days=1) if day.weekday() == 6 else day
    return {observed(d(year, 1, 1)), nth(5, 0, -1), observed(d(year, 7, 4)), nth(9, 0, 1),
            nth(11, 3, 4), observed(d(year, 12, 25)), observed(d(year + 1, 1, 1))}


def _add_workdays(day, n):
    """`day` plus n business days (weekends and the holidays above don't count)."""
    n = int(n)
    while n > 0:
        day += datetime.timedelta(days=1)
        if day.weekday() < 5 and day not in _holidays(day.year):
            n -= 1
    return day


def _iso_day(v):
    v = str(v or "")[:10]
    return v if re.match(r"^\d{4}-\d{2}-\d{2}$", v) else None


def _day_text(iso):
    try:
        d = datetime.date.fromisoformat(iso)
        return "%s %d" % (d.strftime("%b"), d.day)
    except (TypeError, ValueError):
        return ""


def _days_text(lo, hi):
    """'Dec 23 - 25', 'Dec 26 - Jan 7', 'Dec 18' or ''."""
    a, b = _day_text(lo), _day_text(hi or lo)
    if not a:
        return ""
    if a == b:
        return a
    return "%s \u2013 %s" % (a, b.split(" ")[1] if a.split(" ")[0] == b.split(" ")[0] else b)


def _pkg_names(its):
    return ["%s%s" % (i.get("name") or SWAG_BY_ID.get(i.get("id"), {}).get("name") or "Item",
                      " \u00d7%d" % int(i["qty"]) if int(i.get("qty", 1)) > 1 else "") for i in its]


def _printful_reason(res):
    """Printful's own words from an error reply, e.g. 'Recipient: Shipping address state
    and ZIP code don't match. ...', or ''."""
    try:
        err = (res or {}).get("error")
        d = json.loads(err) if isinstance(err, str) else (res or {})
        r = d.get("result") if isinstance(d.get("result"), str) else ((d.get("error") or {}).get("message") or "")
        return str(r or "").strip()
    except Exception:
        return ""


def _printful_speeds(pf_items, rcpt):
    """Printful's shipping choices for this exact package, cheapest first:
    [{"id", "label", "price", "min", "max", "estimated": False}], or [] when it
    couldn't list them. A dearer choice that arrives no sooner is left out, and so
    is the carbon-offset variant of Standard (same service, a few cents more)."""
    st, res = printful.shipping_rates(pf_items, rcpt)
    rows = res.get("result") if (st == 200 and isinstance(res, dict)) else None
    if not isinstance(rows, list):
        app.logger.warning("Printful shipping rates failed: %s %s", st, str(res)[:200])
        return []
    opts = []
    for r in rows:
        rid, price = str(r.get("id") or ""), _num(r.get("rate"), None)
        if not rid or price is None or "CARBON" in rid.upper():
            continue
        label = _PF_SPEEDS.get(rid) or re.sub(r"\s*\(.*$", "", str(r.get("name") or "")).strip() or rid.title()
        opts.append({"id": rid, "label": label, "price": price, "min": _iso_day(r.get("minDeliveryDate")),
                     "max": _iso_day(r.get("maxDeliveryDate")), "estimated": False})
    opts.sort(key=lambda o: (o["price"], o["id"] != "STANDARD"))
    keep = []
    for o in opts:
        if any(k["max"] and o["max"] and k["max"] <= o["max"] for k in keep):
            continue
        keep.append(o)
    return keep


def _printify_lead(its):
    """(average business days to make, business days in transit [lo, hi], days
    Printify allows itself to ship) for the slowest item of a Printify package, or
    None when its times aren't known."""
    prod, lo, hi, within = 0.0, 0, 0, 0
    for i in its:
        py = SWAG_BY_ID.get(i.get("id"), {}).get("printify") or {}
        lead = py.get("lead") or {}
        p = printify.production_days(py.get("blueprint_id"), py.get("print_provider_id"), lead.get("production_days"))
        t = (lead.get("transit_days") or {}).get("standard")
        if not p or not t:
            return None
        prod, lo, hi = max(prod, float(p)), max(lo, int(t[0])), max(hi, int(t[1]))
        within = max(within, int(lead.get("ship_within_days") or 0))
    return (prod, [lo, hi], within) if prod else None


def _printify_speeds(its, rates):
    """(choices, how the estimate was made) for a Printify package. rates =
    printify.shipping_rates(): {"standard": $, "priority": $}. Dates are the store's
    ESTIMATE from Printify's own numbers, counted in business days from today."""
    lead, today = _printify_lead(its), _today()
    def dates(lo, hi):
        if not lead:
            return None, None
        made = _add_workdays(today, int(math.ceil(lead[0] - 1e-9)))
        return _add_workdays(made, lo).isoformat(), _add_workdays(made, hi).isoformat()
    opts, pri = [], None
    lo, hi = dates(*lead[1]) if lead else (None, None)
    opts.append({"id": "standard", "label": "Standard", "price": rates["standard"], "min": lo, "max": hi, "estimated": True})
    if rates.get("priority") is not None and rates["priority"] > rates["standard"]:
        pri = (min(PRINTIFY_PRIORITY_TRANSIT[0], lead[1][0]), min(PRINTIFY_PRIORITY_TRANSIT[1], lead[1][1])) if lead else None
        lo, hi = dates(*pri) if pri else (None, None)
        opts.append({"id": "priority", "label": "Priority", "price": rates["priority"], "min": lo, "max": hi, "estimated": True})
    if not lead:
        return opts, "Printify gives no delivery date for this order."
    made = ("%.1f" % lead[0]).rstrip("0").rstrip(".")
    basis = ("Printify gives no delivery date, so this is an estimate from its own numbers: about %s business "
             "day%s to make it (its current average), then %d\u2013%d business days in the post%s." % (
                 made, "" if made == "1" else "s", lead[1][0], lead[1][1],
                 " (%d\u2013%d with Priority; making it takes just as long)" % pri if pri else ""))
    if lead[2]:
        basis += " Printify allows itself up to %d days to ship." % lead[2]
    return opts, basis


def _package(ch, its, opts, method, basis="", hint=""):
    """One vendor's shipment, as the cart, the approval and the receipt show it. parcels =
    how many boxes it really is: Printify sends a tumbler and a polo from two different
    print shops (and charges shipping for each), so that is two."""
    chosen = next((o for o in opts if o["id"] == method), None) or {}
    parcels = len({_ship_group(SWAG_BY_ID.get(i.get("id"), {})) for i in its}) or 1
    return {"key": ch, "vendor": _VENDOR_NAMES.get(ch, ch), "names": _pkg_names(its),
            "units": sum(int(i.get("qty", 1)) for i in its), "options": opts,
            "method": method, "method_label": chosen.get("label") or "Standard", "price": chosen.get("price"),
            "min": chosen.get("min"), "max": chosen.get("max"), "estimated": bool(chosen.get("estimated")),
            "basis": basis, "hint": hint, "parcels": parcels}


def _order_packages(packages):
    """The packages as kept on an order (no option lists)."""
    return [{k: p.get(k) for k in ("key", "vendor", "names", "units", "method", "method_label", "price",
                                   "min", "max", "estimated", "basis", "parcels")} for p in packages or []]


def _print_package(print_lines, q):
    """The cards + documents package (one Gelato shipment) from its quote."""
    return {"key": "gelato", "vendor": "Gelato", "names": [l.get("title") or "" for l in print_lines],
            "units": sum(int(l.get("qty") or 0) for l in print_lines),
            "method": q.get("method_uid"), "method_label": q.get("method_label") or "Standard",
            "price": q.get("shipping"), "min": _iso_day(q.get("delivery_min")), "max": _iso_day(q.get("delivery_max")),
            "estimated": False, "basis": "Gelato's own dates, including printing time."}


def _delivery_rows(order, placed=True):
    """An order's packages as rows for the cart's result, the Approvals page and the
    emails: [{"what", "speed", "when", "basis"}]."""
    rows = []
    for p in order.get("packages") or []:
        names = [n for n in p.get("names") or [] if n]
        boxes = " (in %d separate packages)" % p["parcels"] if (p.get("parcels") or 1) > 1 else ""
        rows.append({"what": (", ".join(names) or order.get("store", "")) + boxes, "vendor": p.get("vendor") or "",
                     "speed": p.get("method_label") or "Standard",
                     "price": _money(p["price"]) if isinstance(p.get("price"), (int, float)) else "",
                     "when": _arrival_text(p, order.get("quoted_on"), placed),
                     "estimated": bool(p.get("estimated")), "basis": p.get("basis") or ""})
    return rows


def _arrival_text(pkg, quoted_on=None, placed=True):
    """When a package arrives, in words. A request still waiting for approval keeps
    the dates quoted on the day it was made: they move out the longer it waits."""
    days = _days_text(pkg.get("min"), pkg.get("max"))
    if not days:
        return "No delivery date from %s" % (pkg.get("vendor") or "the vendor")
    text = ("Estimated " if pkg.get("estimated") else "Arrives ") + days
    if placed:
        # placed on a later day than it was priced, and the vendor gave no new date
        return text + (" as quoted on %s, before it was approved; it may arrive later" % _day_text(pkg["stale_since"])
                       if pkg.get("stale_since") else "")
    if not quoted_on or quoted_on == _today().isoformat():
        return text + " if approved today"
    return "%s if it had been approved on %s; approving later moves this out" % (text, _day_text(quoted_on))


def _refresh_arrivals(order, gelato_reply=None):
    """An order placed on a later day than it was priced (it waited for approval):
    update each package's dates so the receipt doesn't quote the day it was
    requested. Never fails an order: on any trouble the old dates stay, with the
    day they were quoted."""
    pkgs, today = order.get("packages") or [], _today().isoformat()
    if not pkgs or order.get("quoted_on") in (None, today):
        return
    try:
        groups = {}
        for i in order.get("items") or []:
            groups.setdefault(SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor"), []).append(i)
        for p in pkgs:
            new = None
            if p["key"] == "gelato" and isinstance(gelato_reply, dict):
                sh = gelato_reply.get("shipment") or {}
                new = (_iso_day(sh.get("minDeliveryDate")), _iso_day(sh.get("maxDeliveryDate")))
            elif p["key"] == "printful" and groups.get("printful") and config.PRINTFUL_MODE != "dry":
                pf_items, rcpt = _printful_parts(order, groups["printful"])
                o = next((o for o in _printful_speeds(pf_items, rcpt) if o["id"] == p.get("method")), None)
                new = (o["min"], o["max"]) if o else None
            elif p["key"] == "printify" and groups.get("printify"):
                o = next((o for o in _printify_speeds(groups["printify"], {"standard": 0, "priority": 1})[0]
                          if o["id"] == p.get("method")), None)
                new = (o["min"], o["max"]) if o else None
            if new and new[0]:
                p["min"], p["max"] = new[0], new[1]
            else:
                p["stale_since"] = order.get("quoted_on")
    except Exception:
        app.logger.exception("could not refresh the delivery dates of %s", order.get("oid"))


# ---------------- company card: the price shown is the vendors' WHOLE bill ----------------
# Jayce 2026-12-10: "the price in the store is the ENTIRE price that will be reflected
# on the accounting receipt". The first test order showed $42.07 for swag Printful
# billed at $58.16: Printful's $6.50-per-design embroidery setup fee and its real
# shipping were missing. So company-card swag is now priced as the vendors bill it:
#   Printful -> its own cost estimate for this exact order (items, shipping, setup
#               fees, sales tax), the same call the personal-card charge uses
#   Printify -> item costs (its catalog cost = what it bills) + its own shipping
#               quote to this address
#   emailed PO / Gelato swag -> catalog estimate
# Dry mode (tests, local) asks no vendor and uses the catalog estimate.
def _swag_quote(ship, items, methods=None, strict=False, choice=True):
    """(quote, "") or (None, reason for the shopper). quote = {"items", "shipping",
    "setup", "other", "tax", "total", "exact", "lines": [{"desc", "amount", "kind"}],
    "packages": [one per vendor shipment: its speed choices, the one in force, its
    price and arrival], "ship_methods": {vendor: the speed in force}}.
    methods = the speed picked per vendor ({"printful": "PRINTFUL_FAST", "printify":
    "priority"}); a vendor left out ships Standard. strict (the checkout): a pick the
    vendor no longer offers is refused with SHIP_GONE, never swapped for another speed
    or price. choice=False (anniversary gifts): Standard only.
    Raises RuntimeError when the catalog no longer matches the vendor (e.g. Printful
    has no variant for an item): that needs a person, not a retry."""
    methods = methods if (choice and isinstance(methods, dict)) else {}
    groups = {}
    for i in items:
        groups.setdefault(SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor"), []).append(i)
    tot = {"items": 0, "shipping": 0, "setup": 0, "other": 0, "tax": 0}      # cents
    lines, exact, packages = [], True, []
    est_tax, untaxed = {}, []                  # {vendor: our sales tax estimate}, vendors we couldn't estimate
    c = lambda x: int(round(_num(x) * 100))
    for ch in sorted(groups):
        its, name = groups[ch], _VENDOR_NAMES.get(ch, ch)
        goods = sum(c(i["price"]) * int(i["qty"]) for i in its)
        part = None
        method = SHIP_DEFAULT.get(ch, "standard")
        want = str(methods.get(ch) or method)
        opts, basis, hint = [], "", ""
        if ch == "printful" and config.PRINTFUL_MODE != "dry" and config.PRINTFUL_API_KEY:
            pf_items, rcpt = _printful_parts({"_ship": ship}, its)          # RuntimeError: see above
            opts = _printful_speeds(pf_items, rcpt)
            if want != method:
                if any(o["id"] == want for o in opts):
                    method = want
                elif strict:
                    return None, SHIP_GONE
            basis = "Printful's own dates, including the time to make the items." if opts else \
                "Printful couldn't give a delivery date just now."
            if choice and len(opts) < 2:
                hint = ("Printful offers Express on some items only, and only when every item in the package "
                        "qualifies." if rcpt.get("phone") else
                        "Add a phone number to see whether Express is offered: the carrier needs one.")
            st, res = printful.estimate_costs(pf_items, rcpt, **({"shipping": method} if method != "STANDARD" else {}))
            k = ((res or {}).get("result") or {}).get("costs") if (st == 200 and isinstance(res, dict)) else None
            if not isinstance(k, dict) or _num(k.get("total"), None) is None:
                app.logger.warning("Printful estimate failed: %s %s", st, str(res)[:300])
                why = _printful_reason(res)
                if st == 400 and why.lower().startswith("recipient"):      # the address, not a hiccup
                    return None, ("Printful can't ship to this address: %s Nothing was ordered."
                                  % why.split(":", 1)[-1].strip())
                return None, ("Printful couldn't give us the exact price for the swag right now, so nothing was "
                              "ordered. Please try again in a minute.")
            part = {"items": c(k.get("subtotal")), "shipping": c(k.get("shipping")),
                    "setup": c(k.get("digitization")), "tax": c(k.get("tax")) + c(k.get("vat"))}
            part["other"] = c(k.get("total")) - sum(part.values())            # other fees, less discounts
            if part["other"] < 0:
                part["items"], part["other"] = part["items"] + part["other"], 0
        elif ch == "printify" and config.PRINTIFY_MODE != "dry" and config.PRINTIFY_API_KEY:
            rates, why = printify.shipping_rates(_printify_lines(its), ship)
            if not rates:
                app.logger.warning("Printify shipping quote failed: %s", why)
                return None, ("Printify couldn't price the shipping for the apparel right now, so nothing was "
                              "ordered. Please try again in a minute.")
            opts, basis = _printify_speeds(its, rates)
            if want != method:
                if any(o["id"] == want for o in opts):
                    method = want
                elif strict:
                    return None, SHIP_GONE
            shipd = next(o["price"] for o in opts if o["id"] == method)
            part = {"items": goods, "shipping": c(shipd), "setup": 0, "other": 0, "tax": 0}
            # Printify adds sales tax after ordering and quotes none: estimate it (salestax.py)
            wear = sum(c(i["price"]) * int(i["qty"]) for i in its
                       if SWAG_BY_ID.get(i.get("id"), {}).get("group") == "Apparel")
            t = salestax.printify_tax(ship, (goods - wear) / 100.0, wear / 100.0, float(shipd))
            if t is None:
                untaxed.append(name)
            elif t:
                part["tax"], est_tax[name] = t, t / 100.0
        else:
            if strict and want != method:
                return None, SHIP_GONE
            exact = False
            part = {"items": goods, "shipping": c(estimate_shipping(its)), "setup": 0, "other": 0, "tax": 0}
            opts = [{"id": method, "label": "Standard", "price": part["shipping"] / 100.0,
                     "min": None, "max": None, "estimated": True}]
        if not choice:
            opts = [o for o in opts if o["id"] == method]
        if not any(o["id"] == method for o in opts):       # the vendor priced it but listed no speeds
            opts = [{"id": method, "label": "Standard", "price": part["shipping"] / 100.0,
                     "min": None, "max": None, "estimated": False}] + opts
        pkg = _package(ch, its, opts, method, basis, hint)
        pkg["price"] = part["shipping"] / 100.0             # what the vendor's own quote charges for it
        packages.append(pkg)
        for key in tot:
            tot[key] += part[key]
        est = "" if (ch in ("printful", "printify") and exact) else ", estimated"
        speed = "" if method == SHIP_DEFAULT.get(ch, "standard") else ", " + pkg["method_label"]
        lines.append(("shipping", "Shipping (%s%s%s)" % (name, speed, est), part["shipping"]))
        if part["setup"]:
            lines.append(("setup", "Embroidery setup (%s, one-time per design)" % name, part["setup"]))
        if part["other"]:
            lines.append(("other", "Other fees (%s)" % name, part["other"]))
        if part["tax"]:
            lines.append(("tax", "Sales tax (%s%s)" % (name, ", estimated" if name in est_tax else ""), part["tax"]))
    out = [{"desc": "Items", "amount": tot["items"] / 100.0, "kind": "items"}]
    order = {"shipping": 0, "setup": 1, "other": 2, "tax": 3}
    out += [{"desc": d, "amount": a / 100.0, "kind": k} for k, d, a in sorted(lines, key=lambda x: order[x[0]])]
    q = {k: round(v / 100.0, 2) for k, v in tot.items()}
    q.update(total=round(sum(tot.values()) / 100.0, 2), exact=exact, lines=out, packages=packages,
             ship_methods={p["key"]: p["method"] for p in packages}, est_tax=est_tax, untaxed=untaxed)
    return q, ""


def _print_quote(oid, print_lines, ship, pick=None):
    """Gelato's live quote for the cards + documents, plus our estimate of the sales tax
    it will add (it quotes none): q["tax"], and "tax" on every shipping choice because
    Gelato taxes shipping too. q["total"] is the whole bill; tax None = couldn't estimate."""
    q = gelato.quote_summary(oid, _print_quote_products(print_lines), ship, pick=pick)
    if not q.get("ok"):
        return q
    for o in q["options"]:
        t = salestax.gelato_tax(ship, q["items"], o["price"])
        o["tax"] = None if t is None else t / 100.0
    q["tax"] = next((o["tax"] for o in q["options"] if o["uid"] == q["method_uid"]), None)
    q["total"] = round(q["items"] + q["shipping"] + (q["tax"] or 0), 2)
    return q


def _live_vendor(ch):
    return {"gelato": config.GELATO_MODE, "printful": config.PRINTFUL_MODE,
            "printify": config.PRINTIFY_MODE}.get(ch) == "live"


def _swag_channels(o):
    return sorted({SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor") for i in o.get("items") or []})


def _bill_missing(o):
    """The LIVE vendors on this order that haven't said what they bill yet."""
    if o.get("payment") == "personal" or o.get("status") not in ("placed", None):
        return []
    miss = []
    if o.get("print_lines") and _live_vendor("gelato") and not isinstance(o.get("gelato_charged"), (int, float)):
        miss.append("gelato")
    keys = {"printful": "printful_result", "printify": "printify_result", "gelato": "gelato_result"}
    for ch in _swag_channels(o):
        if ch in keys and _live_vendor(ch) and ch not in miss \
                and not isinstance((o.get(keys[ch]) or {}).get("charged"), (int, float)):
            miss.append(ch)
    return miss


def _note_printify_bill(o, po):
    """Record Printify's bill from its order record, but only once it is final
    (printify.bill_final). Until then the order keeps our estimate, and a live receipt waits."""
    rec = o.setdefault("printify_result", {})
    if printify.bill_final(po, rec.get("seen")):
        rec.update(charged=printify.charged(po), tax=printify.tax(po))
    rec["seen"] = printify.charged(po)


def _accept_untaxed_bill(o):
    """The wait is over and Printify still shows no tax. Where our own estimate is $0 too (no
    sales tax there, or clothing in Minnesota) that IS its bill. Anywhere else it isn't."""
    rec = o.get("printify_result") or {}
    expected = any(l.get("kind") == "tax_est" and l.get("vendor") == "Printify" for l in o.get("lines") or [])
    if "printify" in _bill_missing(o) and rec.get("seen") is not None and not expected:
        rec.update(charged=rec["seen"], tax=0.0)


def _refresh_bills(o):
    """Ask each vendor whose bill is still missing for its record again (read-only)."""
    for ch in _bill_missing(o):
        try:
            if ch == "printify" and o.get("printify_order_id"):
                st, po = printify.get_order(o["printify_order_id"])
                if st == 200:
                    _note_printify_bill(o, po)
            elif ch == "printful":
                pid = (o.get("printful_result") or {}).get("id")
                rec = None
                if pid:
                    st, r = printful._req("GET", "/orders/%s" % pid)
                    rec = (r or {}).get("result") if st == 200 and isinstance(r, dict) else None
                rec = rec or printful.find_order(o["oid"])
                tot = _num(((rec or {}).get("costs") or {}).get("total"), None)
                if tot is not None:
                    o.setdefault("printful_result", {})["charged"] = tot
            elif ch == "gelato":
                gid = o.get("gelato_order_id") or (gelato.find_order(o["oid"]) or {}).get("id")
                st, d = gelato.get_order(gid) if gid else (0, None)
                if st == 200:
                    if o.get("print_lines"):
                        o["gelato_charged"], o["gelato_tax"] = gelato.charged(d), gelato.tax(d)
                    else:
                        o.setdefault("gelato_result", {}).update(charged=gelato.charged(d), tax=gelato.tax(d))
        except Exception:
            app.logger.exception("could not read %s's bill for %s", ch, o.get("oid"))


def _est_tax_line(vendor, amount):
    """An order line for our sales tax estimate (None: we couldn't make one, and the total
    doesn't have it). _settle_actual takes it off again when the vendor's own figure arrives."""
    if amount is None:
        return {"desc": "Sales tax (%s) - added after ordering, not in this total" % vendor, "qty": "",
                "line": "not known yet", "kind": "tax_est", "vendor": vendor, "amount": 0}
    return {"desc": "Sales tax (%s, estimated)" % vendor, "qty": "", "line": _money(amount),
            "kind": "tax_est", "vendor": vendor, "amount": round(float(amount), 2)}


def _late_taxes(o):
    """[(vendor, tax)] for the vendors that add sales tax only after ordering, so our
    checkout price had an estimate at most (Gelato, Printify; Printful quotes its own).
    Includes a vendor that billed NO tax (0.0); leaves out one that hasn't said."""
    out = []
    if o.get("print_lines"):
        out.append(("Gelato", o.get("gelato_tax")))
    chans = _swag_channels(o)
    if "gelato" in chans:
        out.append(("Gelato", (o.get("gelato_result") or {}).get("tax")))
    if "printify" in chans:
        out.append(("Printify", (o.get("printify_result") or {}).get("tax")))
    return [(v, round(float(t), 2)) for v, t in out if isinstance(t, (int, float))]


def _budget_true_up(o, diff):
    """An FSE's swag budget carries what the vendors really billed."""
    if diff and o.get("items") and o.get("payment") == "company" \
            and budget.budget_for(o.get("role")) is not None:
        if diff > 0:
            budget.add_spend(o.get("orderer_email", ""), diff)
        else:
            budget.release(o.get("orderer_email", ""), -diff, budget.budget_for(o.get("role")))


def _vendor_bill(o):
    """What the vendors actually billed for this order (from their replies), or
    None unless EVERY vendor on it said so."""
    amounts = []
    if o.get("print_lines"):
        amounts.append(o.get("gelato_charged"))
    keys = {"printful": "printful_result", "printify": "printify_result", "gelato": "gelato_result"}
    for ch in sorted({SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor") for i in o.get("items") or []}):
        amounts.append((o.get(keys.get(ch, "-")) or {}).get("charged"))
    if amounts and all(isinstance(a, (int, float)) for a in amounts):
        return round(sum(amounts), 2)
    return None


def _settle_actual(o):
    """After the vendors accept a company-card order: record what they actually bill.
    Normally that IS the price shown at checkout. If not (a vendor repriced in
    between, or added tax), the order and its receipt carry the vendors' figure, so
    accounting's receipt matches the card statement, with a line saying by how much
    it moved. Returns billed - quoted (0 when equal or unknown)."""
    if o.get("payment") == "personal":
        return 0                                   # reconciled against the card payment instead
    billed = _vendor_bill(o)
    quoted = o.get("checkout_usd", o.get("_total_usd"))
    if billed is None or quoted is None:
        return 0
    prev = float(o.get("_total_usd") or quoted)
    o.setdefault("checkout_usd", quoted)                     # what it was at checkout, kept once
    o.setdefault("checkout_total", o.get("total"))
    o.setdefault("checkout_lines", list(o.get("lines") or []))
    o["vendor_billed"] = billed
    diff = round(billed - float(quoted), 2)
    kept, extra, left = list(o["checkout_lines"]), [], diff
    for vendor, tax in _late_taxes(o):                     # named, so accounting can book it
        est = [l for l in kept if l.get("kind") == "tax_est" and l.get("vendor") == vendor]
        kept = [l for l in kept if l not in est]           # the vendor's figure replaces our estimate
        if tax >= 0.005:
            extra.append({"desc": "Sales tax (%s)" % vendor, "qty": "", "line": _money(tax), "kind": "tax"})
        left = round(left - tax + sum(float(l.get("amount") or 0) for l in est), 2)
    if abs(left) >= 0.01:
        extra.append({"desc": "Vendor's final bill was %s the price at checkout (%s)"
                              % ("above" if left > 0 else "below", o["checkout_total"]),
                      "qty": "", "line": ("+" if left > 0 else "-") + _money(abs(left))})
    o["lines"] = kept + extra
    if abs(diff) >= 0.01:
        o["quoted_total"] = o["checkout_total"]
        o["total"], o["_total_usd"] = _money(billed), billed
    else:
        o["total"], o["_total_usd"] = o["checkout_total"], quoted
    return round(float(o["_total_usd"]) - prev, 2)


def _swag_bills_mms(items):
    """True when placing these swag items would really bill MMS: a live vendor,
    or an emailed PO (a real purchase order)."""
    for i in items:
        ch = SWAG_BY_ID.get(i.get("id"), {}).get("fulfillment", "vendor")
        if ch == "printful" and config.PRINTFUL_MODE == "live" and config.PRINTFUL_API_KEY:
            return True
        if ch == "printify" and config.PRINTIFY_MODE == "live" and config.PRINTIFY_API_KEY:
            return True
        if ch == "gelato" and config.GELATO_MODE == "live":
            return True
        if ch == "vendor" and config.VENDOR_EMAIL:
            return True
    return False


def personal_pay_mode():
    """How 'My own card' works right now:
      stripe -> the employee pays the full cost by card before the order is placed
      demo   -> test mode: the swag vendors aren't live, so nothing is bought
      off    -> a swag vendor is live but Stripe isn't set up. Offering it would
                place a 'personal' order that MMS pays for, so it's hidden."""
    if stripe_pay.enabled():
        return "stripe"
    published = [s for s in SWAG_BY_ID.values() if s.get("published")]
    return "off" if _swag_bills_mms(published) else "demo"


def _reconcile_personal(o):
    """After the vendor accepts a paid personal-card order, compare what it
    actually charged MMS with what the employee paid for it.
      overpaid  -> refund the difference to their card automatically
      underpaid -> alert ops (a card can't be silently charged again)
    The refund is the vendor difference itself: the card processor keeps its fee
    on a refund, so this leaves MMS netting exactly the vendor's charge."""
    ch = o.get("charge") or {}
    actual = (o.get("printful_result") or {}).get("charged")
    if not ch or actual is None:
        return
    o["vendor_charged"] = actual
    diff = round(float(ch["vendor_total"]) - float(actual), 2)
    if diff >= 0.01:
        rid, err = stripe_pay.refund(o.get("stripe_payment_intent"), diff, o["oid"])
        if rid:
            o["refund"] = {"id": rid, "amount": diff}
            o["lines"].append({"desc": "Refund to your card (the vendor charged less than quoted)",
                               "qty": "", "line": "-" + _money(diff)})
            o["total"] = _money(float(ch["total"]) - diff)
        else:
            _alert_ops(o, "refund the employee %s in Stripe by hand - the vendor charged MMS less "
                          "than they paid and the automatic refund failed" % _money(diff), err, placed=True)
    elif diff <= -0.01:
        _alert_ops(o, "the vendor charged MMS %s more than the employee paid for this "
                      "personal-card order - collect it from them" % _money(-diff),
                   "Quoted to the employee: %s. Charged by the vendor: %s."
                   % (_money(ch["vendor_total"]), _money(actual)), placed=True)


def _printify_lines(items):
    """Printify line items: the catalog item's PRODUCT (which carries the MMS logo
    Printify previewed) + the variant for the chosen colour and size."""
    out = []
    for i in items:
        spec = SWAG_BY_ID.get(i.get("id"), {}).get("printify") or {}
        vid = (spec.get("variants") or {}).get("%s|%s" % (i.get("color"), i.get("size") or ""))
        if not (spec.get("product_id") and vid):
            raise RuntimeError("No Printify variant for %s in %s / %s"
                               % (i.get("name") or i.get("id"), i.get("color"), i.get("size")))
        out.append({"product_id": spec["product_id"], "variant_id": vid, "quantity": int(i.get("qty", 1))})
    return out


def _run_later(fn):
    """Background work that must not hold up the shopper's request (tests run it inline)."""
    threading.Thread(target=fn, daemon=True).start()


PRINTIFY_LATER_TRIES = 30       # background retries ...
PRINTIFY_LATER_PAUSE = 20       # ... this many seconds apart (about 10 minutes in all)


def _printify_todo_path(pid):
    return os.path.join(config.PENDING_DIR, "printify-%s.todo" % pid)


def _printify_act(order, pid, action, why):
    """Cancel or release a held Printify order. Printify refuses both while it is
    still calculating costs (seconds after creation, sometimes longer), so:
      1. try briefly inside the request;
      2. keep trying in the background for about 10 minutes;
      3. the job is also written to disk (PENDING_DIR/printify-<id>.todo), so the
         health-check sweep finishes it even if the server restarts meanwhile.
    Ops is emailed only if all of that fails - loudly, because Printify releases
    held orders to production on its own after its approval delay (24 h)."""
    fn = printify.cancel if action == "cancel" else printify.send_to_production
    flag = "cancelled" if action == "cancel" else "sent_to_production"

    def attempt(wait):
        printify.wait_until_ready(pid, max_wait=wait)
        st, res = fn(pid)
        if st not in (200, 201):
            printify.wait_until_ready(pid, max_wait=wait)
            st, res = fn(pid)                                 # one retry
        return st in (200, 201), res

    ok, res = attempt(12)
    order.setdefault("printify_result", {})[flag] = ok
    if ok:
        return
    if action == "cancel":
        msg = ("cancel Printify order %s by hand NOW (%s) - otherwise Printify sends it to production "
               "automatically" % (pid, why))
    else:
        msg = ("Printify order %s was accepted but NOT sent to production - release it in the Printify "
               "dashboard (Orders)" % pid)
    todo = {"pid": pid, "action": action, "msg": msg, "created": time.time(), "alerted": False,
            "order": json.loads(json.dumps(order, default=str))}
    with open(_printify_todo_path(pid), "w") as f:
        json.dump(todo, f)

    def later():
        res2 = None
        for n in range(PRINTIFY_LATER_TRIES):
            ok2, res2 = attempt(30)
            if ok2:
                app.logger.info("Printify order %s %s after waiting", pid, flag)
                try:
                    os.remove(_printify_todo_path(pid))
                except OSError:
                    pass
                return
            if n + 1 < PRINTIFY_LATER_TRIES:
                time.sleep(PRINTIFY_LATER_PAUSE)
        _printify_alert_once(pid, res2)
    _run_later(later)


def _printify_alert_once(pid, detail):
    path = _printify_todo_path(pid)
    try:
        todo = json.load(open(path))
    except Exception:
        return
    if todo.get("alerted"):
        return
    todo["alerted"] = True
    with open(path, "w") as f:
        json.dump(todo, f)
    _alert_ops(todo["order"], todo["msg"], detail, placed=True)


def _printify_sweep():
    """Finish any Printify cancel/release that didn't complete (e.g. the server
    restarted mid-retry). Run from the health check, which the keep-alive pings."""
    import glob
    for path in glob.glob(os.path.join(config.PENDING_DIR, "printify-*.todo")):
        try:
            todo = json.load(open(path))
        except Exception:
            continue
        if time.time() - todo.get("created", 0) < 60:
            continue                                          # its own retry loop is still on it
        fn = printify.cancel if todo["action"] == "cancel" else printify.send_to_production
        st, res = fn(todo["pid"])
        if st in (200, 201):
            os.remove(path)
            app.logger.info("Printify order %s finished by the sweep", todo["pid"])
        elif time.time() - todo["created"] > 15 * 60:
            _printify_alert_once(todo["pid"], res)


def _printify_cancel(order, pid, why):
    _printify_act(order, pid, "cancel", why)


def _printify_finish(order, pid):
    """live: release the held order to production now. Anything else (draft =
    test mode): cancel it at once - Printify proved it accepts the order, and
    nothing is produced or charged."""
    if config.PRINTIFY_MODE != "live":
        _printify_cancel(order, pid, "test mode, PRINTIFY_MODE=%s" % config.PRINTIFY_MODE)
    else:
        _printify_act(order, pid, "release", "live")


def _fulfill_swag(order):
    """Route each swag line to its maker: Printify (apparel), Printful (event goods),
    Gelato (print), emailed PO (promo).

    Printify goes FIRST and is only put ON HOLD; the other vendors run next; then
    the Printify order is released (live) or cancelled (test). If another vendor
    rejects its part, the held Printify order is cancelled, so a failed checkout
    never leaves half an order in production."""
    for _i in (order.get("items") or []):        # popularity: real orders rank highest
        popularity.ordered(_i.get("id"), _i.get("qty", 1))
    items = order.get("items", [])
    groups = {"gelato": [], "printful": [], "printify": [], "vendor": []}
    for it in items:
        ch = SWAG_BY_ID.get(it.get("id"), {}).get("fulfillment", "vendor")
        groups.get(ch, groups["vendor"]).append(it)
    pid = None
    if groups["printify"]:
        lines = _printify_lines(groups["printify"])
        speed = (order.get("ship_methods") or {}).get("printify")
        st, res = printify.create_order(order["oid"], lines, order.get("_ship", {}),
                                        **({"shipping": speed} if speed and speed != "standard" else {}))
        order["printify_result"] = {"status": st, "line_items": len(lines)}
        if not _vendor_ok(st, res):
            raise RuntimeError("Printify rejected the order (%s): %s"
                               % (st, (res or {}).get("error") if isinstance(res, dict) else res))
        pid = res.get("id") if isinstance(res, dict) else None
        order["printify_order_id"] = pid
        if isinstance(res, dict) and res.get("recovered"):
            order["printify_result"]["recovered"] = res.get("first_reply")
    try:
        _fulfill_others(order, groups)
    except Exception as e:
        if pid:
            _printify_cancel(order, pid, "another vendor rejected its part: %s" % e)
        raise
    if pid:
        # What Printify will bill (items + shipping + tax). Usually too early to be final:
        # then the receipt waits for it (_hold_receipt).
        try:
            printify.wait_until_ready(pid, max_wait=12)
            st_o, po = printify.get_order(pid)
            if st_o == 200:
                _note_printify_bill(order, po)
        except Exception:
            app.logger.exception("could not read Printify's bill for %s", pid)
        _printify_finish(order, pid)
    order["fulfillment_plan"] = {k: len(v) for k, v in groups.items() if v}
    return order["fulfillment_plan"]


def _fulfill_others(order, groups):
    """Printful, Gelato and the emailed vendor PO (see _fulfill_swag)."""
    # promo / specialty -> emailed PO to the swag vendor
    if groups["vendor"] and config.VENDOR_EMAIL:
        rows = "".join("<li>%s (%s%s), logo: %s &times;%s</li>" % (
                       i.get("name",""), i.get("color",""), "/"+i["size"] if i.get("size") else "",
                       branding.label(branding.item_valid_logo(SWAG_BY_ID.get(i.get("id")), i.get("color"), i.get("logo"))), i.get("qty",1))
                       for i in groups["vendor"])
        html = ("<h3>MMS Swag PO - %s</h3><p>Please fulfill for <b>%s</b> &lt;%s&gt;:</p><ul>%s</ul>"
                "<p>Ship to: %s<br>Purpose: %s / %s</p>"
                % (order["oid"], order["orderer"], order["orderer_email"], rows,
                   order.get("ship_summary","-"), order["purpose"], order.get("recipient_ctx","-")))
        graph.send_mail("[MMS Swag PO] %s - %s" % (order["oid"], order["orderer"]),
                        html, [config.VENDOR_EMAIL], cc=[config.NOTIFY_EMAIL])
    if groups["printful"] and config.PRINTFUL_ENABLED:
        pf_items, rcpt = _printful_parts(order, groups["printful"])
        if pf_items:
            # external_id = our order number, so a slow reply is looked up, never guessed
            speed = (order.get("ship_methods") or {}).get("printful")
            st, _res = printful.create_order(pf_items, rcpt, external_id=order["oid"],
                                             **({"shipping": speed} if speed and speed != "STANDARD" else {}))
            order["printful_result"] = {"status": st, "line_items": len(pf_items)}
            _pfo = (_res or {}).get("result") if isinstance(_res, dict) else None
            if isinstance(_pfo, dict):        # Printful's own order id + state, for the audit trail
                order["printful_result"].update({"id": _pfo.get("id"), "pf_status": _pfo.get("status")})
            if isinstance(_res, dict) and _res.get("recovered"):
                order["printful_result"]["recovered"] = _res.get("first_reply")
            if not _vendor_ok(st, _res):
                raise RuntimeError("Printful rejected the order (%s): %s"
                                   % (st, (_res or {}).get("error") if isinstance(_res, dict) else _res))
            _costs = ((_res or {}).get("result") or {}).get("costs") if isinstance(_res, dict) else None
            if isinstance(_costs, dict) and _costs.get("total") not in (None, ""):
                order["printful_result"]["charged"] = _num(_costs.get("total"))
    if groups["gelato"]:
        g_items = []; n = 0
        for i in groups["gelato"]:
            g = SWAG_BY_ID.get(i.get("id"), {}).get("gelato", {})
            uid = (g.get("color_map") or {}).get(i.get("color")) or g.get("product_uid")
            if uid and uid != "TBD":
                n += 1
                logo_key = branding.item_valid_logo(SWAG_BY_ID.get(i.get("id")), i.get("color"), i.get("logo"))
                g_items.append({"itemReferenceId": "%s-g%d" % (order["oid"], n), "productUid": uid,
                                "files": [{"type": "default",
                                           "url": branding.item_logo_url(SWAG_BY_ID.get(i.get("id")), logo_key)}],
                                "quantity": int(i.get("qty", 1))})
        if g_items:
            sh = order.get("_ship", {})
            payload = gelato.build_order_payload(order["oid"], sh.get("email") or "mms", g_items, sh)
            st, _r = gelato.create_order(payload)
            order["gelato_result"] = {"status": st, "line_items": len(g_items)}
            if not _vendor_ok(st, _r):
                raise RuntimeError("Gelato rejected the order (%s): %s"
                                   % (st, (_r or {}).get("error") if isinstance(_r, dict) else _r))
            order["gelato_result"]["charged"] = gelato.charged(_r)
            order["gelato_result"]["tax"] = gelato.tax(_r)
    return groups


def _finalize_paid(oid, session=None):
    """Fulfill a personal-card order once Stripe has confirmed payment.
    Idempotent: safe to call from both the webhook and the success redirect;
    the `fulfilled` flag guarantees the order is only placed (and logged) once.
    The employee is emailed their receipt (cc accounting) once the vendor accepts."""
    o = _load_pending(oid)
    if not o or o.get("payment") != "personal":
        return None
    if o.get("fulfilled"):
        return o
    if not _claim(oid):            # the webhook and the success redirect can race
        return _load_pending(oid) or o
    o["status"] = "paid"
    o["fulfilled"] = True
    if session is not None:
        o["stripe_session_id"] = session.get("id", o.get("stripe_session_id", ""))
        if session.get("payment_intent"):
            o["stripe_payment_intent"] = session.get("payment_intent")
    try:
        _fulfill_swag(o)
    except Exception as e:
        # They PAID but the vendor said no: a human must refund. Never silent.
        app.logger.exception("paid order %s could not be fulfilled", oid)
        o["status"] = "paid_not_fulfilled"
        _save_pending(o); _log(o)
        _alert_ops(o, "the swag vendor (customer already PAID by card - refund needed)", e)
        return o
    _reconcile_personal(o)                         # vendor charged less -> refund; more -> ops
    _send_receipts([o])                            # the employee paid: their receipt
    _save_pending(o)
    _log(o)
    return o


# ---------------- auth ----------------
@app.route("/login")
def login():
    return auth.login()

@app.route(config.MS_REDIRECT_PATH)
def auth_callback():
    return auth.callback()

@app.route("/logout")
def logout():
    return auth.logout()

@app.route("/setrole/<role>")
def setrole(role):
    # Role preview: allowed in DEV for anyone, and in PRODUCTION only for an
    # allowlisted signed-in user (config.ROLE_PREVIEW_EMAILS) so they can verify
    # the non-FSE safety net. Everyone else is a no-op.
    role = (role or "").lower()
    u = auth.current_user()
    can = (not config.AUTH_ENABLED) or (u and u.get("admin_tools"))
    if can:
        if role in ("reset", "clear", "off", "me"):
            session.pop("role_override", None)
            session.pop("dev_role", None)
        elif role in (config.ROLE_MANAGER, config.ROLE_FSE, config.ROLE_EMPLOYEE):
            if config.AUTH_ENABLED:
                session["role_override"] = role
            else:
                session["dev_role"] = role
    return redirect(request.args.get("next") or "/swag")


@app.route("/actas", methods=["POST"])
@auth.login_required
def actas():
    """Test the store in another person's name (Jayce, 2026-12-14: pretend to be a
    colleague, and the approval email says the colleague placed it). Only for ROLE_PREVIEW_EMAILS.
    While acting: their name, email, Microsoft 365 manager and card details, and
    always the Employee rules, so every order goes to THEIR manager for approval. No
    anniversary credit, no personal card, and nothing can be approved or rejected.
    Each order records who really placed it (acted_by)."""
    u = auth.current_user()
    real = session.get("user") or {}
    if not (u and u.get("admin_tools") and real.get("email")):
        abort(404)
    nxt = auth.safe_next(request.form.get("next") or "/")
    if not hmac.compare_digest(request.form.get("t", ""), _decide_token(real["email"], "actas")):
        return redirect(nxt, code=303)
    if request.form.get("stop"):
        session.pop("act_as", None)
        app.logger.warning("ACT-AS: %s stopped acting", real["email"])
        return redirect(nxt, code=303)
    email = (request.form.get("email") or "").strip().lower()
    if "@" not in email or email == real["email"].strip().lower():
        return _actas_error("Type the work email of the person to act as (not your own).", nxt)
    prof = card_profile.profile(email)
    if not prof or not prof.get("name"):
        return _actas_error("Nobody with the email %s was found in Microsoft 365." % email, nxt)
    mail = (prof.get("email") or email).strip().lower()
    mgr = graph.get_manager_email(mail) or (graph.get_manager_email(email) if email != mail else "")
    session.pop("role_override", None)
    session["act_as"] = {"email": mail, "name": prof["name"], "manager_email": (mgr or "").strip()}
    app.logger.warning("ACT-AS: %s is now acting as %s (manager %s)", real["email"], mail, mgr or "none")
    return redirect(nxt, code=303)


def _actas_error(msg, nxt):
    import html as _h
    return ("<p style='font:15px Segoe UI,Arial,sans-serif;margin:40px'>%s</p>"
            "<p style='font:15px Segoe UI,Arial,sans-serif;margin:0 40px'><a href='%s'>Back</a></p>"
            % (_h.escape(msg), _h.escape(nxt))), 400


@app.route("/admin/tools", methods=["GET", "POST"])
@auth.login_required
def admin_tools():
    """The hidden switch for the testing tools (Jayce, 2026-12-14): "remove the switch
    between FSE/EMPLOYEE/MANAGER at the top unless I press something hidden somewhere
    that only I can find. I want to treat this as any other employee once it's set up.
    But I obv need to retain admin access for any changes or testing."
    Off (the default): a ROLE_PREVIEW_EMAILS user sees and gets exactly what anyone with
    their real role does. On: the View-as switch and "Test as another person" appear.
    Reached by this address or by double-clicking the logo at the bottom of any page
    (that link is only in the page for these users). 404 for everyone else."""
    u = auth.current_user()
    if not (u and u.get("can_preview")) or u.get("dev"):
        abort(404)
    real = ((session.get("user") or {}).get("email") or "").strip().lower()
    if request.method == "POST":
        if not hmac.compare_digest(request.form.get("t", ""), _decide_token(real, "admintools")):
            return redirect("/admin/tools", code=303)
        if request.form.get("on") == "1":
            session["admin_tools"] = True
        else:
            for k in ("admin_tools", "role_override", "act_as"):
                session.pop(k, None)
        app.logger.warning("ADMIN TOOLS: %s turned them %s", real, "ON" if session.get("admin_tools") else "off")
        return redirect(auth.safe_next(request.form.get("next") or "/admin/tools"), code=303)
    return render_template("admin_tools.html", on=bool(u.get("admin_tools")),
                           t=_decide_token(real, "admintools"))


@app.route("/setuser/<email>")
def setuser(email):
    """DEV mode only (no Microsoft sign-in): act as another person, e.g. to approve
    a request as its manager. /setuser/reset goes back to the demo user. Does
    nothing when sign-in is on."""
    if config.AUTH_ENABLED:
        abort(404)
    if email in ("reset", "clear", "off", "me") or "@" not in email:
        session.pop("user", None)
    else:
        name = email.split("@")[0].replace(".", " ").title()
        session["user"] = {"name": name, "email": email, "initials": auth._initials(name),
                           "role": config.ROLE_MANAGER, "manager_email": config.NOTIFY_EMAIL, "dev": True}
    nxt = request.args.get("next") or "/approvals"
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/approvals")


# ---------------- pages ----------------
@app.route("/")
@auth.login_required
def index():
    return render_template("index.html")

def _card_prefill(u):
    """What the business-card form opens with: the person's own details from their
    Microsoft 365 profile (Jayce, 2026-12-10), so nobody orders the sample person.
    Without Microsoft 365 (dev, or Graph unreachable) only the sign-in name + email."""
    base = {"name": u.get("name", ""), "title": "", "email": u.get("email", ""), "phone": "",
            "territory": "", "territory_from": "", "missing": [], "source": "signin"}
    if u.get("dev") or not config.AUTH_ENABLED:
        return dict(base, source="dev")
    p = card_profile.profile(u.get("email", ""))
    return dict(base, **dict(p, source="m365")) if p else base


@app.route("/cards")
@auth.login_required
def cards():
    return render_template("cards.html", pf=_card_prefill(auth.current_user()))

@app.route("/documents")
@auth.login_required
def documents():
    docs = catalog.load()
    trending = [d for d in docs if d.get("trending")]
    return render_template("documents.html", docs_json=json.dumps(docs),
                           trending_json=json.dumps(trending),
                           doc_max=config.DOC_MAX_QTY)

DOC_PAGES = os.path.join(config.ASSET_DIR, "docs")      # page images: gen_doc_pages.py


def _doc_pages(cid):
    """URLs of the document's page images, in order (front first)."""
    try:
        with open(os.path.join(DOC_PAGES, "pages.json"), encoding="utf-8") as f:
            n = json.load(f).get(cid, {}).get("pages", 0)
    except (OSError, ValueError):
        n = 0
    out = []
    for i in range(1, n + 1):
        name = "%s_p%d.jpg" % (cid, i)
        if os.path.exists(os.path.join(DOC_PAGES, name)):
            out.append("/asset/docs/%s?v=%d" % (name, _file_v(DOC_PAGES, name)))
    return out


def _paper_of(uid):
    """'cards_pf_lt_pt_250-gsm-coated-silk_cl_4-4_ver' -> '250 gsm coated silk paper, full colour'."""
    m = re.search(r"(\d+)-gsm-([a-z-]+?)_cl_(\d)-(\d)", uid or "")
    if not m:
        return ""
    return "%s gsm %s paper, full colour" % (m.group(1), m.group(2).replace("-", " "))


@app.route("/documents/<cid>")
@auth.login_required
def document_page(cid):
    """One document: every page shown large, then quantity and Add to cart."""
    d = catalog.by_id(cid)
    if not d:
        abort(404)
    return render_template("document.html", doc=d, pages=_doc_pages(cid),
                           paper=_paper_of(d.get("gelato_product")), doc_max=config.DOC_MAX_QTY)


@app.route("/documents/cart")
def documents_cart():
    """Documents used to have their own cart; everything shares /cart now."""
    return redirect("/cart")


@app.route("/flyers")
@auth.login_required
def flyers_redirect():
    return documents()

# ---------------- swag store: shop by category (Jayce 2026-12-01) ----------------
# The store opens on large category tiles (like the hub's front page); a tile opens
# that category with filters on the left; category tabs stay at the top of every
# store page. slug, title, group, catalog categories, blurb, preferred preview items.
STORE_CATS = [
    ("polos", "Polos", "Apparel", ["Polos"],
     "Golf-style stretch polos with a short placket, a women's fit, and a tough snag-proof work polo.",
     ["mm1014", "cs418", "mm1015"]),
    ("long-sleeve-shirts", "Long Sleeve Shirts", "Apparel", ["Shirts"],
     "Wrinkle-resistant button-downs and lightweight UV shirts for customer visits.", ["s608", "lw960"]),
    ("outerwear", "Outerwear & Layers", "Apparel", ["Outerwear"],
     "Duck cloth workwear, soft shells, stretch quarter-zips and a quilted jacket.", ["j763", "st850", "mm7200"]),
    ("sweatshirts", "Sweatshirts & Hoodies", "Apparel", ["Sweatshirts"],
     "Heavyweight Tough Fleece, a quarter-zip job shirt and a thermal-lined zip hoodie.",
     ["csf630", "cs620", "csf635"]),
    ("tees", "Tees", "Apparel", ["T-Shirts"],
     "Everyday tees and a heavyweight long sleeve pocket tee.", ["aa9410", "ap3", "ap16"]),
    ("hats", "Hats", "Apparel", ["Headwear"],
     "The Richardson 112 trucker, caps and a knit beanie.", ["ap10", "ap21", "ap11"]),
    ("drinkware", "Drinkware", "Swag", ["Drinkware"],
     "Tumblers, water bottles, glasses and a coffee mug.", ["ev20", "ev22", "ev19"]),
    ("office", "Office & Bags", "Swag", ["Office", "Bags"],
     "A backpack, hardcover journal and mouse pad.", ["ev16", "ev7", "ev8"]),
    ("giveaways", "Event Giveaways", "Swag", ["Giveaways", "Events"],
     "Stickers, koozies, magnets, pins and more for trade shows.", ["ev1", "ev2", "ev9"]),
]
STORE_CAT_OF = {c: slug for slug, _t, _g, cats, _b, _p in STORE_CATS for c in cats}
STORE_CAT_RENAMED = {"shirts": "long-sleeve-shirts"}


def _published():
    return [s for s in SWAG if s.get("published")]


def _cat_tile(slug):
    """The designed banner for a category (gen_category_tiles.py), cache-busted by
    its file time so a rebuilt tile shows up without a hard refresh."""
    return tile_url("cat_%s.jpg" % slug)


def _store_cats():
    """The category tiles/tabs, built from what's actually published."""
    pub, out = _published(), []
    for slug, title, group, cats, blurb, prefer in STORE_CATS:
        items = [s for s in pub if s.get("category") in cats]
        if not items:
            continue
        by = {s["id"]: s for s in items}
        covers = [by[i] for i in prefer if i in by] + [s for s in items if s["id"] not in prefer]
        out.append({"slug": slug, "title": title, "group": group, "blurb": blurb, "count": len(items),
                    "price_from": min(s["price"] for s in items),
                    "covers": [{"img": c["image"], "name": c["name"]} for c in covers[:3]],
                    "embroidered": any(s.get("decoration") == "embroidery" for s in items),
                    "tile": _cat_tile(slug),
                    "womens": any("women" in s["name"].lower() for s in items)})
    return out


def _card(s):
    """What a category card + its filters need (keeps the page payload small)."""
    keys = ("id", "name", "category", "group", "price", "image", "colors", "color_hex", "color_family",
            "sizes", "sizes_by_color", "decoration", "img_variants", "logo_default", "price_by_size", "gender")
    return {k: s.get(k) for k in keys if s.get(k) is not None}


@app.route("/swag")
@auth.login_required
def swag():
    published = _published()
    # Crew Favorites: most-ordered first, falling back to most-viewed while
    # order volume is low (popularity.rank), topped up with these defaults.
    favs = popularity.rank(published, limit=6,
                           fallback_ids=("mm1014", "csf630", "ap10", "j763", "ev4", "st850"))
    return render_template("swag.html", cats=_store_cats(), total=len(published), active_cat=None,
                           favs_json=json.dumps(favs), show_cart=True)


@app.route("/swag/c/<slug>")
@auth.login_required
def swag_category(slug):
    if slug in STORE_CAT_RENAMED:                        # old links keep working
        return redirect("/swag/c/" + STORE_CAT_RENAMED[slug] + (("?" + request.query_string.decode()) if request.query_string else ""))
    cats = _store_cats()
    published = _published()
    if slug == "all":
        cat = {"slug": "all", "title": "All items", "group": "",
               "blurb": "Everything in the store, apparel and promo swag."}
        items = published
    else:
        cat = next((c for c in cats if c["slug"] == slug), None)
        if not cat:
            abort(404)
        items = [s for s in published if STORE_CAT_OF.get(s.get("category")) == slug]
    ranked = popularity.rank(items, limit=len(items))          # "Most popular" sort order
    order = {s["id"]: n for n, s in enumerate(ranked)}
    cards = [dict(_card(s), rank=order.get(s["id"], 999)) for s in items]
    return render_template("swag_category.html", cats=cats, cat=cat, active_cat=slug, total=len(published),
                           items_json=json.dumps(cards), families_json=json.dumps(branding.FAMILIES),
                           show_cart=True)


@app.route("/swag/product/<pid>")
@auth.login_required
def swag_product(pid):
    it = SWAG_BY_ID.get(pid)
    if not it or not it.get("published"):
        abort(404)
    popularity.view(pid)                       # drives the Crew Favorites ranking
    cats = _store_cats()
    slug = STORE_CAT_OF.get(it.get("category"))
    cat = next((c for c in cats if c["slug"] == slug), None)
    return render_template("product.html", item=it, item_json=json.dumps(it), show_cart=True,
                           cats=cats, cat=cat, active_cat=slug, total=len(_published()))

@app.route("/cart")
@auth.login_required
def cart():
    # Current shipping data per item (a cart saved in the browser keeps whatever
    # was true when the item was added), so the cart's estimate = the order's.
    ship_info = {s["id"]: {"g": s.get("ship_group") or "", "f": float(s.get("ship_first") or 0),
                           "a": float(s.get("ship_addl") or 0)} for s in _published()}
    return render_template("cart.html", show_cart=True, purposes=PURPOSES, personal_use=PERSONAL_USE,
                           ship_info=ship_info)


# ---------------- public files (Gelato fetches these; keep unauthenticated) ----------------
@app.route("/files/<name>")
def files(name):
    # ONLY business-card PDFs. Order records, outbox mail etc. live elsewhere and
    # are never reachable here (they hold names, addresses and emails).
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.pdf", name or ""):
        abort(404)
    return send_from_directory(config.PRINT_DIR, name)

@app.route("/flyerpdf/<cid>")
def flyerpdf(cid):
    d = catalog.by_id(cid)
    if not d:
        abort(404)
    return send_from_directory(os.path.join(config.ASSET_DIR, "flyers"), d["pdf"])

@app.route("/asset/<path:name>")
def asset(name):
    resp = send_from_directory(config.ASSET_DIR, name)
    if name.startswith("products/"):
        # Product pictures are re-rendered under the SAME file name (a corrected logo
        # position, a sharper picture): make the browser re-check instead of showing an
        # old copy. An unchanged file is a cheap 304.
        resp.cache_control.no_cache = True
    return resp

@app.route("/api/card_front.png")
def card_front_png():
    emp = {k: request.args.get(k, "") for k in ("name", "title", "email", "phone")}
    png = card_render.front_png_bytes(emp)
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})

def _maybe_sweep():
    """Send today's anniversary emails, at most once a day. The GitHub keep-alive
    pings /health every morning, so no separate scheduler is needed. Runs in the
    background so the ping stays fast; if Microsoft 365 can't be reached, the
    day's claim is dropped so the next ping tries again. Does nothing (and claims
    nothing) while config.ANNIV_EMAILS is off, i.e. before launch."""
    if not config.AUTH_ENABLED or not config.ANNIV_EMAILS:
        return
    key = "anniv-sweep-" + anniversary._today().isoformat()
    if not _claim(key):
        return
    claim = os.path.join(config.PENDING_DIR, key + ".claim")

    def run():
        try:
            res = anniversary.sweep()
            app.logger.info("anniversary sweep: ok=%s sent=%d failed=%d missing_hire_date=%d",
                            res.get("ok"), len(res.get("sent", [])), len(res.get("failed", [])),
                            len(res.get("missing_hire_date", [])))
            if not res.get("ok"):
                os.remove(claim)
        except Exception:
            app.logger.exception("anniversary sweep failed")
            try:
                os.remove(claim)
            except OSError:
                pass
    threading.Thread(target=run, daemon=True).start()


@app.route("/health")
def health():
    try:
        _maybe_sweep()
    except Exception:
        app.logger.exception("could not start the anniversary sweep")
    try:
        _run_later(_printify_sweep)                           # finish any held Printify order
    except Exception:
        app.logger.exception("could not start the Printify sweep")
    try:
        _run_later(_receipt_sweep)                            # finish any receipt still waiting
    except Exception:
        app.logger.exception("could not start the receipt sweep")
    # One public look at what the server will do with an order (no secrets: only
    # whether each key is SET). Check it before a live order: every vendor should
    # read {"mode": "live", "key": true}, and email_test_mode false.
    return jsonify(ok=True, mode=config.GELATO_MODE, base=config.PUBLIC_BASE_URL,
                   auth=config.AUTH_ENABLED, email_test_mode=bool(config.MAIL_REDIRECT_TO),
                   vendors={"gelato": {"mode": config.GELATO_MODE, "key": bool(config.GELATO_API_KEY)},
                            "printful": {"mode": config.PRINTFUL_MODE, "key": bool(config.PRINTFUL_API_KEY)},
                            "printify": {"mode": config.PRINTIFY_MODE, "key": bool(config.PRINTIFY_API_KEY),
                                         "shop": bool(config.PRINTIFY_SHOP_ID)}},
                   stripe=bool(config.STRIPE_SECRET_KEY), anniversary_emails=config.ANNIV_EMAILS,
                   mail_mode=config.MAIL_MODE, approver_overrides=len(config.APPROVER_OVERRIDES))


# ---------------- checkout: BUSINESS CARDS (company card only) ----------------
# Business cards + documents no longer have their own checkout endpoints — the
# unified /api/checkout below handles the whole cart so role rules can never
# be bypassed by posting straight to a per-store route.


# ---------------- live cost quotes (cards + documents, printed by Gelato) ----------------
@app.route("/api/quote/print", methods=["POST"])
@auth.login_required
def quote_print():
    """Real cost + shipping + estimated delivery for the PRINT half of the cart
    (business cards and documents together — they ship as one Gelato order, so
    quoting them together is both accurate and cheaper than quoting separately).
    """
    body = request.get_json(force=True)
    u = auth.current_user()
    ship, _nm = _recipient(body.get("ship", {}))
    if not ship["addressLine1"] or not ship["city"]:
        return jsonify(ok=False, error="Enter a shipping address to see the price."), 400
    if _address_problem(ship):
        return jsonify(ok=False, error=_address_problem(ship)), 400
    raw = [i for i in (body.get("items") or []) if i.get("type") in ("card", "doc")]
    print_lines, _swag, err = _split_cart(raw, u.get("role", config.DEFAULT_ROLE))
    if err:
        return jsonify(ok=False, error=err), 400
    q = _print_quote(_oid("QPRN"), print_lines, ship, pick=body.get("ship_method"))
    return jsonify(dict(q, lines=len(print_lines),
                        units=sum(l["qty"] for l in print_lines)))


@app.route("/api/quote/swag", methods=["POST"])
@auth.login_required
def quote_swag():
    """The swag price for the cart, from the vendors themselves.
    payment "personal" (default): what the employee's OWN card pays - the vendor's
        charge for this order (items, shipping, fees, sales tax to this address)
        plus the card processing fee. Same numbers as the payment.
    payment "company" / "anniversary": what the vendors will bill MMS (_swag_quote),
        the same figures the checkout, approval email and receipt use."""
    body = request.get_json(force=True) or {}
    u = auth.current_user()
    ship, _nm = _recipient(body.get("ship", {}))
    if not ship["addressLine1"] or not ship["city"] or not ship["postCode"]:
        return jsonify(ok=False, error="enter address below"), 400
    if _address_problem(ship):
        return jsonify(ok=False, error=_address_problem(ship)), 400
    raw = [i for i in (body.get("items") or []) if i.get("type") == "swag"]
    _p, swag_items, err = _split_cart(raw, u.get("role", config.DEFAULT_ROLE))
    if err:
        return jsonify(ok=False, error=err), 400
    if (body.get("payment") or "personal") != "personal":
        # Company card / anniversary: what the vendors will bill MMS (see _swag_quote).
        # ship_methods = the speed picked per package; one the vendor doesn't offer for
        # this cart falls back to Standard HERE (a quote), and the reply says which is
        # in force. The checkout never swaps: it refuses (SHIP_GONE).
        gift = body.get("payment") == "anniversary"          # a gift ships Standard
        try:
            q, why = _swag_quote(ship, swag_items, body.get("ship_methods"), choice=not gift)
        except RuntimeError as e:
            return jsonify(ok=False, error="%s. Please remove it from your cart." % e), 409
        if not q:
            return jsonify(ok=False, error=why), 502
        return jsonify(ok=True, total=q["total"], exact=q["exact"], untaxed=q["untaxed"],
                       parts=[{"label": l["desc"], "amount": l["amount"], "kind": l.get("kind")}
                              for l in q["lines"] if l["amount"]],
                       packages=q["packages"], ship_methods=q["ship_methods"])
    ch, why = _personal_charge(ship, swag_items)
    if not ch:
        return jsonify(ok=False, error=why), 502
    return jsonify(ok=True, total=ch["total"],
                   parts=[{"label": lbl, "amount": ch[k]} for k, lbl in stripe_pay.CHARGE_PARTS if ch.get(k)],
                   packages=_personal_packages(ship, swag_items))


CARD_FIELDS = ("name", "title", "email", "phone", "role", "territory")
SAMPLE_CARD = {"name": "john doe", "email": "jdoe@mmsinconline.com", "phone": "5551234567"}   # cards.html placeholders


def _split_cart(raw, role):
    """Validate a MIXED cart and return (print_lines, swag_items, error).

    print_lines are card/doc lines kept as data (not Gelato payload) so the
    Gelato items — and any business-card PDF — are built at PLACEMENT time,
    which may be after a manager approves. Everything is re-derived from the
    catalog server-side; the client's prices and titles are never trusted.
    """
    cards = [i for i in raw if i.get("type") == "card"]
    docs = [i for i in raw if i.get("type") == "doc"]
    swag = [i for i in raw if i.get("type") == "swag"]
    if not (cards or docs or swag):
        return None, None, "Your cart is empty."

    print_lines = []
    cmax = _card_max_qty(role)
    for c in cards:
        try:
            qty = int(c.get("qty", 250))
        except (TypeError, ValueError):
            return None, None, "Invalid business-card quantity."
        if qty < 1:
            return None, None, "Business-card quantity must be at least 1."
        if cmax and qty > cmax:
            return None, None, ("Your role can order up to %d business cards per order. "
                                "Please reduce the quantity." % cmax)
        emp = {k: (c.get(k) or "").strip() for k in CARD_FIELDS}
        if not emp["name"]:
            return None, None, "Business cards need at least a name."
        if (emp["name"].lower() == SAMPLE_CARD["name"] or emp["email"].lower() == SAMPLE_CARD["email"]
                or re.sub(r"\D", "", emp["phone"]) == SAMPLE_CARD["phone"]):
            # the card page's examples (John Doe ...) - 100 cards of the sample person helps nobody
            return None, None, ("Your business cards still have the example details (John Doe). Please open "
                                "Business Cards, put in the real name, email and phone, and add them again.")
        print_lines.append({"kind": "card", "emp": emp, "qty": qty,
                            "title": "Business cards - " + emp["name"],
                            "uid": config.CARD_PRODUCT_UID})

    if docs:
        pairs, err = _doc_items(docs)
        if err:
            return None, None, err
        for d, qty in pairs:
            print_lines.append({"kind": "doc", "id": d["id"], "qty": qty,
                                "title": "%s (%s)" % (d["title"], d.get("division", "")),
                                "uid": d.get("gelato_product", config.FLYER_PRODUCT_UID)})

    swag_items = []
    if swag:
        swag_items, err = _price_items(swag)
        if err:
            return None, None, err
    return print_lines, swag_items, None


def _print_quote_products(print_lines):
    """Gelato quote payload for print lines. The file URL doesn't affect price
    (verified against the live quote API), so this needs no PDF to exist yet."""
    out = []
    for n, l in enumerate(print_lines, 1):
        url = (config.PUBLIC_BASE_URL + "/flyerpdf/" + l["id"]) if l["kind"] == "doc" \
            else (config.PUBLIC_BASE_URL + "/asset/print/quote-placeholder.pdf")
        out.append({"itemReferenceId": "q%d" % n, "productUid": l["uid"],
                    "quantity": l["qty"], "files": [{"type": "default", "url": url}]})
    return out


def _build_print_items(oid, print_lines):
    """Turn stored print lines into real Gelato items, generating each business
    card PDF now. Called at placement time — immediately, or after approval."""
    items = []
    for n, l in enumerate(print_lines, 1):
        if l["kind"] == "card":
            pdf = "%s-c%d-%s.pdf" % (oid, n, secrets.token_hex(6))
            generate_card_pdf(l["emp"], os.path.join(config.PRINT_DIR, pdf))
            url = config.PUBLIC_BASE_URL + "/files/" + pdf
        else:
            url = config.PUBLIC_BASE_URL + "/flyerpdf/" + l["id"]
        items.append({"itemReferenceId": "%s-%d" % (oid, n), "productUid": l["uid"],
                      "files": [{"type": "default", "url": url}], "quantity": l["qty"]})
    return items


def _place_print_lines(order):
    """Place the card/document half of an order with Gelato."""
    lines = order.get("print_lines") or []
    if not lines:
        return None, None, ""
    items = _build_print_items(order["oid"], lines)
    st, res, gid = _place_print(order["oid"], order.get("_ship", {}), items,
                                shipment_method=order.get("ship_method_uid"))
    if _vendor_ok(st, res):
        order["gelato_charged"] = gelato.charged(res)       # Gelato's own bill, for the receipt
        order["gelato_tax"] = gelato.tax(res)
        if isinstance(res, dict) and res.get("recovered"):
            order["gelato_recovered"] = res.get("first_reply")
    return st, res, gid


def approver_for(u):
    """Who approves this person's orders: their manager (Microsoft 365), else
    NOTIFY_EMAIL; a manager escalates to ESCALATION_EMAIL. Never the person
    themselves: if the first choice is them, the next one that isn't."""
    me = (u.get("email") or "").strip().lower()
    if config.APPROVER_OVERRIDES.get(me):          # test routing set in Render (see config)
        return config.APPROVER_OVERRIDES[me]
    if u.get("role", config.DEFAULT_ROLE) == config.ROLE_MANAGER:
        cands = [config.ESCALATION_EMAIL, config.NOTIFY_EMAIL]
    else:
        cands = [u.get("manager_email"), config.NOTIFY_EMAIL, config.ESCALATION_EMAIL]
    cands += sorted(config.APPROVAL_BACKUP_EMAILS)
    for c in cands:
        if c and c.strip().lower() != me:
            return c.strip()
    return cands[0] or config.NOTIFY_EMAIL     # nobody else configured: the page still refuses self-approval


def print_needs_approval(role):
    """Cards + documents (always company card).

    Employees need manager approval for anything on the company card.
    FSEs and managers place print orders immediately.
    """
    return role not in (config.ROLE_FSE, config.ROLE_MANAGER)


def swag_needs_approval(role, email, total):
    """Swag on the COMPANY card. Returns (needs_approval, reserved, remaining).

    - employee : always needs approval (no budget involved)
    - fse      : within the $250 bimonthly budget places now (and is reserved
                 atomically); over budget needs approval
    - manager  : always places now
    """
    if role == config.ROLE_MANAGER:
        return False, False, None
    if role != config.ROLE_FSE:                   # employee -> approval, never reserve
        return True, False, None
    cap = budget.budget_for(role)
    reserved, remaining, _left = budget.try_reserve(email, total, cap)
    return (not reserved), reserved, remaining


def _card_max_qty(role):
    """Business-card quantity cap per order: 500 for FSEs and managers,
    100 for everyone else. Documents are capped separately at DOC_MAX_QTY each."""
    if role in (config.ROLE_FSE, config.ROLE_MANAGER):
        return config.CARD_MAX_QTY_FSE
    return config.CARD_MAX_QTY_EMPLOYEE


def _doc_items(raw):
    """Validate a document cart against the catalog. Returns ([(doc, qty)], error)."""
    out = []
    for i in raw:
        d = catalog.by_id((i.get("id") or "").strip())
        if not d:
            return None, "One of those documents is no longer available. Please refresh."
        try:
            qty = int(i.get("qty") or 0)
        except (TypeError, ValueError):
            return None, "Invalid quantity."
        if qty < 1 or qty > config.DOC_MAX_QTY:
            return None, "%s: quantity must be between 1 and %d sheets." % (d["title"], config.DOC_MAX_QTY)
        out.append((d, qty))
    if not out:
        return None, "No documents selected."
    return out, None


MAX_LINE_QTY = int(os.environ.get("SWAG_MAX_LINE_QTY", "500"))


def _price_items(raw):
    """Rebuild cart lines from the CATALOG (authoritative), ignoring any
    client-supplied price/name. Returns (items, error). Every line must name a
    real, published product with a valid colour/size and a sane quantity, so a
    tampered or stale cart can never mis-charge a budget."""
    out = []
    for i in raw:
        pid = (i.get("id") or "").strip()
        prod = SWAG_BY_ID.get(pid)
        if not prod or not prod.get("published"):
            return None, "That item is no longer available. Please refresh the store and rebuild your cart."
        try:
            qty = int(i.get("qty", 1))
        except (TypeError, ValueError):
            return None, "Invalid quantity."
        if qty < 1 or qty > MAX_LINE_QTY:
            return None, "Quantity for %s must be between 1 and %d." % (prod["name"], MAX_LINE_QTY)
        colors = prod.get("colors") or []
        color = i.get("color")
        if colors and color not in colors:
            return None, "%s doesn't come in %s. Please pick an available colour." % (prod["name"], color)
        sizes = prod.get("sizes") or []
        size = i.get("size") or ""
        if sizes and size not in sizes:
            return None, "%s doesn't come in size %s." % (prod["name"], size or "(none)")
        if not sizes:
            size = ""
        by_col = prod.get("sizes_by_color")
        if by_col is not None and size not in (by_col.get(color) or []):
            return None, ("%s isn't available in %s / %s right now. Please pick another size or colour."
                          % (prod["name"], color, size))
        # The logo on the line must be one this colour is offered with NOW. A cart saved
        # under the other logo edition (the 75th-anniversary logos are sold in 2027 only)
        # still shows the old logo's picture: ordering it with a different logo would
        # break "what you saw is what gets made", so the line has to be added again.
        if i.get("logo") and i.get("logo") != branding.item_valid_logo(prod, color, i.get("logo")):
            return None, ("The logo choices for %s have changed since it was added to your cart. "
                          "Please remove it and add it again from the store." % prod["name"])
        out.append({
            "type": "swag", "id": pid,
            "name": prod["name"],                       # catalog name
            "price": item_unit_cost(prod, size),        # catalog cost for THIS size
            "qty": qty, "color": color, "size": size,
            "logo": branding.item_valid_logo(prod, color, i.get("logo")),  # colour-appropriate
            "icon": prod.get("icon"), "image": prod.get("image"),
            "ship_first": round(float(prod.get("ship_first") or 0), 2),
            "ship_addl": round(float(prod.get("ship_addl") or 0), 2),
            "ship_group": prod.get("ship_group") or _ship_group(prod),
        })
    if not out:
        return None, "Your cart is empty."
    return out, None


def item_unit_cost(prod, size):
    """Unit cost for a specific size. Extended sizes (2XL+) cost more, so the
    per-size table wins when present; otherwise the base price."""
    by = prod.get("price_by_size") or {}
    if size and size in by:
        return round(float(by[size]), 2)
    return round(float(prod.get("price") or 0), 2)


def estimate_shipping(items):
    """Estimated shipping for a cart. Each vendor ships (and bills) its own
    package, so the cart is split by `ship_group` and each shipment follows the
    vendors' model: the highest first-item rate in it, plus every other unit's
    additional-unit rate. A Printful can cooler + a Printify polo is TWO first-item
    charges (it used to be estimated as one, 2026-12-10). templates/cart.html
    swagShip() is the same math, so the cart shows what the order will say."""
    groups = {}
    for i in items or []:
        groups.setdefault(i.get("ship_group") or "", []).append(i)
    total = 0.0
    for its in groups.values():
        # the unit that claimed the first-item rate doesn't also pay an additional rate
        lead = max(its, key=lambda i: float(i.get("ship_first") or 0))
        total += float(lead.get("ship_first") or 0)
        for i in its:
            n = int(i.get("qty", 1)) - (1 if i is lead else 0)
            total += max(0, n) * float(i.get("ship_addl") or 0)
    return round(total, 2)


# ---------------- checkout: SWAG/APPAREL (role-based, approval net) ----------------
@app.route("/api/checkout", methods=["POST"])
@auth.login_required
def checkout_all():
    """ONE checkout for the whole cart (business cards + documents + swag).

    Fulfillment is split by line type (Gelato for print, Printful/vendor for
    swag) and the approval rules are applied per half:

      employee : every company-card line needs manager approval -> one request
      fse      : print places now; swag places now within the $250 bimonthly
                 budget, otherwise the SWAG HALF alone goes for approval
      manager  : everything places now

    `payment` is "company", "anniversary" or "personal". The last two are the
    employee's own purchase: swag only, purpose "Personal use" (see
    _order_context). Cards and documents are always a company-card order of
    their own, so personal and company purchases never share an order.
    """
    u = auth.current_user()
    role = u.get("role", config.DEFAULT_ROLE)
    body = request.get_json(force=True)
    payment = body.get("payment") or "company"
    if payment not in PAYMENTS:
        return jsonify(ok=False, error="Please choose how to pay."), 400
    print_lines, swag_items, err = _split_cart(body.get("items") or [], role)
    if err:
        return jsonify(ok=False, error=err), 400
    if not swag_items:
        payment = "company"                     # cards and documents are always on the company card
    if u.get("acting_as") and payment != "company":
        return jsonify(ok=False, error="While you're acting as someone else, orders go on the company "
                                       "card only (never their anniversary credit or a personal card)."), 400
    ctx, err = _order_context(body.get("context"), payment, bool(print_lines))
    if err:
        return jsonify(ok=False, error=err), 400
    ship, nm = _recipient(body.get("ship", {}))
    if not ship["addressLine1"] or not ship["city"]:
        return jsonify(ok=False, error="Please add at least a shipping address line 1 and city."), 400
    if _address_problem(ship):
        return jsonify(ok=False, error=_address_problem(ship)), 400
    if payment == "personal" and swag_items and not body.get("ack_not_reimbursable"):
        return jsonify(ok=False,
                       error="Please acknowledge that personal-card swag is NOT reimbursable."), 400
    vendors = _vendors_of(print_lines, swag_items)
    problem = _mode_problem(vendors)
    if problem:
        app.logger.error("checkout refused for %s: %s", u.get("email"), problem)
        return jsonify(ok=False, error=problem), 503
    # Company money: price the swag the way the vendors will bill it BEFORE anything
    # is placed (a failed quote must not leave the cards ordered and the swag not).
    swag_q = None
    if swag_items and payment in ("company", "anniversary"):
        try:
            # with the shipping speed picked per package; a pick the vendor no longer
            # offers is refused (409), never swapped for another speed or price
            swag_q, why = _swag_quote(ship, swag_items, body.get("ship_methods"), strict=True,
                                      choice=(payment == "company"))
        except RuntimeError as e:
            # The vendor can't make an item the store offers: tell the team (the catalog
            # needs fixing) and the shopper. Nothing has been ordered yet.
            _alert_ops({"oid": "(not placed)", "store": "Swag & Apparel", "orderer": u.get("name", ""),
                        "orderer_email": u.get("email", ""), "role": role, "items": swag_items,
                        "payment_label": payment, "ship_summary": "%s, %s" % (nm, ship.get("city", ""))},
                       "the swag vendor (an item in the store can't be made)", e)
            return jsonify(ok=False, error="%s. Nothing was ordered. Please remove it from your cart; "
                                           "the team has been told." % e), 502
        if not swag_q:
            return jsonify(ok=False, error=why), (409 if why == SHIP_GONE else 502)
    # Settle the personal-card price BEFORE anything is placed, so a mixed cart
    # never orders the cards and then finds the swag can't be paid for.
    personal_charge = None
    if payment == "personal" and swag_items:
        if stripe_pay.enabled():
            personal_charge, why = _personal_charge(ship, swag_items)
            if not personal_charge:
                return jsonify(ok=False, error=why), 502
        elif _swag_bills_mms(swag_items):
            return jsonify(ok=False, error="Paying with your own card isn't switched on yet. "
                                           "Please choose the company card."), 400
    # Work-anniversary credit: check it covers the ITEMS before anything is placed.
    anniv = None
    if payment == "anniversary" and swag_items:
        anniv = _anniv_for(u)
        goods_a = round(sum(i["price"] * i["qty"] for i in swag_items), 2)
        if not anniv or anniv["remaining"] <= 0:
            return jsonify(ok=False, error="You don't have anniversary credit to spend right now. "
                                           "Please choose another way to pay."), 400
        if goods_a > anniv["remaining"] + 1e-9:
            return jsonify(ok=False, error=(
                "Your anniversary credit has %s left and the items in your cart come to %s. Remove "
                "%s of items to use it - shipping and tax don't count against it."
                % (_money(anniv["remaining"]), _money(goods_a), _money(goods_a - anniv["remaining"])))), 400

    results, oids = [], []
    to_approve = []        # orders needing approval -> ONE email to the approver
    placed_now = []        # company-card orders placed now -> ONE receipt to accounting
    approver = approver_for(u)

    # ---------- print half: business cards + documents (always company card) ----------
    if print_lines:
        oid = _oid("PRNT")
        pick = body.get("ship_method") or None
        q = _print_quote(oid + "-q", print_lines, ship, pick=pick)
        if pick and q.get("ok") and q.get("method_uid") != pick:
            # Never silently swap the shipping speed (or price) the orderer chose.
            return jsonify(ok=False, error="The shipping option you picked is no longer offered "
                           "for this address. Please choose a shipping option again."), 409
        lines = [{"desc": l["title"], "qty": l["qty"], "line": "-"} for l in print_lines]
        if q.get("ok"):
            lines.append({"desc": "Printing", "qty": "", "line": _money(q["items"])})
            lines.append({"desc": "Shipping - %s (%s)" % (q.get("method_label") or "Standard",
                                                         q.get("method") or "carrier"),
                          "qty": "", "line": _money(q["shipping"])})
            if q["tax"] is None or q["tax"]:
                lines.append(_est_tax_line("Gelato", q["tax"]))
        qty_total = sum(l["qty"] for l in print_lines)
        store = "Business Cards & Documents" if any(l["kind"] == "card" for l in print_lines) \
            and any(l["kind"] == "doc" for l in print_lines) else \
            ("Business Cards" if print_lines[0]["kind"] == "card" else "Documents")
        need = print_needs_approval(role)
        order = _mk_order(store, oid, u, "company", qty_total, lines, ctx, ship, nm,
                          status=("pending" if need else "placed"),
                          total=_money(q["total"]) if q.get("ok") else "priced by printer")
        order["print_lines"] = print_lines
        if q.get("ok"):
            order["quote"] = {k: v for k, v in q.items() if k != "options"}
            order["_total_usd"] = q["total"]
            order["ship_method_uid"] = q["method_uid"]
            order["packages"] = [_print_package(print_lines, q)]
        if need:
            to_approve.append(order)
            results.append({"store": store, "order_id": oid, "status": "pending", "kind": "print",
                            "approver": approver, "total": order["total"],
                            "deliveries": _delivery_rows(order, placed=False)})
        else:
            st, res, gid = _place_print_lines(order)
            if not _vendor_ok(st, res):
                # The printer said no. Nothing else in this cart has been
                # touched yet (print goes first), so stop here: no receipt,
                # no "placed", and a human is told why.
                order["status"] = "failed"
                _log(order, st, gid)
                _alert_ops(order, "Gelato", (res or {}).get("error") if isinstance(res, dict) else res)
                return jsonify(ok=False, error="The printer couldn't accept your business cards / "
                               "documents right now, so nothing was ordered or charged. Please try "
                               "again in a few minutes - the team has been alerted."), 502
            order["gelato_order_id"] = gid
            _settle_actual(order)
            _log(order, st, gid)
            placed_now.append(order)
            results.append({"store": store, "order_id": oid, "status": "placed", "kind": "print",
                            "total": order["total"], "gelato_status": st,
                            "delivery": (q.get("delivery_min"), q.get("delivery_max")) if q.get("ok") else None,
                            "deliveries": _delivery_rows(order)})
        oids.append(oid)

    # ---------- swag half ----------
    if swag_items:
        oid = _oid("SWAG")
        goods = round(sum(i["price"] * i["qty"] for i in swag_items), 2)
        units = sum(i["qty"] for i in swag_items)
        lines = [{"desc": "%s (%s%s · %s)" % (i["name"], i["color"],
                                              "/" + i["size"] if i.get("size") else "",
                                              branding.label(i.get("logo"))),
                  "qty": i["qty"], "line": _money(i["price"] * i["qty"])} for i in swag_items]
        if swag_q:                         # company money: the vendors' own figures
            total_val = swag_q["total"]
            est = {"Sales tax (%s, estimated)" % v: v for v in swag_q["est_tax"]}
            lines += [_est_tax_line(est[l["desc"]], l["amount"]) if l["desc"] in est
                      else {"desc": l["desc"], "qty": "", "line": _money(l["amount"])}
                      for l in swag_q["lines"] if l["amount"] or l["desc"] == "Items"]
            lines += [_est_tax_line(v, None) for v in swag_q["untaxed"]]
        else:                              # own card: priced separately (_personal_charge)
            shipv = estimate_shipping(swag_items)
            total_val = round(goods + shipv, 2)
            lines.append({"desc": "Shipping (estimated)", "qty": "", "line": _money(shipv)})

        if payment == "personal":
            r = _place_personal_swag(oid, u, units, lines, ctx, ship, nm, swag_items, total_val,
                                     charge=personal_charge)
            r.setdefault("kind", "swag")
            results.append(r)
            oids.append(oid)
        elif payment == "anniversary":
            a_order, r = _place_anniversary_swag(oid, u, units, lines, ctx, ship, nm, swag_items,
                                                 goods, total_val, anniv,
                                                 packages=_order_packages((swag_q or {}).get("packages")))
            if a_order is None and not results:
                # nothing else in this cart was placed: a plain error, nothing ordered
                return jsonify(ok=False, error=r.get("note")), (409 if r["status"] == "error" else 502)
            results.append(r)
            oids.append(oid)
            if a_order is not None:
                placed_now.append(a_order)
        else:
            need, reserved, remaining = swag_needs_approval(role, u.get("email", ""), total_val)
            order = _mk_order("Swag & Apparel", oid, u, "company", units, lines, ctx, ship, nm,
                              status=("pending" if need else "placed"), total=_money(total_val))
            order["items"] = swag_items
            order["_total_usd"] = total_val
            order["quote"] = swag_q
            # the speed picked per vendor rides to that vendor's order (_fulfill_swag)
            order["ship_methods"] = dict((swag_q or {}).get("ship_methods") or {})
            order["packages"] = _order_packages((swag_q or {}).get("packages"))
            if need:
                order["over_budget"] = (role == config.ROLE_FSE)
                order["budget_left"] = remaining if role == config.ROLE_FSE else None
                to_approve.append(order)
                msg = ("This swag order is %s and would exceed your remaining budget (%s)."
                       % (_money(total_val), _money(remaining))) if role == config.ROLE_FSE \
                    else "Swag on the company card needs your manager's approval."
                results.append({"store": "Swag & Apparel", "order_id": oid, "status": "pending",
                                "kind": "swag", "approver": approver,
                                "total": order["total"], "note": msg,
                                "deliveries": _delivery_rows(order, placed=False)})
            else:
                try:
                    _fulfill_swag(order)
                except Exception as e:
                    if reserved:
                        budget.release(u.get("email", ""), total_val, budget.budget_for(role))
                    app.logger.exception("swag fulfillment failed for %s", oid)
                    order["status"] = "failed"
                    _log(order)
                    _alert_ops(order, "the swag vendor", e)
                    msg = ("We couldn't submit the swag part of your order to the vendor, so it "
                           "was not ordered or charged. Please try again - the team has been alerted.")
                    if not results:
                        return jsonify(ok=False, error=msg), 502
                    # The print half already went through — report it honestly
                    # and keep the swag lines in the cart for a retry.
                    results.append({"store": "Swag & Apparel", "order_id": oid, "status": "failed",
                                    "kind": "swag", "total": order["total"], "note": msg})
                    swag_items = None
                if swag_items is not None:
                    diff = _settle_actual(order)
                    if reserved and diff:          # the FSE budget carries what was really billed
                        if diff > 0:
                            budget.add_spend(u.get("email", ""), diff)
                        else:
                            budget.release(u.get("email", ""), -diff, budget.budget_for(role))
                    _log(order)
                    placed_now.append(order)
                    results.append({"store": "Swag & Apparel", "order_id": oid, "status": "placed",
                                    "kind": "swag", "total": order["total"],
                                    "deliveries": _delivery_rows(order)})
            oids.append(oid)

    # ONE approval email for everything that needs it, ONE receipt for everything placed.
    approval_key = None
    if to_approve:
        approval_key, sent = _request_approval(to_approve, approver)
        for r in results:
            if r["status"] == "pending":
                r["notified"] = sent
    if placed_now:
        _send_receipts(placed_now)

    pending = [r for r in results if r["status"] == "pending"]
    placed = [r for r in results if r["status"] == "placed"]
    stripe_r = next((r for r in results if r.get("checkout_url")), None)
    # Lines whose half did NOT go through stay in the shopper's cart for a retry.
    failed_kinds = sorted({r.get("kind") for r in results if r["status"] in ("failed", "error")})
    modes = _vendor_modes()
    return jsonify(ok=True, orders=results, order_ids=oids,
                   any_pending=bool(pending), any_placed=bool(placed), failed_kinds=failed_kinds,
                   live=bool(vendors) and all(modes.get(v) == "live" for v in vendors),
                   checkout_url=(stripe_r or {}).get("checkout_url"),
                   receipt_to=config.ACCOUNTING_EMAIL, approval_key=approval_key)


def _anniv_for(u):
    """The work-anniversary credit open for this user today, or None. Never
    raises: if the hire date can't be looked up, no credit is offered."""
    try:
        if not u or not u.get("email") or u.get("acting_as"):   # never someone else's gift
            return None
        if u.get("dev"):                       # DEV mode only: try it via /setanniv/<YYYY-MM-DD>
            hire = session.get("dev_hire") or config.DEV_HIRE_DATE
        else:
            hire = anniversary.hire_date_for(u["email"])
        return anniversary.status(u["email"], hire)
    except Exception:
        app.logger.exception("anniversary lookup failed")
        return None


def _place_anniversary_swag(oid, u, units, lines, ctx, ship, nm, items, goods, total_val, anniv, packages=None):
    """Work-anniversary swag (Jayce 2026-11-20): company card, NO approval, never
    the FSE budget. The credit pays for the ITEMS and is taken atomically, so two
    orders can't spend the same dollars; MMS pays shipping + tax on top. The
    credit is given back if the vendor rejects the order.
    Returns (order or None, result for the shopper)."""
    store, email = "Swag & Apparel", u.get("email", "")
    ok, before, after = anniversary.try_spend(email, anniv["key"], goods)
    if not ok:
        return None, {"store": store, "order_id": oid, "status": "error", "kind": "swag",
                      "note": "Your anniversary credit now has %s left (another order just used some). "
                              "Please adjust your cart." % _money(before or 0)}
    lines = [dict(l, desc="%s - paid by MMS" % l["desc"])
             if l.get("qty") in ("", None) and l.get("desc") != "Items" else dict(l) for l in lines]
    order = _mk_order(store, oid, u, "anniversary", units, lines, ctx, ship, nm,
                      status="placed", total=_money(total_val))
    order["items"] = items
    order["_total_usd"] = total_val
    order["anniv"] = {"key": anniv["key"], "used": goods, "remaining": after,
                      "last_day_h": anniv["last_day_h"], "years": anniv["years"]}
    order["packages"] = packages or []            # a gift ships Standard: no ship_methods
    try:
        _fulfill_swag(order)
    except Exception as e:
        anniversary.release(email, anniv["key"], goods)
        app.logger.exception("anniversary swag fulfillment failed for %s", oid)
        order["status"] = "failed"
        _log(order)
        _alert_ops(order, "the swag vendor", e)
        return None, {"store": store, "order_id": oid, "status": "failed", "kind": "swag",
                      "total": order["total"],
                      "note": "The vendor couldn't accept this order, so it wasn't placed and your "
                              "anniversary credit wasn't used. Please try again - the team has been alerted."}
    _settle_actual(order)          # MMS pays everything past the items: record the real bill
    _log(order)
    return order, {"store": store, "order_id": oid, "status": "placed", "kind": "swag",
                   "total": order["total"], "paid": "anniversary", "deliveries": _delivery_rows(order),
                   "note": "Paid with your anniversary credit - %s left to spend by %s."
                           % (_money(after), anniv["last_day_h"])}


def _personal_lines(lines, charge):
    """Receipt lines for a personal-card order: what was bought, then every part
    of what the employee paid (the catalog's per-item estimates are dropped —
    the charge uses the vendor's exact numbers)."""
    out = [dict(l, line="") for l in lines if l.get("qty") not in ("", None)]
    for key, label in stripe_pay.CHARGE_PARTS:
        if charge.get(key):
            out.append({"desc": label, "qty": "", "line": _money(charge[key])})
    return out


def _place_personal_swag(oid, u, units, lines, ctx, ship, nm, items, total_val, charge=None):
    """Personal-card swag. Never touches the budget, and never costs MMS money:
      Stripe on -> the employee pays the FULL cost (vendor's exact charge incl.
                   tax and fees, plus the card fee) first; the order is placed
                   only after Stripe confirms payment.
      Stripe off -> allowed only while no swag vendor is live (test mode)."""
    if stripe_pay.enabled():
        if charge is None:
            charge, why = _personal_charge(ship, items)
            if not charge:
                return {"store": "Swag & Apparel", "order_id": oid, "status": "error", "note": why}
        if charge["total"] < 0.50:
            return {"store": "Swag & Apparel", "order_id": oid, "status": "error",
                    "note": "Card checkout needs a total of at least $0.50."}
        order = _mk_order("Swag & Apparel", oid, u, "personal", units, _personal_lines(lines, charge),
                          ctx, ship, nm, status="awaiting_payment", total=_money(charge["total"]))
        order["items"] = items
        order["charge"] = charge
        order["_total_usd"] = charge["total"]
        order["packages"] = _order_packages(_personal_packages(ship, items))
        success = (config.PUBLIC_BASE_URL + "/swag/pay/return?oid=" + oid
                   + "&session_id={CHECKOUT_SESSION_ID}")
        cancel = config.PUBLIC_BASE_URL + "/swag/pay/cancel?oid=" + oid
        url, ref = stripe_pay.create_checkout_session(order, success, cancel)
        if not url:
            return {"store": "Swag & Apparel", "order_id": oid, "status": "error",
                    "note": "Card checkout is temporarily unavailable."}
        order["stripe_session_id"] = ref
        _save_pending(order); _log(order)
        return {"store": "Swag & Apparel", "order_id": oid, "status": "awaiting_payment",
                "checkout_url": url, "total": _money(charge["total"])}
    if _swag_bills_mms(items):
        # Without Stripe the employee can't pay, so this would be a free order
        # paid for by MMS. Never.
        return {"store": "Swag & Apparel", "order_id": oid, "status": "error",
                "note": "Paying with your own card isn't switched on yet, so this wasn't ordered. "
                        "Please use the company card."}
    order = _mk_order("Swag & Apparel", oid, u, "personal", units, lines, ctx, ship, nm,
                      status="placed", total=_money(total_val))
    order["items"] = items
    order["_total_usd"] = total_val
    try:
        _fulfill_swag(order)
    except Exception as e:
        app.logger.exception("personal swag fulfillment failed for %s", oid)
        order["status"] = "failed"
        _log(order)
        _alert_ops(order, "the swag vendor", e)
        return {"store": "Swag & Apparel", "order_id": oid, "status": "error",
                "note": "The vendor couldn't accept this order, so it was not placed or charged."}
    _log(order)
    _send_receipts([order])                       # the employee's receipt (not reimbursable)
    return {"store": "Swag & Apparel", "order_id": oid, "status": "placed",
            "total": _money(total_val), "paid": "personal",
            "note": "Placed on your personal card - NOT reimbursable. Your receipt has been emailed to you."}


# ---------------- approvals: placing and rejecting what an approver decided ----------------
def _place_approved(o, decider=None):
    """Place ONE approved (already claimed) order with its vendor. Returns True
    when the vendor accepted it. Sends no receipt: the caller sends ONE receipt
    for everything approved together. `decider` = the signed-in person who pressed
    Approve on the Approvals page. THEY are recorded as the approver (the old email
    links recorded whoever the email was addressed to, even when someone else clicked)."""
    d = decider or {}
    o["approver"] = d.get("email") or o.get("approver_pending", "approver")
    o["approver_name"] = d.get("name", "")
    o["decided_at"] = _utcnow().isoformat(timespec="seconds")
    gstatus, gid, failed, greply = "", "", None, None
    if o.get("print_lines"):                       # business cards / documents
        gstatus, res, gid = _place_print_lines(o)
        if not _vendor_ok(gstatus, res):
            failed = ("Gelato", (res or {}).get("error") if isinstance(res, dict) else res)
        else:
            o["gelato_order_id"] = gid
            greply = res
    if o.get("items") and not failed:              # swag
        try:
            _fulfill_swag(o)
        except Exception as e:
            app.logger.exception("approved swag fulfillment failed for %s", o.get("oid"))
            failed = ("the swag vendor", e)
    if failed:
        o["status"] = "failed"
        _save_pending(o); _log(o, gstatus, gid)
        _alert_ops(o, *failed)
        return False
    o["status"] = "placed"
    _settle_actual(o)                              # the receipt carries what the vendors billed
    _refresh_arrivals(o, greply)                   # approved on a later day: today's delivery dates
    # Accrue the approved spend against the requester's SWAG budget only now that
    # the vendor has accepted it. Only FSEs have a budget; print never draws on it.
    if (o.get("payment") == "company" and o.get("_total_usd") and o.get("items")
            and budget.budget_for(o.get("role")) is not None):
        budget.add_spend(o.get("orderer_email", ""), o.get("_total_usd"))
    _save_pending(o); _log(o, gstatus, gid)
    return True


def _members(rec):
    """The orders one approval covers: a group's members, or the order itself.
    Claims each member so no order can ever be placed or rejected twice."""
    if not rec.get("group"):
        return [rec]
    out = []
    for oid in rec["group"]:
        m = _load_pending(oid)
        if m and m.get("status") == "pending" and _claim(oid):
            out.append(m)
    return out


def _request_orders(rec):
    """The orders in a request, for showing (claims nothing)."""
    if rec.get("group"):
        return [m for m in (_load_pending(x) for x in rec["group"]) if m]
    return [rec]


# ---------------- the Approvals page (Jayce, 2026-12-10) ----------------
# "rather than relying purely on the manager seeing their email, they should have
# their own private page where they can approve/reject orders and see all of them
# with the names of who is requesting the order, along with any relevant context/
# pricing/etc, just like the email." The email is unchanged; its buttons open this page.
KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")


def _self_test(me):
    """Rehearsing alone (Jayce, 2026-12-10): while NO vendor is live, so nothing can
    be produced or charged, a role-preview user (ROLE_PREVIEW_EMAILS) may approve
    their OWN requests, so one person can run a draft rehearsal start to finish.
    The moment any vendor is live, nobody can approve their own order."""
    return (me or "").strip().lower() in config.ROLE_PREVIEW_EMAILS and "live" not in _vendor_modes().values()


def _can_decide(email, rec):
    """The request's approver, or a backup approver (APPROVAL_BACKUP_EMAILS).
    Never the person who asked for it (except a test rehearsal, see _self_test)."""
    me = (email or "").strip().lower()
    if not me:
        return False
    if me == (rec.get("orderer_email") or "").strip().lower():
        return _self_test(me)
    return me == (rec.get("approver_pending") or "").strip().lower() or me in config.APPROVAL_BACKUP_EMAILS


def _decide_token(email, key):
    """Ties the Approve / Reject form to this signed-in person and this request,
    so no other site can submit it for them."""
    msg = "decide|%s|%s" % ((email or "").strip().lower(), key)
    return hmac.new(config.SECRET_KEY.encode(), msg.encode(), hashlib.sha256).hexdigest()[:24]


def _waiting_for(email, idx=None):
    """Keys of the requests this person can decide now, oldest first."""
    me = (email or "").strip().lower()
    if not me:
        return []
    backup, own_ok = me in config.APPROVAL_BACKUP_EMAILS, _self_test(me)
    idx = _aidx_load() if idx is None else idx
    keys = [k for k, e in idx.items() if e.get("status") == "pending" and (
            own_ok if e.get("orderer") == me else (backup or e.get("approver") == me))]
    return sorted(keys, key=lambda k: (idx[k].get("oids") or [k])[0].split("-", 1)[-1])


def _history_for(me, idx):
    """[(key, entry)] decided requests this person approves for, decided, or (in a
    test rehearsal) asked for themselves; newest decision first."""
    own_ok = _self_test(me)
    keys = [(k, e) for k, e in idx.items() if e.get("status") not in (None, "pending") and (
            me in (e.get("approver"), e.get("decided_by")) or (own_ok and e.get("orderer") == me))]
    return sorted(keys, key=lambda kv: kv[1].get("decided_at") or "", reverse=True)


def _copies(n):
    return "%s cop%s" % (n, "y" if str(n) == "1" else "ies")


def _web_items(o):
    """An order's products for the Approvals page (same rows as the email, as URLs)."""
    from urllib.parse import urlencode
    rows = []
    for l in o.get("print_lines") or []:
        if l.get("kind") == "card":
            emp = l.get("emp") or {}
            rows.append({"img": "/api/card_front.png?" + urlencode({k: emp.get(k, "") for k in ("name", "title", "email", "phone")}),
                         "card": True, "name": "Business cards: %s" % emp.get("name", ""),
                         "detail": " · ".join(x for x in (emp.get("title"), "Back: %s" % _BACK_NAMES[pick_back(emp)]) if x),
                         "qty": "%s cards" % l.get("qty"), "amount": ""})
        elif l.get("kind") == "doc":
            d = catalog.by_id(l.get("id")) or {}
            rows.append({"img": "/static/thumbs/%s" % d["thumb"] if d.get("thumb") else "",
                         "name": d.get("title") or l.get("title"),
                         "detail": " · ".join(x for x in (d.get("division"), "8.5 × 11 in") if x),
                         "qty": _copies(l.get("qty")), "amount": ""})
    for i in o.get("items") or []:
        prod = SWAG_BY_ID.get(i.get("id")) or {}
        q = int(i.get("qty") or 1)
        rows.append({"img": ((prod.get("img_variants") or {}).get(i.get("color")) or {}).get(i.get("logo")) or prod.get("image") or "",
                     "name": i.get("name") or prod.get("name"),
                     "detail": " · ".join(x for x in (i.get("color"), ("Size %s" % i["size"]) if i.get("size") else "",
                                                      ("Logo: %s" % branding.label(i["logo"])) if i.get("logo") else "") if x),
                     "qty": "Qty %d" % q, "amount": _money(float(i.get("price") or 0) * q),
                     "each": "" if q == 1 else "%s each" % _money(i.get("price"))})
    return rows


def _request_view(key, entry, me):
    """Everything the Approvals page shows for one request."""
    rec = _load_pending(key) or {}
    orders = _request_orders(rec) if rec else []
    if not orders:
        return None
    o0 = orders[0]
    cards = []
    for o in orders:
        for l in o.get("print_lines") or []:
            if l.get("kind") == "card":
                emp, kind = l.get("emp") or {}, pick_back(l.get("emp") or {})
                cards.append({"name": emp.get("name", ""), "front": _web_items({"print_lines": [l]})[0]["img"],
                              "back": "/asset/backs/%s.png?v=%d" % (kind, _file_v(os.path.join(config.ASSET_DIR, "backs"), kind + ".png")),
                              "back_name": _BACK_NAMES[kind]})
    status = (entry or {}).get("status") or rec.get("status")
    if status == "processed":
        status = _request_outcome(rec, orders) or "approved"
    dec_email = ((entry or {}).get("decided_by") or o0.get("approver") or "").lower()
    dec_name = (entry or {}).get("decided_by_name") or o0.get("approver_name") or dec_email
    return {"key": key, "orderer": o0.get("orderer", ""), "orderer_email": o0.get("orderer_email", ""),
            "role": _ROLE_NAMES.get(o0.get("role"), o0.get("role") or ""), "requested": _when(o0["oid"]),
            "purpose": o0.get("purpose", ""), "recipient": o0.get("recipient_ctx", ""),
            "justification": o0.get("justification", ""), "why": _approval_reason(orders),
            "ship": o0.get("ship_summary", ""), "total": _total_of(orders), "n_orders": len(orders),
            "orders": [{"store": o["store"], "oid": o["oid"], "vendor": _vendor_of(o), "status": o.get("status"),
                        "items": _web_items(o), "total": o.get("total", "-"),
                        "costs": [(l.get("desc"), l.get("line")) for l in o.get("lines") or [] if l.get("qty") in ("", None)],
                        "deliveries": _delivery_rows(o, placed=o.get("status") != "pending")
                                      if o.get("status") in ("pending", "placed") else []}
                       for o in orders],
            "cards": cards, "approver": rec.get("approver_pending", ""), "can": _can_decide(me, rec),
            "pending": rec.get("status") == "pending", "status": status,
            "own": (o0.get("orderer_email") or "").strip().lower() == me,
            "token": _decide_token(me, key), "test_note": _mode_note(orders),
            "summary": (entry or {}).get("summary") or _short_items(orders),
            "decided_by": dec_name, "decided_by_me": dec_email == me,
            "decided_at": (entry or {}).get("decided_at_h", ""), "reason": (entry or {}).get("reason", "") or o0.get("reject_reason", ""),
            "results": [(o["store"], o["oid"], o.get("status")) for o in orders]}


@app.route("/approvals")
@auth.login_required
def approvals():
    """Two tabs: Waiting for you (decide here) and History (what was approved or
    rejected, newest first, each one opens to the full request). The email's button
    lands here at its request (?order=KEY)."""
    u = auth.current_user()
    me = (u.get("email") or "").strip().lower()
    _aidx_backfill()
    focus = request.args.get("order") or ""
    focus = focus if KEY_RE.fullmatch(focus) else ""
    done = request.args.get("done") or ""
    done = done if KEY_RE.fullmatch(done) else ""
    idx = _aidx_load()
    waiting = [v for v in (_request_view(k, idx.get(k), me) for k in _waiting_for(me, idx)) if v]
    for v in waiting:
        if not v["pending"]:                         # decided some other way: fix the index
            _aidx_set(v["key"], status=v["status"])
    waiting = [v for v in waiting if v["pending"]]
    hist = _history_for(me, idx)
    tab = "history" if request.args.get("tab") == "history" else "waiting"
    notice = None
    if focus and focus not in [v["key"] for v in waiting] and focus != done:
        e = idx.get(focus)
        v = _request_view(focus, e, me) if e else None
        if not v:
            notice = {"kind": "missing", "text": "That request wasn't found. It may have been removed."}
        elif not v["pending"]:
            notice = {"kind": "done", "view": v}
            if focus in [k for k, _e in hist]:
                tab = "history"                      # open it there
        elif v["own"]:
            notice = {"kind": "info", "text": "This is your own request, so you can't approve it. It's waiting for %s."
                      % (v["approver"] or "your manager")}
        else:
            notice = {"kind": "info", "text": "This request is waiting for %s. Only they%s can approve or reject it."
                      % (v["approver"] or "the requester's manager",
                         " or a backup approver" if config.APPROVAL_BACKUP_EMAILS else "")}
    history = []
    if tab == "history":
        history = [v for v in (_request_view(k, e, me) for k, e in hist[:HISTORY_ROWS]) if v]
    paused = request.args.get("msg") == "paused"
    return render_template("approvals.html", tab=tab, waiting=waiting, history=history, n_history=len(hist),
                           history_cut=len(hist) > HISTORY_ROWS, focus=focus,
                           want=request.args.get("do") if request.args.get("do") in ("approve", "reject") else "",
                           done=_request_view(done, idx.get(done), me) if done and done in idx else None,
                           notice=notice, self_test=_self_test(me),
                           expired=request.args.get("msg") == "expired",
                           busy=request.args.get("msg") == "busy",
                           paused=_mode_problem(_vendor_modes().keys()) if paused else "")


HISTORY_ROWS = 60


@app.route("/approvals/<key>/decide", methods=["POST"])
@auth.login_required
def approvals_decide(key):
    """Approve or reject ONE request. Only its approver (or a backup) may, never
    the person who asked; the form carries a token tied to them and this request."""
    u = auth.current_user()
    me = (u.get("email") or "").strip().lower()
    if not KEY_RE.fullmatch(key or ""):
        abort(404)
    back = "/approvals?order=" + key
    if u.get("acting_as"):                     # acting as someone never decides anything
        return redirect(back + "&msg=acting", code=303)
    if not hmac.compare_digest(request.form.get("t", ""), _decide_token(me, key)):
        return redirect(back + "&msg=expired", code=303)
    action = request.form.get("action")
    rec = _load_pending(key)
    if action not in ("approve", "reject") or not rec or not _can_decide(me, rec) or rec.get("status") != "pending":
        return redirect(back, code=303)
    orders = _request_orders(rec)
    if action == "approve":
        used = set()
        for o in orders:
            used |= _vendors_of(o.get("print_lines"), o.get("items"))
        if _mode_problem(used):
            return redirect(back + "&msg=paused", code=303)
    if not _claim(key):
        return redirect(back + "&msg=busy", code=303)     # a second click / second approver is on it
    decider = {"email": u.get("email", ""), "name": u.get("name", "")}
    reason = (request.form.get("reason") or "").strip()[:500]
    now = _utcnow()
    if action == "approve":
        placed, failed = [], []
        for m in _members(rec):
            (placed if _place_approved(m, decider) else failed).append(m)
        outcome = "approved" if not failed else ("partial" if placed else "failed")
        if placed:
            _send_receipts(placed)                     # ONE receipt for everything approved
            for m in placed:
                _save_pending(m)
        decided = placed + failed
    else:
        decided = []
        for m in _members(rec):
            m.update(status="rejected", approver=decider["email"], approver_name=decider["name"],
                     decided_at=now.isoformat(timespec="seconds"), reject_reason=reason)
            _save_pending(m)
            _log(m)
            decided.append(m)
        if decided:
            _send_rejection(decided, decider["email"], reason, decider["name"])
        outcome = "rejected"
    if rec.get("group"):
        rec.update(status="processed" if action == "approve" else "rejected", approver=decider["email"],
                   decided_at=now.isoformat(timespec="seconds"))
        _save_pending(rec)
    _aidx_set(key, status=outcome, decided_by=me, decided_by_name=decider["name"],
              decided_at=now.isoformat(timespec="seconds"), decided_at_h=_when("X-%s" % now.strftime("%Y%m%d-%H%M%S")),
              reason=reason, total=_total_of(decided) if decided else "")
    return redirect("/approvals?done=" + key, code=303)


@app.route("/approve/<oid>/<sig>", methods=["GET", "POST"])
def approve(oid, sig):
    """Buttons in approval emails sent before 2026-12-10. They no longer act: they
    open the Approvals page, where the signed-in approver decides."""
    if not KEY_RE.fullmatch(oid or ""):
        abort(404)
    return redirect("/approvals?order=%s&do=approve" % oid, code=303)


@app.route("/reject/<oid>/<sig>", methods=["GET", "POST"])
def reject(oid, sig):
    if not KEY_RE.fullmatch(oid or ""):
        abort(404)
    return redirect("/approvals?order=%s&do=reject" % oid, code=303)


def _rejection_message(orders, approver="", reason="", approver_name=""):
    """To the orderer when their request is rejected: exactly WHAT wasn't approved
    (each product, with its picture), who reviewed it, their reason, and what to do
    next (Jayce, 2026-12-08: "include exactly which products were rejected")."""
    o0 = orders[0]
    m = md.Mail()
    total = _total_of(orders)
    ids = ", ".join(o["oid"] for o in orders)
    reviewer = md.esc(approver_name or approver) if (approver_name or approver) else "Your manager"
    who = ("%s &middot; %s" % (md.esc(approver_name), _mailto(approver)) if approver_name and "@" in (approver or "")
           else (_mailto(approver) if "@" in (approver or "") else reviewer))
    blocks = [md.facts([("Reviewed by", who),
                        ("You asked on", _when(o0["oid"])),
                        ("Purpose", md.esc(o0.get("purpose"))),
                        ("For / event", md.esc(o0.get("recipient_ctx"))),
                        ("Your reason", md.esc(o0.get("justification")))])]
    if reason:
        blocks.append(md.quote("Why it wasn't approved", md.esc(reason)))
    blocks.append(md.note("<b>Nothing was ordered or charged.</b> Everything below was turned down together.", "info"))
    for o in orders:
        blocks += _order_block(m, o, title="Not approved: %s" % o["store"])
    btns = [("Open the MMS store", config.PUBLIC_BASE_URL.rstrip("/") + "/", "primary")]
    if "@" in (approver or ""):
        btns.append(("Ask %s why" % ("your manager"), "mailto:%s?subject=%s" % (
            approver, ("Question about my MMS order %s" % ids).replace(" ", "%20")), "outline"))
    blocks += [md.heading("What you can do"),
               md.text("&bull; <b>Not sure why?</b> Ask %s. They can tell you what would be approved.<br>"
                       "&bull; <b>Still need it?</b> Change the order in the MMS store and place it again. "
                       "It goes back to your manager." % reviewer, pad="12px 28px 4px"),
               md.buttons(btns)]
    html = md.page(m, "declined", "Not approved", "Your order for %s wasn't approved" % md.esc(total),
                   "%s reviewed your %s request and didn't approve it."
                   % (reviewer, md.esc(_stores_text(orders))), blocks,
                   preheader="%s didn't approve your %s order. Nothing was ordered or charged."
                             % (reviewer, md.esc(total)))
    subj = "[MMS Order] Your %s order (%s) was not approved" % (" + ".join(o["store"] for o in orders), ids)
    return {"subject": subj, "html": html, "images": m.images, "to": [o0.get("orderer_email", "")]}


def _send_rejection(orders, approver="", reason="", approver_name=""):
    return _send(_rejection_message(orders, approver, reason, approver_name))


# ---------------- Stripe (personal-card swag checkout) ----------------
@app.route("/api/stripe/webhook", methods=["POST"])
def stripe_webhook():
    """Primary payment confirmation. Stripe POSTs here; we verify the signature
    against the RAW body (never parse it first) and fulfill on a paid session."""
    event = stripe_pay.verify_webhook(request.get_data(), request.headers.get("Stripe-Signature", ""))
    if event is None:
        abort(400)
    if event.get("type") == "checkout.session.completed":
        session = event["data"]["object"]
        if stripe_pay.is_paid(session):
            oid = (session.get("metadata") or {}).get("oid") or session.get("client_reference_id")
            if oid:
                _finalize_paid(oid, session)
    return jsonify(received=True)


@app.route("/swag/pay/return")
@auth.login_required
def swag_pay_return():
    """Where Stripe redirects the shopper after a successful payment. Acts as a
    fallback confirmation: re-fetch the session from Stripe and finalize if the
    webhook hasn't landed yet (idempotent)."""
    oid = request.args.get("oid", "")
    session_id = request.args.get("session_id", "")
    o = _load_pending(oid)
    if o and not o.get("fulfilled") and session_id:
        session = stripe_pay.retrieve_session(session_id)
        if session and stripe_pay.is_paid(session):
            o = _finalize_paid(oid, session)
    paid = bool(o and o.get("fulfilled"))
    return render_template("pay_result.html", result=("success" if paid else "pending"),
                           oid=oid, session_id=session_id, total=(o or {}).get("total", ""))


@app.route("/swag/pay/cancel")
@auth.login_required
def swag_pay_cancel():
    """Shopper backed out of Stripe Checkout. Nothing was charged; mark the
    pending order canceled so it doesn't linger as awaiting_payment."""
    oid = request.args.get("oid", "")
    o = _load_pending(oid)
    if o and not o.get("fulfilled") and o.get("status") == "awaiting_payment":
        o["status"] = "canceled"
        _save_pending(o)
    return render_template("pay_result.html", result="cancel", oid=oid,
                           session_id="", total=(o or {}).get("total", ""))


@app.route("/health/graph")
def health_graph():
    return jsonify(auth_enabled=config.AUTH_ENABLED, **graph.diag())


@app.route("/admin/gelato")
def admin_gelato():
    if request.args.get("token") != os.environ.get("ADMIN_TOKEN", "mms-discover"):
        abort(403)
    if request.args.get("what", "catalogs") == "catalogs":
        status, data = gelato.list_catalogs()
        return jsonify(status=status, data=data)
    cat = request.args.get("catalog", "apparel")
    status, data = gelato.search_products(cat, {}, limit=int(request.args.get("limit", "80")))
    prods = [{"uid": p.get("productUid"), "attrs": p.get("attributes", {})}
             for p in (data.get("products") or [])]
    return jsonify(status=status, catalog=cat, count=len(prods),
                   products=prods, raw=(None if prods else data))


@app.route("/admin/printful")
def admin_printful():
    if request.args.get("token") != os.environ.get("ADMIN_TOKEN", "mms-discover"):
        abort(403)
    what = request.args.get("what", "store")
    if what == "stores":
        status, data = printful.stores()
        return jsonify(status=status, what=what, data=data)
    if what == "find":
        q = request.args.get("q", "").lower()
        status, data = printful._req("GET", "/products")
        res = (data or {}).get("result") or []
        out = []
        for p in res:
            hay = ((p.get("brand") or "") + " " + (p.get("model") or "") + " " + (p.get("type_name") or "")).lower()
            if all(w in hay for w in q.split()):
                out.append({"id": p.get("id"), "brand": p.get("brand"), "model": p.get("model"),
                            "type_name": p.get("type_name"), "variant_count": p.get("variant_count")})
        return jsonify(status=status, q=q, count=len(out), scanned=len(res), products=out)
    if what == "variants":
        pid = request.args.get("id")
        status, data = printful.product(pid)
        res = data.get("result") or {}
        variants = [{"id": v.get("id"), "size": v.get("size"), "color": v.get("color"),
                     "in_stock": v.get("in_stock")} for v in (res.get("variants") or [])]
        return jsonify(status=status, id=pid, count=len(variants), variants=variants)
    if what == "store":
        status, data = printful.store_products()
        return jsonify(status=status, what=what, data=data)
    status, data = printful.catalog_products(limit=int(request.args.get("limit", "100")))
    return jsonify(status=status, what=what, data=data)


@app.route("/admin/anniversaries")
def admin_anniversaries():
    """Token-gated. Who has an open anniversary credit, who is MISSING a hire
    date in Microsoft 365 (they'd never get one), and what today's sweep would
    email. Dry by default; &run=1 actually sends (idempotent - never twice),
    but only once ANNIV_EMAILS is on."""
    if request.args.get("token") != os.environ.get("ADMIN_TOKEN", "mms-discover"):
        abort(403)
    res = anniversary.sweep(dry=request.args.get("run") != "1")
    res["settings"] = {"credit_usd": config.ANNIV_CREDIT_USD, "window_months": config.ANNIV_WINDOW_MONTHS,
                       "reminder_days": config.ANNIV_REMINDER_DAYS, "timezone": config.LOCAL_TZ,
                       "emails": "on" if config.ANNIV_EMAILS else "off"}
    return jsonify(res)


MAIL_SAMPLES = [
    ("receipt_company", "Accounting receipt: company card (cards + documents + swag in one checkout)"),
    ("approval_request", "Manager approval request (with Approve / Reject buttons)"),
    ("rejection", "Order not approved, to the orderer"),
    ("receipt_anniversary", "Accounting receipt: anniversary-credit order (Personal use)"),
    ("receipt_personal", "Employee receipt: own-card order (not reimbursable; accounting isn't copied)"),
    ("ops_alert", "Alert to you when a vendor rejects an order"),
    ("anniversary_open", "Happy work anniversary credit email"),
    ("anniversary_reminder", "Anniversary credit: use it soon reminder"),
]


def _sample_messages():
    """{key: build()} for one sample of every email the app sends, built by the real
    templates with made-up order data (no real person, no real order)."""
    u = {"name": "Sample Employee", "email": "sample.employee@mmsinconline.com", "role": config.ROLE_EMPLOYEE}
    ship, nm = _recipient({"firstName": "Sample", "lastName": "Employee", "addressLine1": "123 Main St",
                           "city": "Des Moines", "state": "IA", "postCode": "50309", "country": "US"})
    ctx = {"purpose": COMPANY_PURPOSES[0], "recipient": "ACME plant visit (sample)",
           "justification": "Sample order made by the email test. Nothing was ordered."}
    tee = SWAG_BY_ID.get("ap3") or {}
    colour = "Navy" if "Navy" in (tee.get("colors") or []) else (tee.get("colors") or [""])[0]
    logo = branding.item_logo_options(tee, colour)[0] if tee else None
    swag = [{"id": "ap3", "name": tee.get("name", "Unisex Staple T-Shirt"), "color": colour, "size": "L",
             "qty": 2, "price": item_unit_cost(tee, "L") if tee else 11.92, "logo": logo,
             # the real checkout's items carry these too; without them the estimate is $0.00
             "ship_first": tee.get("ship_first") or 5.49, "ship_addl": tee.get("ship_addl") or 2.00}]
    goods = round(sum(i["price"] * i["qty"] for i in swag), 2)
    emp = {"name": "Sample Employee", "title": "Account Manager", "email": "sample.employee@mmsinconline.com",
           "phone": "515-555-0100", "role": "", "territory": "south"}

    def print_order(status):
        o = _mk_order("Business Cards & Documents", "PRNT-%s-091500-101" % datetime.date.today().strftime("%Y%m%d"),
                      u, "company", 125,
                      [{"desc": "Business cards - Sample Employee", "qty": 100, "line": "-"},
                       {"desc": "MMS IA-NE-IL LINE LIST", "qty": 25, "line": "-"},
                       {"desc": "Printing", "qty": "", "line": "$48.10"},
                       {"desc": "Shipping - Standard (UPS)", "qty": "", "line": "$11.76"}],
                      ctx, ship, nm, status=status, total="$59.86")
        o["print_lines"] = [{"kind": "card", "emp": emp, "qty": 100, "title": "Business cards - Sample Employee"},
                            {"kind": "doc", "id": "doc2", "qty": 25, "title": "MMS IA-NE-IL LINE LIST (MMS)"}]
        o["_total_usd"] = 59.86
        o["packages"] = [{"key": "gelato", "vendor": "Gelato", "names": [l["title"] for l in o["print_lines"]],
                          "method_label": "Standard", "price": 11.76, "estimated": False,
                          "min": _add_workdays(_today(), 6).isoformat(), "max": _add_workdays(_today(), 9).isoformat(),
                          "basis": "Gelato's own dates, including printing time."}]
        return o

    def swag_order(status, payment="company", c=None, oid="SWAG"):
        shipv = estimate_shipping(swag) if tee else 5.49
        o = _mk_order("Swag & Apparel", "%s-%s-091500-202" % (oid, datetime.date.today().strftime("%Y%m%d")),
                      u, payment, 2,
                      [{"desc": "%s (%s/L)" % (swag[0]["name"], colour), "qty": 2, "line": _money(goods)},
                       {"desc": "Shipping (estimated)", "qty": "", "line": _money(shipv)}],
                      c or ctx, ship, nm, status=status, total=_money(goods + shipv))
        o["items"] = [dict(i) for i in swag]
        o["_total_usd"] = round(goods + shipv, 2)
        o["packages"] = [{"key": "printful", "vendor": "Printful", "names": _pkg_names(swag),
                          "method_label": "Standard", "price": shipv, "estimated": False,
                          "min": _add_workdays(_today(), 6).isoformat(), "max": _add_workdays(_today(), 8).isoformat(),
                          "basis": "Printful's own dates, including the time to make the items."}]
        return o

    def approval():
        p, s = print_order("pending"), swag_order("pending")
        return _approval_message([p, s], "sample.manager@mmsinconline.com", "APRV-SAMPLE")

    def rejection():
        return _rejection_message([print_order("rejected"), swag_order("rejected")], "sample.manager@mmsinconline.com",
                                  "Sample reason the manager typed: let's use the cards we already have.",
                                  "Sample Manager")

    def anniversary_receipt():
        c, _ = _order_context({}, "anniversary", False)
        a = swag_order("placed", "anniversary", c, "SWAGA")
        a["payment_label"] = "Company card - work-anniversary gift (no approval)"
        a["anniv"] = {"key": "2026-12-01", "used": goods, "remaining": round(config.ANNIV_CREDIT_USD - goods, 2),
                      "last_day_h": "Dec 31, 2026", "years": 5}
        return _receipt_message([a])

    def personal_receipt():
        c, _ = _order_context({}, "personal", False)
        p = swag_order("placed", "personal", c, "SWAGP")
        p["charge"] = {"items": goods, "shipping": 5.49, "tax": 1.73, "card_fee": 1.17,
                       "total": round(goods + 5.49 + 1.73 + 1.17, 2)}
        p["lines"] = _personal_lines(p["lines"], p["charge"])
        p["total"] = _money(p["charge"]["total"])
        p["stripe_payment_intent"] = "pi_SAMPLE"
        return _receipt_message([p])

    def receipt():
        a, b = print_order("placed"), swag_order("placed")
        return _receipt_message([a, b])

    def ops():
        return _ops_message(swag_order("failed", oid="SWAGX"), "the swag vendor",
                            "SAMPLE ALERT from the email test. Nothing happened; this is what a "
                            "failed-order alert looks like.")

    def anniv(kind):
        st = {"remaining": config.ANNIV_CREDIT_USD, "years": 5, "last_day_h": "Dec 31, 2026", "days_left": 7}
        msg = anniversary.email_message(kind, u["name"], st)
        msg["to"] = [u["email"]]
        return msg

    return {"receipt_company": receipt, "approval_request": approval, "rejection": rejection,
            "receipt_anniversary": anniversary_receipt, "receipt_personal": personal_receipt,
            "ops_alert": ops, "anniversary_open": lambda: anniv("start"),
            "anniversary_reminder": lambda: anniv("reminder")}


@app.route("/admin/mailtest")
def admin_mailtest():
    """Token-gated email check (Jayce 2026-12-07): &send=1 sends ONE sample of every
    email the app sends, built by the real templates with made-up order data, so you
    can confirm each kind arrives. It only runs while email test mode is on
    (MAIL_REDIRECT_TO), so no sample can ever reach a real person. The samples'
    Approve / Reject buttons open "order not found": there is no real order.
    (/admin/mailpreview shows the same samples in the browser and has the Send button.)

    &send=1&kind=<key> sends ONE sample and says exactly why if it wasn't sent.
    &send=1 alone opens the preview page's sender, which sends them one request
    each: all 8 in one request (with their pictures) could pass gunicorn's 30 s
    limit on Render's free tier, and a killed request reports nothing."""
    tok = request.args.get("token")
    if tok != os.environ.get("ADMIN_TOKEN", "mms-discover"):
        abort(403)
    listing = [{"key": k, "email": d} for k, d in MAIL_SAMPLES]
    if not config.MAIL_REDIRECT_TO:
        return jsonify(ok=False, sent=False, would_send=listing, error=MAILTEST_OFF)
    if request.args.get("send") != "1":
        return jsonify(ok=True, sent=False, redirect_to=config.MAIL_REDIRECT_TO, mail_mode=config.MAIL_MODE,
                       sender=config.MAIL_SENDER, would_send=listing,
                       how="open /admin/mailpreview?token=... and press Send all")
    kind = request.args.get("kind")
    if not kind:
        from urllib.parse import quote
        return redirect("/admin/mailpreview?token=%s&send=1" % quote(tok, safe=""))
    builders = _sample_messages()
    if kind not in builders:
        return jsonify(ok=False, sent=False, key=kind, detail="There is no sample email called %r." % kind), 404
    subject = ""
    try:
        msg = builders[kind]()
        subject = msg["subject"]
        sent, detail = _send(msg)
    except Exception as e:
        app.logger.exception("sample email %s failed", kind)
        sent, detail = False, "Building or sending it failed: %s" % e
    return jsonify(ok=bool(sent), sent=bool(sent), key=kind, subject=subject, redirect_to=config.MAIL_REDIRECT_TO,
                   detail="" if sent else str(detail))


MAILTEST_OFF = ("Email test mode is off. Set MAIL_REDIRECT_TO in Render (e.g. to the marketing mailbox) "
                "first: samples are only sent while every email is redirected.")


def _mailtest_sender(tok, asked):
    """The Send-all box on the preview list: sends each sample in its own request
    (see admin_mailtest) and shows sent / the exact reason next to each email.
    Sending starts only on a click, so reloading the page can't send them twice."""
    if not config.MAIL_REDIRECT_TO:
        return ('<div style="background:#F5F7F9;border:1px solid #E3E7EB;border-radius:8px;padding:14px 16px;'
                'margin:0 0 18px"><b>Sending is off.</b> %s</div>' % md.esc(MAILTEST_OFF))
    data = json.dumps({"tok": tok, "kinds": [k for k, _d in MAIL_SAMPLES],
                       "to": config.MAIL_REDIRECT_TO}).replace("</", "<\\/")
    return (
        '<div style="background:#FFF8D9;border:1px solid #E8CF6A;border-radius:8px;padding:14px 16px;margin:0 0 18px">'
        '<b>Send all %d to %s</b> (test mode: nobody else gets them; subjects start with [TEST]).%s<br>'
        '<button id="sendall" onclick="sendAll(this)" style="margin-top:10px;font:600 15px Segoe UI,Arial,sans-serif;'
        'background:#1D2D3B;color:#fff;border:0;border-radius:6px;padding:10px 18px;cursor:pointer">'
        'Send all %d now</button> <span id="sum" style="margin-left:10px;font-weight:600"></span></div>'
        '<script>const MT=%s;'
        'async function sendAll(b){b.disabled=true;b.textContent="Sending...";let ok=0;'
        'for(const k of MT.kinds){const el=document.getElementById("st-"+k);el.style.color="#5F6B76";'
        'el.textContent="sending...";let msg="";'
        'try{const r=await fetch("/admin/mailtest?token="+encodeURIComponent(MT.tok)+"&send=1&kind="+k);'
        'let j=null;try{j=await r.json()}catch(e){}'
        'if(j&&j.sent){ok++;el.style.color="#2E7D32";el.textContent="\\u2713 sent";continue}'
        'msg=j?(j.detail||j.error||"no reason given"):("the server answered HTTP "+r.status+'
        '(r.status>=500?" (it may have run out of time)":""))}'
        'catch(e){msg="no answer from the server ("+e+")"}'
        'el.style.color="#B3261E";el.textContent="\\u2717 NOT sent: "+msg}'
        'document.getElementById("sum").textContent=ok+" of "+MT.kinds.length+" sent to "+MT.to+'
        '(ok?". Check that inbox.":".");b.disabled=false;b.textContent="Send all again"}'
        '</script>'
        % (len(MAIL_SAMPLES), md.esc(config.MAIL_REDIRECT_TO),
           ' <b>Press the button to send them.</b>' if asked else "", len(MAIL_SAMPLES), data))


@app.route("/admin/mailpreview")
def admin_mailpreview():
    """Token-gated: see every email in the browser, SENDING NOTHING. No &kind -> the
    list; &kind=<key> -> that sample, with who it would go to and its subject."""
    tok = request.args.get("token")
    if tok != os.environ.get("ADMIN_TOKEN", "mms-discover"):
        abort(403)
    kind = request.args.get("kind")
    samples = _sample_messages()
    links = "".join('<li style="margin:0 0 6px"><a href="/admin/mailpreview?token=%s&kind=%s">%s</a> '
                    '<span id="st-%s" style="font-weight:600"></span></li>'
                    % (md.esc(tok), k, md.esc(d), k) for k, d in MAIL_SAMPLES)
    if kind not in samples:
        return ('<html><head><meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>Email previews</title></head><body style="font-family:Segoe UI,Arial,sans-serif;'
                'padding:24px;color:%s;max-width:900px"><h2>Email previews</h2><p>Every email the app sends, '
                'with sample data. Click one to see it; viewing sends nothing.</p>%s<ol>%s</ol></body></html>'
                % (md.INK, _mailtest_sender(tok, request.args.get("send") == "1"), links))
    msg = samples[kind]()
    who = " &middot; ".join("<b>%s:</b> %s" % (k, md.esc(", ".join(x for x in msg.get(f) or [] if x)))
                            for k, f in (("To", "to"), ("CC", "cc"), ("BCC", "bcc")) if any(msg.get(f) or []))
    bar = ('<div style="font-family:Segoe UI,Arial,sans-serif;font-size:13px;background:#FFF8D9;'
           'border-bottom:1px solid #E8CF6A;padding:10px 16px;color:#3D3400"><a href="/admin/mailpreview?token=%s">'
           '&larr; all emails</a> &nbsp; PREVIEW, not sent. %s<br><b>Subject:</b> %s</div>'
           % (md.esc(tok), who, md.esc(msg["subject"])))
    return ('<html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title>'
            '</head><body style="margin:0">%s%s</body></html>'
            % (md.esc(msg["subject"]), bar, graph.with_data_uris(msg["html"], msg.get("images"))))


@app.route("/setanniv/<d>")
def setanniv(d):
    """DEV mode only: pretend the demo user was hired on <YYYY-MM-DD> to try the
    anniversary credit ('clear' to stop). Does nothing when sign-in is on."""
    if config.AUTH_ENABLED:
        abort(404)
    if d in ("clear", "reset", "off"):
        session.pop("dev_hire", None)
    elif anniversary.parse_hire(d):
        session["dev_hire"] = d
    return redirect(request.args.get("next") or "/swag")


@app.route("/admin/cardprofiles")
def admin_cardprofiles():
    """Token-gated: what the business-card page will fill in for every person, from
    Microsoft 365, and what's missing (no phone / title / recognisable state or
    office -> they type it, or the back isn't picked for them). Fix it in Entra:
    user -> Properties (Job title, Office phone, Office, State)."""
    tok = os.environ.get("ADMIN_TOKEN", "mms-discover")
    if request.args.get("token") != tok:
        abort(403)
    if tok == "mms-discover":
        # This lists everyone's name, email and phone, and the default token is in
        # the public repo. Refuse until ADMIN_TOKEN is set to a secret in Render.
        return jsonify(ok=False, error="Set ADMIN_TOKEN in Render to your own secret first: this page lists "
                                       "everyone's contact details, and the default token is public."), 403
    ok, people = card_profile.everyone()
    return jsonify(ok=ok, people=len(people), complete=sum(1 for p in people if not p["missing"]),
                   missing=[p for p in people if p["missing"]], all=people if request.args.get("all") == "1" else None)


@app.route("/admin/budget")
def admin_budget():
    """Diagnostic: confirm WHERE budgets persist on the live server + that the
    location is writable (i.e. the persistent disk is mounted). Token-gated.
    Reports paths/counts only; pass &detail=1 to include per-user spend."""
    if request.args.get("token") != os.environ.get("ADMIN_TOKEN", "mms-discover"):
        abort(403)
    import budget
    store = budget.STORE
    d = os.path.dirname(store) or "."
    writable, probe_error = False, ""
    try:                                          # prove the live filesystem is writable
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, ".probe")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        writable = True
    except Exception as e:
        probe_error = str(e)
    data = budget._load()
    on_disk = config.DATA_DIR not in (config.FILES_DIR,) and not store.replace("\\", "/").endswith("files/budgets.json")
    out = {"data_dir": config.DATA_DIR, "budget_store": store,
           "store_dir_writable": writable, "probe_error": probe_error,
           "store_file_exists": os.path.exists(store),
           "looks_persistent": bool(on_disk),
           "current_period": budget.period_key(), "resets": budget.reset_human(),
           "users_tracked": len(data),
           "fse_budget": config.FSE_BUDGET_USD, "employee_budget": config.EMPLOYEE_BUDGET_USD}
    if request.args.get("detail") == "1":
        out["spend"] = data                        # per-email → period → $ (sensitive)
    return jsonify(**out)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print("MMS Material Ordering Hub | mode=%s | auth=%s | base=%s"
          % (config.GELATO_MODE, config.AUTH_ENABLED, config.PUBLIC_BASE_URL))
    app.run(host="0.0.0.0", port=port, debug=False)
