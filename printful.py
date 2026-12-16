"""
Minimal Printful API client (Orders API v1) for ALL apparel (print + embroidery).
Key from env (PRINTFUL_API_KEY). Mode dry|draft|live mirrors gelato.py:
  dry   -> build payload, no API call
  draft -> create the order as a DRAFT (not fulfilled, not charged)
  live  -> create it with ?confirm=true, and if Printful still holds it as a draft,
           confirm it (POST /orders/{id}/confirm). A live order that is still a draft
           (or failed) afterwards is reported as NOT placed, never as placed.
"""
import json, urllib.request, urllib.error
import config

API = "https://api.printful.com"

def _headers():
    h = {"Content-Type": "application/json", "User-Agent": "MMS-Ordering-App/1.0"}
    if config.PRINTFUL_API_KEY:
        h["Authorization"] = "Bearer " + config.PRINTFUL_API_KEY
    if config.PRINTFUL_STORE_ID:
        h["X-PF-Store-Id"] = str(config.PRINTFUL_STORE_ID)
    return h

def _req(method, path, payload=None, timeout=40):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    hdrs = _headers()
    # Order endpoints are per store. Without the store header Printful answers
    # "Order not found!" for a lookup by OUR order number (/orders/@<oid>) even when
    # the order exists (seen live 2026-12-14), which silently broke recover().
    # The mockup generator is per store too ("This endpoint requires `store_id`!").
    if path.startswith(("/orders", "/mockup-generator")) and "X-PF-Store-Id" not in hdrs:
        sid = store_id()
        if sid:
            hdrs["X-PF-Store-Id"] = sid
    req = urllib.request.Request(API + path, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "ignore")}
    except Exception as e:
        return 0, {"error": str(e)}

_store_cache = {"id": None}

def stores():
    """List stores on the account (needs stores_list/read)."""
    return _req("GET", "/stores")              # not "/orders...": never asks for the store id

def store_id():
    """Resolve the store id: env override, else first store on the account (cached)."""
    if config.PRINTFUL_STORE_ID:
        return str(config.PRINTFUL_STORE_ID)
    if _store_cache["id"]:
        return _store_cache["id"]
    _st, data = stores()
    lst = (data or {}).get("result") or []
    if lst:
        _store_cache["id"] = str(lst[0].get("id"))
    return _store_cache["id"]

# Creating an order can take Printful well over 40 s: the first live-site test order
# (2026-12-10) took ~42 s, so the old 40 s limit reported "NOT placed" for an order
# Printful had in fact created. Wait longer, and before calling an order failed,
# look it up by OUR order number (external_id).
ORDER_TIMEOUT = 90
LOOKUP_TRIES = 6            # look this many times ...
LOOKUP_PAUSE = 5            # ... this many seconds apart (tests set 0)


def find_order(external_id):
    """The Printful order we created with this external_id, or None."""
    st, res = _req("GET", "/orders/@%s" % external_id)
    if st == 200 and isinstance(res, dict) and isinstance(res.get("result"), dict):
        return res["result"]
    return None


def _maybe_created(status, result):
    """A reply that does NOT prove the order wasn't created: no answer in time, a
    network error, a Printful server error, or 'this external id already exists'."""
    if status == 0 or status >= 500:
        return True
    err = str((result or {}).get("error") if isinstance(result, dict) else result).lower()
    return status in (400, 409) and "external" in err and ("exist" in err or "already" in err)


def recover(external_id):
    """After a reply that leaves it unclear, find the order if Printful made it.
    Printful can still be creating it for a while, so look a few times."""
    import time
    for n in range(LOOKUP_TRIES):
        found = find_order(external_id)
        if found:
            return found
        if n + 1 < LOOKUP_TRIES:
            time.sleep(LOOKUP_PAUSE)
    return None


