"""
Work-anniversary swag credit (Jayce, 2026-11-20).

Every employee (manager, FSE or employee alike) gets config.ANNIV_CREDIT_USD
($75) on each work anniversary to spend on anything in the swag store:

  * company card, NO manager approval, NO personal card;
  * the credit pays for the ITEMS. MMS covers shipping and sales tax on top,
    even when that takes the order past $75. Items beyond the remaining credit
    can't be paid with it;
  * ANNIVERSARY MONTH, not the exact date (managers' review, 2026-12-03): the
    credit opens on the 1st of the month they were hired in and can be spent
    until the end of that month (ANNIV_WINDOW_MONTHS = 1; 2 = through the end of
    the next month), across any number of orders. Whatever is left then
    expires. No stacking or carry-over: each anniversary is its own $75;
  * the first one comes in the hire month a year after hiring (hired Dec 20,
    2025 -> credit Dec 1-31, 2026). The hire date comes from the employee's
    Microsoft 365 profile (employeeHireDate); only its month and year matter.

Ledger (ANNIV_STORE):  {email: {"<anniversary date>": {"spent": $, "sent": [...]}}}
try_spend() is the ONLY safe way to spend: it checks and takes the credit in ONE
locked step (same discipline as budget.try_reserve — gunicorn runs several
workers, so "is there room?" then "take it" as two steps could overspend).
"""
import os, json, time, datetime
import config, graph
import mail_design as md
from budget import _FileLock

ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "email")   # gen_email_art.py

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

STORE = config.ANNIV_STORE
_LOCK = STORE + ".lock"
_HIRE_LOCK = config.HIRE_CACHE + ".lock"
HIRE_TTL = 12 * 3600          # ask Microsoft 365 about a person at most twice a day


# ---------------- dates ----------------
def _today():
    """Today's date where MMS is (anniversaries are calendar days, not instants)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo(config.LOCAL_TZ)).date()
    except Exception:               # no tz database (bare Windows dev box): US Central standard
        return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=6)).date()


def human(d):
    return "%s %d, %d" % (MONTHS[d.month - 1], d.day, d.year)


def parse_hire(v):
    """employeeHireDate ("2019-03-15T00:00:00Z") -> date(2019, 3, 15). Uses the
    calendar date as stored, never shifted by time zone: HR enters a date."""
    if not v:
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    try:
        return datetime.date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def _month_start(year, month, plus=0):
    """1st of the month `plus` months after year/month."""
    y, m = divmod(month - 1 + plus, 12)
    return datetime.date(year + y, m + 1, 1)


def window(hire, today=None):
    """The credit window open TODAY for someone hired on `hire`, or None.
    It runs from the 1st of the anniversary month for ANNIV_WINDOW_MONTHS
    calendar months. {start, last_day (inclusive), years, key}."""
    today = today or _today()
    hire = parse_hire(hire)
    if not hire or hire >= today:
        return None
    months = max(1, config.ANNIV_WINDOW_MONTHS)
    for year in (today.year, today.year - 1):    # a 2+ month window can span New Year
        if year <= hire.year:
            continue                             # nothing in the year they were hired
        start = _month_start(year, hire.month)
        if start > today:
            continue                             # this year's month hasn't come yet: try last year's
        last = _month_start(year, hire.month, months) - datetime.timedelta(days=1)
        if today <= last:
            return {"start": start, "last_day": last, "years": year - hire.year,
                    "key": start.isoformat()}
        return None                              # the latest window has closed: use it or lose it
    return None


# ---------------- ledger ----------------
def _e(email):
    return (email or "").strip().lower()


def _load(path=None):
    try:
        with open(path or STORE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save(d, path=None):
    path = path or STORE
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=2)
        f.flush()
        os.fsync(f.fileno())                     # money data: on disk before the swap
    os.replace(tmp, path)                        # atomic: never a torn file


def _rec(d, email, key):
    r = d.setdefault(email, {}).setdefault(key, {})
    r.setdefault("spent", 0.0)
    r.setdefault("sent", [])
    return r


def spent(email, key):
    r = _load().get(_e(email), {}).get(key) or {}
    return round(float(r.get("spent", 0.0)), 2)


def status(email, hire, today=None):
    """The open credit for the UI / checkout, or None when none is open today."""
    today = today or _today()
    w = window(hire, today)
    if not w or not _e(email):
        return None
    s = spent(email, w["key"])
    return {"credit": config.ANNIV_CREDIT_USD, "spent": s,
            "remaining": round(max(0.0, config.ANNIV_CREDIT_USD - s), 2),
            "key": w["key"], "years": w["years"],
            "start": w["start"].isoformat(), "last_day": w["last_day"].isoformat(),
            "last_day_h": human(w["last_day"]), "days_left": (w["last_day"] - today).days + 1}


def try_spend(email, key, amount):
    """Atomically take `amount` of the credit for the anniversary `key`.
    Returns (ok, remaining_before, remaining_after); nothing is written when
    the amount doesn't fit."""
    e, amt = _e(email), round(float(amount or 0), 2)
    if not e or not key or amt <= 0:
        return False, None, None
    with _FileLock(_LOCK):
        d = _load()
        r = _rec(d, e, key)
        before = round(config.ANNIV_CREDIT_USD - float(r["spent"]), 2)
        if amt > before + 1e-9:
            return False, before, before
        r["spent"] = round(float(r["spent"]) + amt, 2)
        _save(d)
        return True, before, round(before - amt, 2)


