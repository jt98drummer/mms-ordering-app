"""
Printful Mockup Generator client — fetch photorealistic, on-brand product
mockups for the storefront. Printful composites the SAME MMS logo print file
that fulfillment uses onto a real photo of the garment, so the preview matches
what ships.

Read-only w.r.t. orders: creating a mockup task never creates or charges an
order. Requires PRINTFUL_API_KEY. The logo `image_url` must be PUBLICLY
reachable (Printful's servers fetch it) — we point at the deployed app's
/asset/print/ files.

Reuses printful._req() for auth headers + store-id handling.
"""
import re, json, time, urllib.request
import printful


def _retry_secs(data):
    """Pull the 'try again after N seconds' hint out of a 429 body."""
    try:
        m = re.search(r"after (\d+) second", json.dumps(data))
        return int(m.group(1)) if m else None
    except Exception:
        return None


def _req(method, path, payload=None, tries=5):
    """printful._req with automatic 429 backoff (the mockup generator is
    rate-limited to a couple of create-task calls per minute)."""
    st, data = printful._req(method, path, payload)
    for _ in range(tries - 1):
        if st != 429:
            break
        wait = (_retry_secs(data) or 30) + 2
        print("    rate-limited; waiting %ds..." % wait)
        time.sleep(wait)
        st, data = printful._req(method, path, payload)
    return st, data


_pf_cache = {}


def _result(data):
    return (data or {}).get("result") or {}


def printfiles(product_id):
    """Available print placements + areas for a catalog product (cached)."""
    pid = str(product_id)
    if pid in _pf_cache:
        return 200, _pf_cache[pid]
    st, data = _req("GET", "/mockup-generator/printfiles/%s" % product_id)
    if st == 200 and data:
        _pf_cache[pid] = data
    return st, data


def area_for(product_id, variant_id, placement):
    """Print-area (width, height) in px for a variant+placement, from printfiles."""
    _st, data = printfiles(product_id)
    r = _result(data)
    by_id = {p.get("printfile_id"): p for p in (r.get("printfiles") or [])}
    for vp in (r.get("variant_printfiles") or []):
        if vp.get("variant_id") == variant_id:
            p = by_id.get((vp.get("placements") or {}).get(placement))
            if p:
                return p.get("width"), p.get("height")
    pfs = r.get("printfiles") or []
    return (pfs[0].get("width"), pfs[0].get("height")) if pfs else (None, None)


def thread_option_for(product_id, placement):
    """The embroidery thread option id this product expects FOR THIS PLACEMENT.

    Printful namespaces the option per placement — `thread_colors_chest_left`,
    `thread_colors_front_large`, or plain `thread_colors`. Sending the wrong id
    is a hard 400 ("option is missing or incorrect"), so read it from the
    catalog rather than guessing.
    """
    st, data = _req("GET", "/products/%s" % product_id)
    prod = ((data or {}).get("result") or {}).get("product") or {}
    ids = [o.get("id") for o in (prod.get("options") or []) if o.get("id")]
    thread_ids = [i for i in ids if i.startswith("thread_colors") and "_3d" not in i]
    if not thread_ids:
        return None
    suffix = (placement or "").replace("embroidery_", "")
    want = "thread_colors_" + suffix
    if want in thread_ids:
        return want
    if "thread_colors" in thread_ids:
        return "thread_colors"
    return thread_ids[0]


def spec_kwargs(pf):
    """The catalog fields that decide where the logo sits on a Printful item, read in
    ONE place so the storefront mockup and the real order can never use different ones."""
    pf = pf or {}
    return dict(style=pf.get("print_style"), fill=pf.get("print_fill"),
                safe=pf.get("safe_area"), front_x=pf.get("print_front_x"))


def print_spec(product_id, variant_id, prefer_chest=False, style=None, fill=None, aspect=None,
               safe=None, front_x=None):
    """THE single source of truth for how the MMS logo is placed on a product.

    Returns (placement, position) — used both to render the storefront mockup
    and to submit the real Printful order, so the preview and the printed
    garment can never disagree. Frozen into swag_catalog.json by
    `gen_products.py printspec` so ordering needs no API call.
    """
    placement = choose_placement(product_id, prefer_chest=prefer_chest)
    if not placement:
        return None, None
    aw, ah = area_for(product_id, variant_id, placement)
    # `style` lets the catalog override how the logo sits on non-garment goods
    # ("default" alone can't tell a mug wrap from a flat mouse pad).
    return placement, make_position(aw, ah, style or placement_style(placement), fill=fill, aspect=aspect,
                                    safe=safe, front_x=front_x)


def placement_style(placement):
    if "chest_left" in placement:
        return "chest_left"
    if placement == "default":
        return "wrap"                       # mugs: full-wrap print area
    if placement.startswith("embroidery"):
        return "center"
    return "front"


