"""
Printify client (API v1) for MMS apparel (Jayce, 2026-11-16: Printify for swag;
launch picks 2026-12-01). Key from env PRINTIFY_API_KEY.

Each catalog item points at ONE Printify product that already carries the MMS
logo (built by gen_printify.py). An order references that product + variant, so
Printify prints exactly the design its own mockups — our storefront previews —
show. Printify charges the card on file for each order it puts into production.

⚠️ Printify puts API orders ON HOLD and then sends them to production
AUTOMATICALLY after the account's approval delay (24 h by default). So an order
left on hold is NOT a safe draft. Modes (PRINTIFY_MODE):
  dry   -> no API call; returns the payload
  draft -> create the order (proves Printify accepts it: product, variant,
           address) and CANCEL it at once — nothing is produced or charged
  live  -> create the order and send it to production immediately
"""
import json, time, urllib.request, urllib.error
import config

API = "https://api.printify.com/v1"
_shop = {"id": None}

# Printify's shipping_method codes
SHIPPING = {"standard": 1, "priority": 2, "express": 3, "economy": 4}


def _headers():
    return {"Authorization": "Bearer " + (config.PRINTIFY_API_KEY or ""),
            "User-Agent": "MMS-Ordering-App/1.0", "Content-Type": "application/json"}