def release(email, key, amount):
    """Give credit back when an order fails after the credit was taken."""
    e, amt = _e(email), round(float(amount or 0), 2)
    if not e or not key or amt <= 0:
        return
    with _FileLock(_LOCK):
        d = _load()
        r = _rec(d, e, key)
        r["spent"] = round(max(0.0, float(r["spent"]) - amt), 2)
        _save(d)


def _claim_notice(email, key, kind):
    """Mark an email as sent BEFORE sending (True = this caller won), so two
    sweeps can never both send it."""
    with _FileLock(_LOCK):
        d = _load()
        r = _rec(d, _e(email), key)
        if kind in r["sent"]:
            return False
        r["sent"].append(kind)
        _save(d)
        return True


def _unclaim_notice(email, key, kind):
    with _FileLock(_LOCK):
        d = _load()
        r = _rec(d, _e(email), key)
        if kind in r["sent"]:
            r["sent"].remove(kind)
            _save(d)


def sent_notices(email, key):
    return list((_load().get(_e(email), {}).get(key) or {}).get("sent", []))


# ---------------- hire dates (Microsoft 365) ----------------
def _cache_put(entries):
    with _FileLock(_HIRE_LOCK):
        c = _load(config.HIRE_CACHE)
        c.update(entries)
        _save(c, config.HIRE_CACHE)


def hire_date_for(email):
    """This person's hire date from their Microsoft 365 profile, or None.
    Asked at most every HIRE_TTL per person; when Microsoft 365 can't be reached
    the last known value is used (and None if there never was one)."""
    e = _e(email)
    if not e:
        return None
    hit = _load(config.HIRE_CACHE).get(e)
    if hit and time.time() - float(hit.get("at", 0)) < HIRE_TTL:
        return parse_hire(hit.get("hire"))
    asked, hire = graph.user_hire_date(e)
    if asked:
        _cache_put({e: {"hire": hire, "at": time.time()}})
        return parse_hire(hire)
    return parse_hire((hit or {}).get("hire"))


# ---------------- the daily email sweep ----------------
def _first(name):
    return (name or "").split(" ")[0] or "there"