def create_order(items, recipient, external_id=None, shipping=None):
    """items: [{variant_id, quantity, files:[{url}]}]. Honors config.PRINTFUL_MODE.
    external_id = our order number: Printful keeps it on the order, so a slow or
    lost reply can be checked instead of guessed (see recover()).
    shipping = the id of one of shipping_rates()'s choices ("PRINTFUL_FAST" = Express);
    left out, Printful uses STANDARD. An id it doesn't offer for this order is a 400."""
    mode = config.PRINTFUL_MODE
    if mode == "dry":
        return 0, {"mode": "dry", "note": "No Printful call made.", "items": items}
    if not config.PRINTFUL_API_KEY:      # draft/live with no key must FAIL, never pass as a dry run
        return 0, {"error": "PRINTFUL_API_KEY is not set, so nothing was sent to Printful"}
    # `confirm` is a QUERY parameter of POST /orders (Printful API docs). It used to
    # be sent in the JSON body, where Printful ignores it: the first live order
    # (Steph's, 2026-12-14) was created as a draft while the store said "placed".
    payload = {"recipient": recipient, "items": items}
    if external_id:
        payload["external_id"] = str(external_id)
    if shipping:
        payload["shipping"] = str(shipping)
    hdrs = _headers()
    sid = store_id()
    if sid:
        hdrs["X-PF-Store-Id"] = sid
    import urllib.request, urllib.error
    try:
        path = "/orders?confirm=true" if mode == "live" else "/orders"
        req = urllib.request.Request(API + path, data=json.dumps(payload).encode("utf-8"),
                                     headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=ORDER_TIMEOUT) as r:
            return _submitted(r.status, json.loads(r.read().decode("utf-8")))
    except urllib.error.HTTPError as e:
        st, res = e.code, {"error": e.read().decode("utf-8", "ignore")}
    except Exception as e:
        st, res = 0, {"error": str(e)}
    if external_id and _maybe_created(st, res):
        found = recover(external_id)
        if found:
            return _submitted(200, {"result": found, "recovered": True,
                                    "first_reply": {"status": st, "error": str((res or {}).get("error"))[:300]}})
    return st, res


# A live order in one of these states is NOT on its way to being made.
NOT_SUBMITTED = ("draft", "failed", "canceled", "cancelled")


def confirm_order(order_id):
    """Submit a draft for fulfillment. Printful charges the store's card at this point."""
    return _req("POST", "/orders/%s/confirm" % order_id, timeout=ORDER_TIMEOUT)


def _submitted(st, res):
    """Live mode: make sure the order Printful made is really submitted for
    fulfillment. A draft is confirmed; when the confirm reply is unclear the order is
    looked up. Still a draft (or failed / canceled) -> (502, error), so the store
    reports it as NOT placed. Other modes pass through unchanged."""
    if config.PRINTFUL_MODE != "live" or st not in (200, 201) or not isinstance(res, dict) \
            or not isinstance(res.get("result"), dict):
        return st, res
    o = res["result"]
    why = ""
    if (o.get("status") or "").lower() == "draft" and o.get("id"):
        cst, cres = confirm_order(o["id"])
        co = cres.get("result") if isinstance(cres, dict) else None
        if cst in (200, 201) and isinstance(co, dict):
            o = co
        else:
            why = str((cres or {}).get("error") if isinstance(cres, dict) else cres)[:300]
            gst, gres = _req("GET", "/orders/%s" % o["id"])
            if gst == 200 and isinstance(gres, dict) and isinstance(gres.get("result"), dict):
                o = gres["result"]
    status = (o.get("status") or "").lower()
    if status in NOT_SUBMITTED:
        return 502, {"error": "Printful order %s is '%s', not submitted for fulfillment%s"
                              % (o.get("id"), status, (": " + why) if why else ""),
                     "result": o}
    out = dict(res)
    out["result"] = o
    return st, out

def shipping_rates(items, recipient):
    """Printful's shipping choices for these items to this address. No order is
    created. items: [{variant_id, quantity}]. Returns (status, response); each entry
    of response["result"] has id (what an order's `shipping` takes), name, rate, and
    minDeliveryDate / maxDeliveryDate, which INCLUDE the time to make the items.
    Checked live 2026-12-14:
      - Express (id PRINTFUL_FAST) is only listed when the recipient has a PHONE
        number, and only when every item in the package qualifies (the Bella tees and
        the Richardson 112 cap did; partner-made goods such as the can cooler did not).
      - STANDARD_CARBON_OFFSET is STANDARD plus a few cents: same dates."""
    if not config.PRINTFUL_API_KEY:
        return 0, {"error": "no Printful key"}
    hdrs = _headers()
    sid = store_id()
    if sid:
        hdrs["X-PF-Store-Id"] = sid                 # this endpoint refuses a call without it
    rc = {k: recipient.get(k) for k in ("address1", "city", "country_code", "state_code", "zip", "phone")
          if recipient.get(k)}
    body = {"recipient": rc, "currency": config.CURRENCY,
            "items": [{"variant_id": i["variant_id"], "quantity": int(i.get("quantity", 1))} for i in items]}
    try:
        req = urllib.request.Request(API + "/shipping/rates", data=json.dumps(body).encode("utf-8"),
                                     headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "ignore")}
    except Exception as e:
        return 0, {"error": str(e)}


