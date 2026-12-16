"""
Minimal Gelato API client (Order API v4).
Docs: https://dashboard.gelato.com/docs/orders/v4/create/
The card on your Gelato account is charged automatically for 'order' type.
"""
import json, urllib.request, urllib.error
import config

def _headers():
    return {"Content-Type": "application/json", "X-API-KEY": config.GELATO_API_KEY, "User-Agent": "MMS-Ordering-App/1.0"}

ORDER_TIMEOUT = 90         # creating an order can be slow; never call a slow reply a failure
LOOKUP_TRIES = 6           # after an unclear reply, look the order up this many times ...
LOOKUP_PAUSE = 5           # ... this many seconds apart (tests set 0)


def _post(url, payload, timeout=40):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_headers(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "ignore")}
    except Exception as e:
        return 0, {"error": str(e)}

def build_order_payload(order_ref, customer_ref, items, recipient, order_type="order",
                        shipment_method=None):
    """items: [{itemReferenceId, productUid, files:[{type,url}], quantity}]

    shipment_method: the exact shipmentMethodUid the orderer picked from the
    quote (e.g. 'ups_2_day'). Without one, Gelato uses the cheapest method of
    config.SHIPMENT_METHOD's type ('normal' / 'express')."""
    return {
        "orderType": order_type,                 # 'order' (live) or 'draft'
        "orderReferenceId": str(order_ref),
        "customerReferenceId": str(customer_ref),
        "currency": config.CURRENCY,
        "items": items,
        "shipmentMethodUid": shipment_method or config.SHIPMENT_METHOD,
        "shippingAddress": recipient,
    }


def order_ok(status, result):
    """Did Gelato accept the order? Dry mode counts as accepted (simulated)."""
    if status == 0 and isinstance(result, dict) and result.get("mode") == "dry":
        return True
    return status in (200, 201) and isinstance(result, dict) and bool(result.get("id"))

def find_order(order_ref):
    """The Gelato order with our orderReferenceId, or None."""
    st, res = _post(config.ORDER_API + ":search", {"orderReferenceIds": [str(order_ref)], "limit": 5})
    if st == 200 and isinstance(res, dict):
        for o in res.get("orders") or []:
            if o.get("id") and str(o.get("orderReferenceId")) == str(order_ref):
                return o
    return None


def recover(order_ref):
    """After a slow or lost reply, find the order if Gelato made it."""
    import time
    for n in range(LOOKUP_TRIES):
        found = find_order(order_ref)
        if found:
            return found
        if n + 1 < LOOKUP_TRIES:
            time.sleep(LOOKUP_PAUSE)
    return None


def charged(result):
    """What Gelato bills for an order, from its order record (the 'contract'
    receipt's total, tax included), or None when the reply doesn't say."""
    if not isinstance(result, dict):
        return None
    for r in result.get("receipts") or []:
        if (r.get("type") or "").lower() == "contract" and r.get("total") not in (None, ""):
            try:                       # a draft reports totalInclVat 0, so add the tax ourselves
                return round(float(r["total"]) + float(r.get("totalVat") or 0), 2)
            except (TypeError, ValueError):
                return None
    return None


def tax(result):
    """The sales tax Gelato adds to an order (its 'contract' receipt's totalVat), or
    None. Gelato's quotes carry no tax: it is only known once the order exists."""
    if not isinstance(result, dict):
        return None
    for r in result.get("receipts") or []:
        if (r.get("type") or "").lower() == "contract":
            try:
                return round(float(r.get("totalVat") or 0), 2)
            except (TypeError, ValueError):
                return None
    return None


def get_order(gelato_id):
    """Gelato's full record for one order (receipts included). Read-only."""
    return _get("%s/%s" % (config.ORDER_API, gelato_id))


def create_order(payload):
    """Returns (status_code, response_json). Honors config.GELATO_MODE.
    A reply that doesn't prove the order failed (no answer in time, network or
    server error) is checked by looking the order up by its orderReferenceId."""
    mode = config.GELATO_MODE
    if mode == "dry":
        return 0, {"mode": "dry", "note": "No Gelato call made. Payload saved for review.", "payload": payload}
    if not config.GELATO_API_KEY:        # draft/live with no key must FAIL, never pass as a dry run
        return 0, {"error": "GELATO_API_KEY is not set, so nothing was sent to Gelato"}
    if mode == "draft":
        payload = dict(payload, orderType="draft")
    # mode == 'live' keeps orderType 'order'
    st, res = _post(config.ORDER_API, payload, timeout=ORDER_TIMEOUT)
    if (st == 0 or st >= 500) and payload.get("orderReferenceId"):
        found = recover(payload["orderReferenceId"])
        if found:
            return 200, dict(found, recovered=True, first_reply={"status": st, "error": str((res or {}).get("error"))[:300]})
    return st, res

def quote(order_ref, customer_ref, products, recipient):
    """Best-effort price/shipping quote. Returns (status, json) or (0, {...})."""
    if config.GELATO_MODE == "dry" or not config.GELATO_API_KEY:
        return 0, {"mode": "dry", "note": "Quote skipped in dry mode."}
    payload = {
        "orderReferenceId": str(order_ref),
        "customerReferenceId": str(customer_ref),
        "currency": config.CURRENCY,
        "allowMultipleQuotes": False,
        "recipient": recipient,
        "products": products,
    }
    return _post(config.QUOTE_API, payload)

