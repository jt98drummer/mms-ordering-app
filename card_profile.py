"""
Business-card details from a person's Microsoft 365 profile (Jayce, 2026-12-10):
the card page opens already filled in with their own name, job title, email,
phone and the right line card for the back. They can still change any of it.

Read app-only with the existing User.Read.All permission (the same one the
manager lookup and the hire dates use). Nothing is ever written to Microsoft 365.

Territory (which line card goes on the back):
  technician job title           -> both line cards
  IA / NE / IL  (Iowa, Nebraska, Illinois)            -> south
  MN / WI / ND / SD (Minnesota, Wisconsin, Dakotas)   -> north
read from the profile's State, then Office, City, Department, Street address.
Nothing recognisable -> no guess: the shopper picks it.
"""
import re, time, logging

import config, graph

try:
    import requests
except Exception:
    requests = None

log = logging.getLogger("card_profile")
SELECT = ("displayName,givenName,surname,jobTitle,mail,userPrincipalName,businessPhones,mobilePhone,"
          "officeLocation,city,state,department,streetAddress,accountEnabled,userType")
CACHE_SECONDS = 3600
_cache = {}

_NORTH_NAMES = ("NORTH DAKOTA", "SOUTH DAKOTA", "MINNESOTA", "WISCONSIN")      # before the bare words
_SOUTH_NAMES = ("IOWA", "NEBRASKA", "ILLINOIS")
_NORTH_CODES = re.compile(r"\b(MN|WI|ND|SD)\b")
_SOUTH_CODES = re.compile(r"\b(IA|NE|IL)\b")
_FIELDS = (("state", "state"), ("officeLocation", "office"), ("city", "city"),
           ("department", "department"), ("streetAddress", "address"))


def _region(text):
    """'north' / 'south' / '' for one profile field. Ambiguous text gives ''."""
    up = " %s " % (text or "").upper()
    if not up.strip():
        return ""
    north = any(n in up for n in _NORTH_NAMES) or bool(_NORTH_CODES.search(up))
    for n in _NORTH_NAMES:                       # "SOUTH DAKOTA" must not read as "south"
        up = up.replace(n, " ")
    south = any(n in up for n in _SOUTH_NAMES) or bool(_SOUTH_CODES.search(up))
    if not (north or south):
        north, south = bool(re.search(r"\bNORTH\b", up)), bool(re.search(r"\bSOUTH\b", up))
    if north and not south:
        return "north"
    if south and not north:
        return "south"
    return ""


def territory(u, title=None):
    """(territory, where it came from) for a Graph user record; ('', '') = unknown."""
    title = u.get("jobTitle") if title is None else title
    if re.search(r"tech", title or "", re.I):
        return "both", "job title (technician)"
    for key, label in _FIELDS:
        t = _region(u.get(key))
        if t:
            return t, "%s: %s" % (label, u.get(key))
    return "", ""


def phone(raw):
    """'+1 (515) 555-0100' -> '515-555-0100'; anything else is kept as typed."""
    raw = (raw or "").strip()
    d = re.sub(r"\D", "", raw)
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    if len(d) == 10:
        return "%s-%s-%s" % (d[:3], d[3:6], d[6:])
    return raw


def from_graph(u):
    """The card fields from one Graph user record."""
    name = ("%s %s" % (u.get("givenName") or "", u.get("surname") or "")).strip() or (u.get("displayName") or "")
    title = (u.get("jobTitle") or "").strip()
    email = (u.get("mail") or u.get("userPrincipalName") or "").strip()
    ph = phone(((u.get("businessPhones") or [None])[0]) or u.get("mobilePhone"))
    terr, why = territory(u, title)
    missing = [lbl for lbl, v in (("job title", title), ("phone", ph), ("territory (state or office)", terr)) if not v]
    return {"name": name, "title": title, "email": email, "phone": ph, "territory": terr,
            "territory_from": why, "missing": missing}


def _get_user(email):
    tok = graph._app_token()
    if not (tok and requests and email):
        return None
    h = {"Authorization": "Bearer " + tok}
    try:
        r = requests.get("%s/users/%s" % (config.GRAPH_BASE, email), params={"$select": SELECT},
                         headers=h, timeout=20)
        if r.status_code == 404:                 # the sign-in name isn't the mailbox: match the mailbox
            r = requests.get("%s/users" % config.GRAPH_BASE, headers=h, timeout=20,
                             params={"$filter": "mail eq '%s'" % email.replace("'", "''"), "$select": SELECT})
            if r.status_code == 200:
                v = r.json().get("value") or []
                return v[0] if v else None
            return None
        return r.json() if r.status_code == 200 else None
    except Exception:
        log.exception("Microsoft 365 profile lookup failed")
        return None


def profile(email):
    """The card fields for one person, or None if Microsoft 365 can't be asked.
    Cached for an hour (the card page re-renders on every visit)."""
    key = (email or "").strip().lower()
    hit = _cache.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    u = _get_user(key)
    p = from_graph(u) if u else None
    if p:
        _cache[key] = (time.time() + CACHE_SECONDS, p)
    return p


def everyone():
    """(ok, [card fields + 'office'/'state']) for every enabled member with a mailbox,
    for the admin check page: who would get a card with something missing."""
    tok = graph._app_token()
    if not (tok and requests):
        return False, []
    url, params, out = "%s/users" % config.GRAPH_BASE, {"$select": SELECT, "$top": "999"}, []
    try:
        while url:
            r = requests.get(url, params=params, headers={"Authorization": "Bearer " + tok}, timeout=30)
            if r.status_code != 200:
                return False, out
            d = r.json()
            for u in d.get("value", []):
                if u.get("accountEnabled") is False or (u.get("userType") or "Member") != "Member" or not u.get("mail"):
                    continue
                out.append(dict(from_graph(u), office=u.get("officeLocation") or "", state=u.get("state") or ""))
            url, params = d.get("@odata.nextLink"), None
        return True, sorted(out, key=lambda x: x["name"].lower())
    except Exception:
        log.exception("Microsoft 365 user list failed")
        return False, out