def email_message(kind, name, st):
    """The 'credit is open' (kind "start") or 'use it soon' (kind "reminder") email:
    {"subject", "html", "images"}. Celebratory and on-brand (Jayce, 2026-12-08): a
    banner picture, the amount large in gold, one navy button. No red anywhere:
    red reads as "something is wrong"."""
    m = md.Mail()
    shop = config.PUBLIC_BASE_URL.rstrip("/") + "/swag"
    amt = "$%.2f" % st["remaining"] if st["remaining"] % 1 else "$%d" % st["remaining"]
    first, last_day = md.esc(_first(name)), st["last_day_h"]
    how = [md.heading("How it works"),
           md.steps([("Pick your gear", "Shirts, hats, drinkware and more in the MMS store."),
                     ("Pay with your credit", "At checkout choose <b>Anniversary credit</b>. "
                                              "No approval needed."),
                     ("MMS covers the rest", "The credit pays for the items. MMS pays shipping and tax.")])]
    if kind == "start":
        years = st["years"]
        subj = "Happy work anniversary, %s! You have %s to spend in the MMS store" % (_first(name), amt)
        pic = m.picture("anniversary", lambda: md.png_file(os.path.join(ART, "anniversary.png")))
        blocks = [md.hero(pic, "Happy work anniversary!", 220),
                  md.text("Happy %d-year work anniversary, %s!" % (years, first), size=25, colour=md.NAVY,
                          weight=800, align="center", pad="26px 28px 6px"),
                  md.text("Thank you for %d year%s with Miller Mechanical Specialties. "
                          "To celebrate, MMS is giving you" % (years, "" if years == 1 else "s"),
                          colour=md.MUTED, align="center", pad="0 28px 14px"),
                  md.big_amount(amt, "to spend in the MMS store", "Use it by <b>%s</b>" % last_day),
                  md.buttons([("Shop the MMS store", shop, "primary")], align="center")] + how + [
                  md.note("<b>Use it by %s.</b> It's use it or lose it: anything left after that day "
                          "expires. You can spread it over more than one order." % last_day, "gift"),
                  md.spacer(10)]
        pre = "MMS is giving you %s to spend in the MMS store. Use it by %s." % (amt, last_day)
    else:
        n = st["days_left"]
        left = "%d more day%s" % (n, "" if n == 1 else "s")
        subj = ("Reminder: you still have %s of work-anniversary credit to spend in the MMS store "
                "(use it by %s)" % (amt, last_day))
        pic = m.picture("anniversary-reminder", lambda: md.png_file(os.path.join(ART, "anniversary_reminder.png")))
        blocks = [md.hero(pic, "Your anniversary gift is still waiting", 220),
                  md.text("%s, you still have %s to spend" % (first, amt), size=25, colour=md.NAVY,
                          weight=800, align="center", pad="26px 28px 6px"),
                  md.text("Your work-anniversary credit is good for <b>%s</b>, until %s. "
                          "Anything left after that expires." % (left, last_day),
                          colour=md.MUTED, align="center", pad="0 28px 4px"),
                  md.tiles([("Credit left", amt, "for items in the MMS store"),
                            ("Time left", "%d day%s" % (n, "" if n == 1 else "s"), "use it by %s" % last_day)]),
                  md.buttons([("Use my credit in the MMS store", shop, "primary")], align="center")] + how + [
                  md.spacer(6)]
        pre = "You have %s left to spend, %s. Use it by %s." % (amt, left, last_day)
    html = md.page(m, "gift", "Work anniversary", "", "", blocks, band=False, preheader=pre,
                   foot="You're getting this because it's your work-anniversary month at MMS.")
    return {"subject": subj, "html": html, "images": m.images}


def email_for(kind, name, st):
    """(subject, html) of email_message() (what the tests read)."""
    msg = email_message(kind, name, st)
    return msg["subject"], msg["html"]


def _send(kind, user, st):
    msg = email_message(kind, user.get("name"), st)
    ok, _ = graph.send_mail(msg["subject"], msg["html"], [user["email"]], images=msg["images"])
    return ok


def sweep(today=None, users=None, send=None, dry=False):
    """Run once a day: email each person whose credit just opened, and remind
    anyone with credit left when ANNIV_REMINDER_DAYS remain. Catches up on days
    it missed (inside the window). Idempotent: each email is claimed in the
    ledger before it's sent, and un-claimed if sending fails so the next run
    retries. dry=True reports what it WOULD send, touching nothing.
    With config.ANNIV_EMAILS off (before launch) every run is a dry run.
    Returns a summary (no hire dates in it)."""
    held = not dry and not config.ANNIV_EMAILS
    dry = dry or held
    today = today or _today()
    send = send or _send
    if users is None:
        ok, users = graph.list_users_hire_dates()
        if not ok:
            return {"ok": False, "error": "couldn't list users from Microsoft 365"}
    if not dry:
        _cache_put({u["email"]: {"hire": u.get("hire"), "at": time.time()} for u in users if u.get("email")})
    out = {"ok": True, "date": today.isoformat(), "people": len(users),
           "emails": "on" if config.ANNIV_EMAILS else "off - held until ANNIV_EMAILS=on",
           "missing_hire_date": [], "open_credits": [], "sent": [], "failed": []}
    for u in users:
        if not parse_hire(u.get("hire")):
            out["missing_hire_date"].append(u["email"])
            continue
        st = status(u["email"], u["hire"], today)
        if not st:
            continue
        out["open_credits"].append({"email": u["email"], "remaining": st["remaining"],
                                    "expires": st["last_day"]})
        if st["remaining"] <= 0:
            continue
        done = sent_notices(u["email"], st["key"])
        if st["days_left"] <= config.ANNIV_REMINDER_DAYS:
            kind = None if "reminder" in done else "reminder"
        else:
            kind = None if "start" in done else "start"
        if kind and dry:
            out["sent"].append({"email": u["email"], "kind": kind, "dry_run": True})
            continue
        if not kind or not _claim_notice(u["email"], st["key"], kind):
            continue
        if kind == "reminder" and "start" not in done:
            _claim_notice(u["email"], st["key"], "start")   # the reminder says it all
        if send(kind, u, st):
            out["sent"].append({"email": u["email"], "kind": kind})
        else:
            _unclaim_notice(u["email"], st["key"], kind)
            out["failed"].append({"email": u["email"], "kind": kind})
    return out