def _req(method, path, payload=None, timeout=60):
    """(status, json). HTTP errors come back as (code, {"error": body}); network
    errors as (0, {"error": ...}). Retries politely on 429."""
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    for attempt in range(3):
        req = urllib.request.Request(API + path, data=data, headers=_headers(), method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8")
                return r.status, (json.loads(body) if body.strip() else {})
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            return e.code, {"error": e.read().decode("utf-8", "ignore")}
        except Exception as e:
            return 0, {"error": str(e)}
    return 0, {"error": "rate limited"}


def shop_id():
    """PRINTIFY_SHOP_ID, else the account's first shop (cached)."""
    if config.PRINTIFY_SHOP_ID:
        return str(config.PRINTIFY_SHOP_ID)
    if not _shop["id"]:
        st, data = _req("GET", "/shops.json")
        if st == 200 and isinstance(data, list) and data:
            _shop["id"] = str(data[0].get("id"))
    return _shop["id"]


def address(ship):
    """Our checkout recipient (gelato-style keys) -> Printify address_to."""
    sh = ship or {}
    a = {"first_name": sh.get("firstName") or "MMS", "last_name": sh.get("lastName") or "Team",
         "email": sh.get("email") or config.NOTIFY_EMAIL, "phone": sh.get("phone") or "",
         "country": (sh.get("country") or "US").upper(), "region": sh.get("state") or "",
         "address1": sh.get("addressLine1") or "", "address2": sh.get("addressLine2") or "",
         "city": sh.get("city") or "", "zip": sh.get("postCode") or ""}
    if sh.get("companyName"):
        a["company"] = sh["companyName"]
    return a


def order_payload(external_id, line_items, ship, shipping="standard"):
    return {"external_id": external_id, "label": external_id, "line_items": line_items,
            "shipping_method": SHIPPING.get(shipping, 1), "send_shipping_notification": False,
            "address_to": address(ship)}


def create_order(external_id, line_items, ship, shipping="standard"):
    """Create the order ON HOLD. Returns (status, response); the Printify order
    id is response["id"]. Dry mode: (0, {"mode": "dry", ...}). Draft/live with
    no key is an ERROR, never a silent dry run (an order that looked placed but
    never reached Printify).
    The caller then either send_to_production() (live) or cancel() (draft)."""
    payload = order_payload(external_id, line_items, ship, shipping)
    if config.PRINTIFY_MODE == "dry":
        return 0, {"mode": "dry", "note": "No Printify call made.", "payload": payload}
    if not config.PRINTIFY_API_KEY:
        return 0, {"error": "PRINTIFY_API_KEY is not set, so nothing was sent to Printify"}
    sid = shop_id()
    if not sid:
        return 0, {"error": "no Printify shop"}
    st, res = _req("POST", "/shops/%s/orders.json" % sid, payload, timeout=ORDER_TIMEOUT)
    if st == 0 or st >= 500:              # no answer / server error: it may still have been created
        found = recover(external_id)
        if found:
            return 200, dict(found, recovered=True, first_reply={"status": st, "error": str((res or {}).get("error"))[:300]})
    return st, res


ORDER_TIMEOUT = 90       # never call a slow reply a failure
LOOKUP_TRIES = 6         # after an unclear reply, look the order up this many times ...
LOOKUP_PAUSE = 5         # ... this many seconds apart (tests set 0)


def find_order(external_id):
    """The Printify order we created with this external_id (Printify keeps it as
    metadata.shop_order_id), or None. Checks the newest orders only."""
    sid = shop_id()
    if not sid:
        return None
    st, res = _req("GET", "/shops/%s/orders.json?limit=20" % sid)
    if st != 200 or not isinstance(res, dict):
        return None
    for o in res.get("data") or []:
        md = o.get("metadata") or {}
        if str(external_id) in (str(md.get("shop_order_id")), str(md.get("shop_order_label")), str(o.get("external_id"))):
            return o
    return None


def recover(external_id):
    for n in range(LOOKUP_TRIES):
        found = find_order(external_id)
        if found:
            return found
        if n + 1 < LOOKUP_TRIES:
            time.sleep(LOOKUP_PAUSE)
    return None


def shipping_rates(line_items, ship):
    """Printify's own shipping prices for these items to this address, in dollars,
    per speed it offers: ({"standard": 5.79, "priority": 14.39}, None), or
    (None, reason). No order is created. A speed it doesn't offer is left out.
    Its reply (cents) has `standard`, `priority` and `express`; `express` there is
    the OLD name of priority (always the same figure), not Printify Express, which
    it only sells on a few tees and reports as `printify_express`."""
    if not config.PRINTIFY_API_KEY:
        return None, "PRINTIFY_API_KEY is not set"
    sid = shop_id()
    if not sid:
        return None, "no Printify shop"
    st, res = _req("POST", "/shops/%s/orders/shipping.json" % sid,
                   {"line_items": line_items, "address_to": address(ship)})
    if st != 200 or not isinstance(res, dict) or res.get("standard") is None:
        return None, "Printify could not price shipping (HTTP %s): %s" % (st, str(res)[:200])
    out = {}
    for k in ("standard", "priority"):
        try:
            if res.get(k) is not None:
                out[k] = round(int(res[k]) / 100.0, 2)
        except (TypeError, ValueError):
            pass
    if "standard" not in out:
        return None, "Printify's shipping price could not be read: %s" % str(res)[:200]
    return out, None


def shipping_quote(line_items, ship):
    """Standard shipping only: (dollars, None) or (None, reason)."""
    rates, why = shipping_rates(line_items, ship)
    return (rates["standard"], None) if rates else (None, why)


# How long Printify's maker takes, for the delivery ESTIMATE the store shows (Printify
# quotes no delivery date before an order exists). Its catalog gives an average
# production time per product + maker; that moves with the season, so it is read live
# and kept for a few hours. Anything else the estimate needs is frozen in the catalog
# by `gen_printify.py leadtimes`.
_prod_cache = {}
PROD_TTL = 6 * 3600


def production_days(bp, pp, fallback=None):
    """Printify's average BUSINESS days to make this product at this maker, or
    `fallback` when it can't be read."""
    hit = _prod_cache.get((bp, pp))
    if hit and time.time() - hit[0] < PROD_TTL:
        return hit[1]
    val = None
    if config.PRINTIFY_API_KEY:
        st, res = _req("GET", "/catalog/blueprints/%s/print_providers.json" % bp, timeout=20)
        if st == 200 and isinstance(res, list):
            mine = next((p for p in res if p.get("id") == pp), None) or {}
            t = mine.get("production_time") or {}
            try:
                if t.get("unit") == "business_days" and float(t.get("average")) > 0:
                    val = float(t["average"])
            except (TypeError, ValueError):
                val = None
    if val is not None:
        _prod_cache[(bp, pp)] = (time.time(), val)
        return val
    return fallback


def charged(order):
    """What Printify bills for an order (items + shipping + tax), in dollars, from
    its order record; None while it is still calculating."""
    if not isinstance(order, dict) or order.get("status") == "cost-calculation":
        return None
    try:
        cents = int(order.get("total_price") or 0) + int(order.get("total_shipping") or 0) + int(order.get("total_tax") or 0)
    except (TypeError, ValueError):
        return None
    return round(cents / 100.0, 2) if cents else None


def tax(order):
    """The sales tax Printify adds (dollars), or None while it is still calculating.
    Printify quotes no tax before an order exists."""
    if not isinstance(order, dict) or order.get("status") == "cost-calculation":
        return None
    try:
        return round(int(order.get("total_tax") or 0) / 100.0, 2)
    except (TypeError, ValueError):
        return None


def bill_final(order, seen=None):
    """Is this order record's total really what Printify will charge? Leaving
    "cost-calculation" is NOT enough: 2026-12-17 a record read "on-hold" 3 seconds after
    the order, total_tax 0, and the $0.78 tax appeared later, so accounting's receipt was
    short. Final means: it went to production (that's when Printify charges the card), or
    it has its tax AND says the same total as the last time we looked (`seen`)."""
    if charged(order) is None:
        return False
    if order.get("sent_to_production_at"):
        return True
    return bool(tax(order)) and seen is not None and abs(charged(order) - float(seen)) < 0.005


def send_to_production(order_id):
    return _req("POST", "/shops/%s/orders/%s/send_to_production.json" % (shop_id(), order_id), {})


def cancel(order_id):
    return _req("POST", "/shops/%s/orders/%s/cancel.json" % (shop_id(), order_id), {})


def get_order(order_id):
    return _req("GET", "/shops/%s/orders/%s.json" % (shop_id(), order_id))


POLL_SECONDS = 1.5      # (tests set 0)


def wait_until_ready(order_id, max_wait=12):
    """Right after an order is created Printify spends a few seconds in
    "cost-calculation", and REFUSES to cancel or release it until that's done
    (found with the first real test order, 2026-12-01). Poll until it's past
    that, up to max_wait seconds. Returns the last status seen."""
    deadline = time.time() + max_wait
    while True:
        st, o = get_order(order_id)
        status = (o or {}).get("status") if st == 200 and isinstance(o, dict) else None
        if status and status != "cost-calculation":
            return status
        if time.time() >= deadline:
            return status
        time.sleep(POLL_SECONDS)


# ---- catalog / products (used by gen_printify.py, not at checkout) ----
def upload_image(file_name, b64):
    return _req("POST", "/uploads/images.json", {"file_name": file_name, "contents": b64}, timeout=180)


def create_product(body):
    return _req("POST", "/shops/%s/products.json" % shop_id(), body, timeout=180)


def get_product(product_id):
    return _req("GET", "/shops/%s/products/%s.json" % (shop_id(), product_id))


def delete_product(product_id):
    return _req("DELETE", "/shops/%s/products/%s.json" % (shop_id(), product_id))


def list_products(page=1):
    return _req("GET", "/shops/%s/products.json?limit=50&page=%d" % (shop_id(), page))


def blueprint_variants(bp, pp):
    return _req("GET", "/catalog/blueprints/%d/print_providers/%d/variants.json" % (bp, pp))


def blueprint_shipping(bp, pp):
    return _req("GET", "/catalog/blueprints/%d/print_providers/%d/shipping.json" % (bp, pp))