def _num(v, default=9999.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def shipping_options(methods):
    """Turn Gelato's raw shipment methods (often 6-8 carriers) into at most
    three clear choices for the orderer, cheapest first:

      Standard  - cheapest 'normal' method
      Expedited - cheapest 'express' method
      Fastest   - the method with the earliest latest-delivery day

    Duplicates are merged and any option that is BOTH no cheaper and no faster
    than another is dropped, so every choice shown is a real trade-off."""
    def opt(label, m):
        return {"label": label, "uid": m.get("shipmentMethodUid"), "carrier": m.get("name"),
                "type": (m.get("type") or "").lower(),
                "price": round(_num(m.get("price"), 0), 2),
                "days_min": m.get("minDeliveryDays"), "days_max": m.get("maxDeliveryDays"),
                "delivery_min": m.get("minDeliveryDate"), "delivery_max": m.get("maxDeliveryDate")}
    usable = [m for m in methods if m.get("shipmentMethodUid")]
    if not usable:
        return []
    price = lambda m: _num(m.get("price"))
    norm = [m for m in usable if (m.get("type") or "").lower() == "normal"]
    expr = [m for m in usable if (m.get("type") or "").lower() == "express"]
    picks = []
    if norm:
        picks.append(opt("Standard", min(norm, key=price)))
    if expr:
        picks.append(opt("Expedited", min(expr, key=price)))
    fastest = min(usable, key=lambda m: (_num(m.get("maxDeliveryDays")),
                                         _num(m.get("minDeliveryDays")), price(m)))
    picks.append(opt("Fastest", fastest))
    if not norm and not expr:                     # unknown types: just offer the cheapest too
        picks.insert(0, opt("Standard", min(usable, key=price)))

    out, seen = [], set()
    for p in picks:                                 # merge duplicates (keep first label)
        if p["uid"] not in seen:
            seen.add(p["uid"]); out.append(p)
    def dominated(a, b):                            # b is at least as cheap AND as fast, and better in one
        ad, bd = _num(a["days_max"]), _num(b["days_max"])
        return b["price"] <= a["price"] and bd <= ad and (b["price"] < a["price"] or bd < ad)
    out = [a for a in out if not any(dominated(a, b) for b in out if b is not a)]
    return sorted(out, key=lambda o: o["price"])


def quote_summary(order_ref, products, recipient, pick=None):
    """Real cost breakdown for a Gelato order, for showing BEFORE checkout.

    Returns a dict: {ok, items, shipping, total, method, method_uid,
    method_label, delivery_min, delivery_max, days_min, days_max, options} —
    or {ok: False, error} when unavailable (dry mode, no key, network).

    `options` are the shipping choices the orderer can pick from
    (see shipping_options). `pick` is the shipmentMethodUid they chose; when it
    is missing or no longer offered, the default (cheapest of
    config.SHIPMENT_METHOD's type) is used — callers that must honour an
    explicit pick compare `method_uid` against it."""
    st, res = quote(order_ref, "mms-quote", products, recipient)
    if st not in (200, 201) or not isinstance(res, dict):
        return {"ok": False, "error": (res or {}).get("error") or "quote unavailable",
                "status": st}
    qs = res.get("quotes") or []
    if not qs:
        return {"ok": False, "error": "no quote returned"}
    q = qs[0]
    items_total = round(sum(_num(p.get("price"), 0) for p in (q.get("products") or [])), 2)
    options = shipping_options(q.get("shipmentMethods") or [])
    if not options:
        return {"ok": False, "error": "no shipping options"}
    # Order-level surcharges Gelato bills on top of the carrier rate — e.g. a
    # "Carrier-imposed surcharge" ($0.40, every US quote seen) and a "Shipping
    # surcharge" for remote territories ($7.26 to Alaska). Leaving them out
    # understates what the card is charged, so fold them into every option.
    surcharge = round(sum(_num((q.get(k) or {}).get("price"), 0)
                          for k in ("carrierSurcharge", "territorySurcharge")
                          if isinstance(q.get(k), dict)), 2)
    for o in options:
        o["surcharge"] = surcharge
        o["price"] = round(o["price"] + surcharge, 2)
    want = (config.SHIPMENT_METHOD or "normal").lower()
    default = next((o for o in options if o["type"] == want), options[0])
    m = next((o for o in options if pick and o["uid"] == pick), default)
    return {"ok": True, "items": items_total, "shipping": m["price"], "surcharge": surcharge,
            "total": round(items_total + m["price"], 2),
            "method": m["carrier"], "method_uid": m["uid"], "method_label": m["label"],
            "currency": q.get("currency") or config.CURRENCY,
            "delivery_min": m["delivery_min"], "delivery_max": m["delivery_max"],
            "days_min": m["days_min"], "days_max": m["days_max"],
            "options": options}


def search_products(catalog, attribute_filters=None, limit=50):
    """List product UIDs in a catalog (e.g. 'cards', 'flyers'). Needs an API key."""
    url = config.PRODUCT_SEARCH.format(catalog=catalog)
    payload = {"attributeFilters": attribute_filters or {}, "limit": limit, "offset": 0}
    return _post(url, payload)


def _get(url):
    req = urllib.request.Request(url, headers=_headers(), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "ignore")}
    except Exception as e:
        return 0, {"error": str(e)}

def list_catalogs():
    return _get("https://product.gelatoapis.com/v3/catalogs")