def estimate_costs(items, recipient, shipping=None):
    """What Printful will charge MMS for exactly this order — items, shipping,
    one-time fees (e.g. embroidery digitization) and sales tax — WITHOUT
    creating an order. Same items/recipient shapes as create_order(), and the
    same shipping method (STANDARD unless `shipping` names another of
    shipping_rates()'s ids), so the estimate matches the real charge.
    Returns (status, response); the costs are in response["result"]["costs"]."""
    if not config.PRINTFUL_API_KEY:
        return 0, {"error": "no Printful key"}
    hdrs = _headers()
    sid = store_id()
    if sid:
        hdrs["X-PF-Store-Id"] = sid
    try:
        body = {"recipient": recipient, "items": items}
        if shipping:
            body["shipping"] = str(shipping)
        req = urllib.request.Request(API + "/orders/estimate-costs", data=json.dumps(body).encode("utf-8"),
                                     headers=hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "ignore")}
    except Exception as e:
        return 0, {"error": str(e)}

def store_products(limit=100):
    """Products already set up in your Printful store (with variant ids + files)."""
    return _req("GET", "/store/products?limit=%d" % limit)

def product(pid):
    """Catalog product + its variant ids (GET /products/{id})."""
    return _req("GET", "/products/%s" % pid)

def catalog_products(limit=100, offset=0):
    """Printful blank catalog (garments you can choose)."""
    return _req("GET", "/products?limit=%d&offset=%d" % (limit, offset))


def logo_url_for(color):
    """Default logo print-file URL for a garment colour (delegates to branding)."""
    import branding
    return branding.logo_url(branding.default_logo(color))

def thread_colors_for(color):
    """Default embroidery thread palette for a garment colour (delegates to branding)."""
    import branding
    return branding.threads(branding.default_logo(color))


_variant_cache = {}
COLOR_ALIASES = {
    "gray": ["athletic heather", "dark grey heather", "sport grey", "graphite heather", "grey"],
    "grey": ["athletic heather", "dark grey heather", "sport grey"],
    "navy": ["navy", "true navy", "heather navy", "heather midnight navy"],
    "charcoal": ["dark grey heather", "charcoal", "graphite heather"],
    "white": ["white", "vintage white"],
    "black": ["black", "black heather", "vintage black"],
    "red": ["red", "cardinal", "true red", "heather red"],
    "natural": ["natural", "heather natural", "tan"],
}

def _variants(product_id):
    pid = str(product_id)
    if pid in _variant_cache:
        return _variant_cache[pid]
    _st, data = product(pid)
    vs = ((data or {}).get("result") or {}).get("variants") or []
    _variant_cache[pid] = vs
    return vs

def resolve_variant(product_id, color, size):
    """Return the Printful variant id for a product + color + size, or None.

    Matching is deliberately strict-first: EXACT colour, then a known alias,
    then (last resort) a candidate that is a substring OF the variant colour.

    ⚠️ Never match in the reverse direction (variant colour inside the
    candidate). That once let the variant "Black" satisfy a request for
    "Heather Grey / Black" — i.e. ship the wrong colour cap. Two-tone Printful
    colours ("Heather Grey / Black", "Black / Charcoal") make that a real risk.
    """
    if not product_id:
        return None
    vs = _variants(product_id)
    if not vs:
        return None
    c = (color or "").strip().lower()
    s = (size or "").strip().upper()
    # products whose variants all share one size (caps/beanies) ignore size
    one_size = len({(v.get("size") or "").strip().upper() for v in vs}) <= 1

    def size_ok(v):
        if not s or one_size:
            return True
        return (v.get("size") or "").strip().upper() == s

    cands = [x for x in ([c] + COLOR_ALIASES.get(c, [])) if x]
    for v in vs:                                   # 1. exact colour
        if (v.get("color") or "").strip().lower() == c and size_ok(v):
            return v.get("id")
    for v in vs:                                   # 2. known alias, exact
        if (v.get("color") or "").strip().lower() in cands and size_ok(v):
            return v.get("id")
    for x in sorted(cands, key=len, reverse=True):  # 3. candidate inside variant colour
        for v in vs:
            if x in (v.get("color") or "").strip().lower() and size_ok(v):
                return v.get("id")
    # 4. products with NO colour axis at all (e.g. golf towel, drawstring bag):
    #    every variant is colourless, so match on size only. Safe because there
    #    is no colour to get wrong.
    if all(not (v.get("color") or "").strip() for v in vs):
        for v in vs:
            if size_ok(v):
                return v.get("id")
    return None