# True aspect ratio (w/h) of the MMS brand logo files in assets/print/.
# The position box is sized from THIS so the box matches the artwork; Printful
# fits the image inside the box, so a mismatched box would silently shrink it.
LOGO_ASPECT = 4555.0 / 1482.0

# How much of the print area's width the logo should occupy, per placement style.
# 1.0 = fill the placement edge-to-edge (what Printful does by default).
FILL = {
    "chest_left": 0.95,   # left-chest embroidery: ~3.8" on a 4" area
    "center":     1.00,   # cap / beanie front embroidery: fill the panel
    "front":      0.64,   # DTG chest print: ~7.7" on a 12" area (not full-front)
    "wrap":       0.22,   # mug / tumbler / bottle: small, on the visible face
    "flat":       0.86,   # flat goods printed edge-to-edge: sticker, magnet, mouse pad
    "cover":      0.62,   # journal / notebook cover, golf towel: centred, some margin
}
# Vertical placement inside the area (fraction from top); None = centre.
VPOS = {"chest_left": None, "center": None, "front": 0.24, "wrap": None,
        "flat": None, "cover": None}


def in_safe(box, safe, aw, ah):
    """Does the logo box {left, top, width, height} lie wholly inside the safe area?
    `safe` (tools/printful_safe_areas.py) is a rounded rectangle given as insets from the
    print area's edges + a corner radius, in print-file pixels; None = no guide."""
    if not safe:
        return True
    x0, y0 = safe.get("left", 0), safe.get("top", 0)
    x1, y1 = aw - safe.get("right", 0), ah - safe.get("bottom", 0)
    bx0, by0 = box["left"], box["top"]
    bx1, by1 = bx0 + box["width"], by0 + box["height"]
    if bx0 < x0 or by0 < y0 or bx1 > x1 or by1 > y1:
        return False
    r = safe.get("radius") or 0
    if r <= 0:
        return True
    # a corner of the box must not sit in a rounded-off corner of the guide: (sx, sy) says
    # which way is "outwards" for that corner
    for (px, py, cx, cy, sx, sy) in ((bx0, by0, x0 + r, y0 + r, -1, -1), (bx1, by0, x1 - r, y0 + r, 1, -1),
                                     (bx0, by1, x0 + r, y1 - r, -1, 1), (bx1, by1, x1 - r, y1 - r, 1, 1)):
        if (px - cx) * sx > 0 and (py - cy) * sy > 0 and (px - cx) ** 2 + (py - cy) ** 2 > r * r:
            return False
    return True


def make_position(aw, ah, style, fill=None, aspect=None, safe=None, front_x=None):
    """Build a file `position` box sized to the logo's real aspect ratio.

    Printful fits the artwork inside this box preserving aspect, so the box is
    computed to match the logo exactly and is always clamped inside the print
    area. Used for BOTH the storefront mockup and the real order (print_spec).

    `safe` = the product's safe area (the dashed guide on Printful's design template,
    measured by tools/printful_safe_areas.py): the print area includes bleed / the part
    that wraps round an edge, so a logo past the guide is cut off on the real item (the
    75th car magnet lost the bottom of "75 YEARS"). With a safe area, `fill` is a fraction
    of the SAFE width and the box is centred in it, then shrunk until no corner sits in
    a rounded-off corner of the guide.
    `front_x` = where the visible front of a cylinder is, as a fraction of the wrap's
    width (Printful's CamelBak faces the camera at 0.25, not 0.5); the logo is centred
    there. None = the middle of the print area.
    """
    if not (aw and ah):
        return None
    # `aspect` = width / height of the print file being placed. The 75th-anniversary
    # files are a different shape from the standard ones (branding.ASPECTS), and a
    # box of the wrong shape makes Printful shrink the artwork inside it.
    LOGO_ASPECT = aspect or globals()["LOGO_ASPECT"]
    # per-item override wins (catalog `printful.print_fill`) — print areas vary
    # enormously between products, so one fraction per style isn't enough.
    f = fill if fill else FILL.get(style, 0.64)
    # the region the logo may use: the safe area if the product has one, else the area
    sx0, sy0 = (safe.get("left", 0), safe.get("top", 0)) if safe else (0, 0)
    sw = aw - sx0 - (safe.get("right", 0) if safe else 0)
    sh = ah - sy0 - (safe.get("bottom", 0) if safe else 0)
    if style == "vertical":
        # Rotated logo running UP a cylinder: size by the print area's HEIGHT so
        # it never wraps off the visible face (a horizontal logo on a tumbler
        # clips as it curves away). Aspect is inverted for the rotated artwork.
        h = sh * f
        w = h / LOGO_ASPECT
        if w > sw:
            w = float(sw); h = w * LOGO_ASPECT
        w, h = int(w), int(h)
        cx = aw * front_x if front_x is not None else sx0 + sw / 2.0
        left = int(round(cx - w / 2.0))
        top = sy0 + max(0, (sh - h) // 2)
        return {"area_width": aw, "area_height": ah, "width": w, "height": h,
                "top": max(0, min(top, ah - h)), "left": max(0, min(left, aw - w))}
    w = sw * f
    h = w / LOGO_ASPECT
    # too tall -> fit by height (inside a safe area keep the same margin top and bottom
    # as at the sides; without one, the whole area height may be used, as before)
    hmax = sh * f if safe else float(sh)
    if h > hmax:
        h = hmax
        w = h * LOGO_ASPECT
    v = VPOS.get(style)
    while True:
        wi, hi = int(w), int(h)
        left = sx0 + (sw - wi) // 2
        top = (sy0 + int(sh * v)) if v is not None else sy0 + (sh - hi) // 2
        top = max(0, min(top, ah - hi))       # clamp inside the area
        left = max(0, min(left, aw - wi))
        box = {"area_width": aw, "area_height": ah, "width": wi, "height": hi, "top": top, "left": left}
        if in_safe(box, safe, aw, ah) or wi < 20:
            return box
        w, h = w * 0.99, h * 0.99             # a rounded guide corner clips it: a little smaller


def choose_placement(product_id, prefer_chest=False):
    """Pick a sensible placement key from what the product actually supports.
    prefer_chest → left-chest (embroidery polos/jackets); else front (DTG)."""
    _st, data = printfiles(product_id)
    avail = ((data or {}).get("result") or {}).get("available_placements") or {}
    keys = list(avail.keys())
    if not keys:
        return None
    def first(preds):
        for pred in preds:
            for k in keys:
                if pred(k):
                    return k
        return None
    if prefer_chest:
        return first([lambda k: "chest_left" in k, lambda k: "left_chest" in k,
                      lambda k: "chest" in k, lambda k: k == "front",
                      lambda k: "front" in k]) or keys[0]
    return first([lambda k: k == "front", lambda k: "front" in k,
                  lambda k: "default" in k]) or keys[0]


def create_task(product_id, variant_ids, placement, image_url, position=None):
    f = {"placement": placement, "image_url": image_url}
    if position:
        f["position"] = position
    payload = {"variant_ids": variant_ids, "format": "png", "files": [f]}
    return _req("POST", "/mockup-generator/create-task/%s" % product_id, payload)


def get_task(task_key):
    return _req("GET", "/mockup-generator/task?task_key=%s" % task_key)


def generate(product_id, variant_id, placement, image_url, position=None, timeout=120, poll=3):
    """Create a mockup task and poll until done. Returns (mockup_url, info)."""
    _st, data = create_task(product_id, [variant_id], placement, image_url, position)
    res = (data or {}).get("result") or {}
    task_key = res.get("task_key")
    if not task_key:
        return None, {"stage": "create", "status": _st, "data": data}
    deadline = time.time() + timeout
    while time.time() < deadline:
        _st2, d2 = get_task(task_key)
        r2 = (d2 or {}).get("result") or {}
        status = r2.get("status")
        if status == "completed":
            mocks = r2.get("mockups") or []
            return (mocks[0].get("mockup_url") if mocks else None), {"status": "completed"}
        if status == "failed":
            return None, {"stage": "poll", "status": "failed", "data": d2}
        time.sleep(poll)
    return None, {"stage": "poll", "status": "timeout"}


def generate_multi(product_id, variant_ids, placement, image_url, position=None, timeout=180, poll=3):
    """One create-task for MANY variants sharing a logo/placement (batches under
    the rate limit). Returns ({variant_id: mockup_url}, info)."""
    _st, data = create_task(product_id, variant_ids, placement, image_url, position)
    res = (data or {}).get("result") or {}
    tk = res.get("task_key")
    if not tk:
        return {}, {"stage": "create", "status": _st, "data": data}
    deadline = time.time() + timeout
    while time.time() < deadline:
        _s, d = get_task(tk)
        r = (d or {}).get("result") or {}
        status = r.get("status")
        if status == "completed":
            out = {}
            for m in (r.get("mockups") or []):
                for vid in (m.get("variant_ids") or []):
                    out.setdefault(vid, m.get("mockup_url"))
            return out, {"status": "completed", "n": len(out)}
        if status == "failed":
            return {}, {"stage": "poll", "status": "failed", "data": d}
        time.sleep(poll)
    return {}, {"stage": "poll", "status": "timeout"}


def download(url, dest):
    """Download a completed mockup to a local file. Returns bytes written."""
    req = urllib.request.Request(url, headers={"User-Agent": "MMS-Ordering-App/1.0"})
    with urllib.request.urlopen(req, timeout=90) as r:
        b = r.read()
    with open(dest, "wb") as f:
        f.write(b)
    return len(b)
