"""More pictures per product for the store's gallery (Jayce, 2026-12-15: "I can't even
read the logo or properly see its placement ... if there are more images, add them").

Every picture is the VENDOR's own render of exactly what gets ordered (the same product,
logo file and print position), so the 1:1 rule holds for all of them:
  * the main picture, sharper: Printify at 1400 px from its 2048 px mockup (was 900),
    Printful at its native 1000 px (was 820);
  * the vendor's other camera views: Printify back / folded / worn, Printful's flat
    back, left, right, left-front, right-front;
  * a LOGO CLOSE-UP cut from the vendor's hi-res main picture. Where the logo is, is
    found by comparing it with the vendor's render of the SAME garment and camera with
    the other edition's logo: only the logo differs, so the difference is the logo.
    Nothing is drawn or pasted, it is a crop of the vendor's own picture;
  * Printify's size chart (one per item).

Files: assets/products/variants/<id>__<colour>__<logo>.jpg (main, replaces the old
.png/.jpg), assets/products/views/<id>__<colour>__<logo>__<view>.jpg (extras),
assets/products/sizecharts/<id>.jpg. app.py builds `img_views` / `size_chart` from them.

Read-only against the vendors (GET products, image downloads, Printful mockup TASKS,
which never create or charge an order).

    python gen_views.py printify [item ...]          # the edition in force (LOGO_EDITION)
    python gen_views.py printful [item ...]
    python gen_views.py printful-main ev14 ...       # main picture only (e.g. standard edition)
    python gen_views.py closeups [item ...]          # Printful logo close-ups, offline, run last
"""
import json, os, re, sys, time
from io import BytesIO

import requests
from PIL import Image, ImageChops, ImageFilter

import branding, config, printful, printify, printful_mockups as pm

ROOT = os.path.dirname(os.path.abspath(__file__))
PRODUCTS = os.path.join(ROOT, "assets", "products")
VAR_DIR = os.path.join(PRODUCTS, "variants")
VIEW_DIR = os.path.join(PRODUCTS, "views")
CHART_DIR = os.path.join(PRODUCTS, "sizecharts")
CATALOG = os.path.join(ROOT, "swag_catalog.json")
ED = branding.EDITION

MAIN_PX, VIEW_PX = 1400, 1200          # longest side of the saved pictures
PRINTIFY_VIEWS = {"back": "back", "folded": "folded", "person-front": "person"}
PRINTFUL_VIEWS = {"Zoomed-in": "closeup", "Back": "back", "Left": "left", "Right": "right",
                  "Left Front": "left-front", "Right Front": "right-front", "Left Side": "left",
                  "Right Side": "right"}
CLOSEUP_MAX = 0.40                     # a logo wider than this share of the picture is already legible


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def fetch(url):
    r = requests.get(url, timeout=120, headers={"User-Agent": "MMS-Ordering-App/1.0"})
    r.raise_for_status()
    return Image.open(BytesIO(r.content))


def save_jpg(img, path, px, quality=86):
    img = img.convert("RGB")
    if max(img.size) > px:
        img.thumbnail((px, px), Image.LANCZOS)
    img.save(path, "JPEG", quality=quality, optimize=True, progressive=True)
    return img.size


def _logo_box(a, other):
    """Bounding box of where `a` and `other` (same garment and camera, another logo)
    differ, or None when they differ almost everywhere (a different camera/lighting)."""
    b = other.convert("RGB")
    if b.size != a.size:
        b = b.resize(a.size, Image.LANCZOS)
    d = ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v > 40 else 0)
    # a median drops JPEG speckle but keeps strokes 2 px and wider (the thin rules
    # beside "75 YEARS"); then join the strokes into one blob
    d = d.filter(ImageFilter.MedianFilter(3)).filter(ImageFilter.MaxFilter(15))
    bb = d.getbbox()
    if not bb or (bb[2] - bb[0]) > a.width * CLOSEUP_MAX * 1.6:
        return None
    return bb


def closeup(main, others):
    """A crop of `main` around its logo, or None. `others` = pictures of the same
    garment and camera with OTHER logos: each reveals where the logos differ, and
    together (the union) they cover the whole logo even where one reference's logo
    overlaps it in the same colour."""
    a = main.convert("RGB")
    boxes = [bb for bb in (_logo_box(a, o) for o in others) if bb]
    if not boxes:
        return None
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    w, h = x1 - x0, y1 - y0
    # a logo already large in EITHER direction (a vertical logo down a bottle) needs no
    # close-up: the main picture already shows it big
    if min(w, h) < 6 or max(w, h) < 12 or w > a.width * CLOSEUP_MAX or h > a.height * CLOSEUP_MAX:
        return None
    side = min(int(max(max(w, h) * 1.85, min(w, h) * 3.2, a.width * 0.22)), a.width, a.height)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    left = max(0, min(cx - side // 2, a.width - side))
    top = max(0, min(cy - side // 2, a.height - side))
    return a.crop((left, top, left + side, top + side))


def _load():
    return json.load(open(CATALOG, encoding="utf-8"))


# ------------------------------------------------------------------ Printify
def _camera_of(item_id):
    try:
        import gen_printify
        return next((p[8] for p in gen_printify.PICKS if p[0] == item_id), "front")
    except Exception:
        return "front"


def _extra_views(item_id):
    """{Printify camera: gallery view} for an item: the garment views, or its own
    list (gen_printify.SWAG) for swag, which has other cameras."""
    import gen_printify
    return gen_printify.SWAG[item_id].get("views", {}) if item_id in gen_printify.SWAG else PRINTIFY_VIEWS


def _by_camera(prod, vids):
    out = {}
    for im in prod.get("images") or []:
        if vids & set(im.get("variant_ids") or []):
            out.setdefault(im["src"].split("camera_label=")[-1], im)
    return out


def printify_item(raw):
    it = branding.for_edition(raw, ED)
    py = it["printify"]
    st, prod = printify.get_product(py["product_id"])
    if st != 200:
        print("  %s: product %s -> HTTP %s" % (it["id"], py["product_id"], st)); return
    # the same garment with the OTHER edition's logo, to find the logo for the close-up
    other_ed = "standard" if ED != "standard" else "75th"
    oit = branding.for_edition(raw, other_ed) if (raw.get("editions") or {}).get("75th") else None
    oprod = None
    if oit and oit.get("printify", {}).get("product_id") != py["product_id"]:
        st2, oprod = printify.get_product(oit["printify"]["product_id"])
        oprod = oprod if st2 == 200 else None
    camera = _camera_of(it["id"])
    os.makedirs(VIEW_DIR, exist_ok=True)
    n = 0
    for colour in it["colors"]:
        lk = branding.item_logo_options(it, colour)[0]
        vids = {v for k, v in py["variants"].items() if k.split("|")[0] == colour}
        cams = _by_camera(prod, vids)
        hero = cams.get(camera) or cams.get("front")
        if not hero:
            print("  %s/%s: no %s picture" % (it["id"], colour, camera)); continue
        base = "%s__%s__%s" % (it["id"], slug(colour), lk)
        H = fetch(hero["src"] + "&s=2048")
        save_jpg(H, os.path.join(VAR_DIR, base + ".jpg"), MAIN_PX, 88)
        for f in (".png",):                          # an older main of another format would win
            if os.path.exists(os.path.join(VAR_DIR, base + f)):
                os.remove(os.path.join(VAR_DIR, base + f))
        made = ["main"]
        for cam, view in _extra_views(it["id"]).items():
            if cam in cams and cam != camera:
                save_jpg(fetch(cams[cam]["src"] + "&s=2048"), os.path.join(VIEW_DIR, "%s__%s.jpg" % (base, view)), VIEW_PX)
                made.append(view)
        if oprod:
            ovids = {v for k, v in oit["printify"]["variants"].items() if k.split("|")[0] == colour}
            ocams = _by_camera(oprod, ovids)
            ohero = ocams.get(camera) or ocams.get("front")
            crop = closeup(H, [fetch(ohero["src"] + "&s=2048")]) if ohero else None
            if crop:
                save_jpg(crop, os.path.join(VIEW_DIR, base + "__closeup.jpg"), VIEW_PX)
                made.append("closeup")
        n += 1
        print("  %s/%s: %s" % (it["id"], colour, ", ".join(made)))
    chart = next((im for im in prod.get("images") or [] if im["src"].endswith("camera_label=size-chart")), None)
    if chart:
        os.makedirs(CHART_DIR, exist_ok=True)
        save_jpg(fetch(chart["src"] + "&s=2048"), os.path.join(CHART_DIR, it["id"] + ".jpg"), VIEW_PX)
        print("  %s: size chart" % it["id"])
    return n


# ------------------------------------------------------------------ Printful
def _studio(img):
    """A transparent Printful mockup on the store's studio backdrop (as gen_products)."""
    import gen_products
    im = img.convert("RGBA")
    if im.getchannel("A").getextrema()[0] == 255:
        return im.convert("RGB")
    px = max(im.size)
    bg = gen_products.studio_bg(px)
    bg.alpha_composite(im, ((px - im.width) // 2, (px - im.height) // 2))
    return bg.convert("RGB")


def _task(pid, payload):
    st, d = pm._req("POST", "/mockup-generator/create-task/%s" % pid, payload)
    tk = ((d or {}).get("result") or {}).get("task_key")
    if not tk:
        return None, d
    for _ in range(80):
        time.sleep(3)
        _s, d2 = pm._req("GET", "/mockup-generator/task?task_key=%s" % tk)
        r = (d2 or {}).get("result") or {}
        if r.get("status") == "completed":
            return r, None
        if r.get("status") == "failed":
            return None, d2
    return None, "timeout"


def printful_item(raw, extras=True):
    it = dict(branding.for_edition(raw, ED), published=True)
    pf = it["printful"]
    pid = pf["product_id"]
    cmap = pf.get("color_map") or {}
    szs = it.get("sizes") or []
    size = None if (it.get("category") == "Headwear" or not szs) else szs[len(szs) // 2]
    _st, pfd = pm._req("GET", "/mockup-generator/printfiles/%s" % pid)
    offered = ((pfd or {}).get("result") or {}).get("options") or []
    groups = {}
    for col in it["colors"]:
        vid = printful.resolve_variant(pid, cmap.get(col, col), size)
        if not vid:
            print("  %s/%s: no variant" % (it["id"], col)); continue
        for lk in branding.item_logo_options(it, col):
            groups.setdefault(lk, []).append((col, vid))
    os.makedirs(VIEW_DIR, exist_ok=True)
    made = 0
    for lk, colvids in groups.items():
        f = {"placement": pf["print_placement"], "image_url": branding.item_logo_url(it, lk),
             "position": pf["print_position"]}        # EXACTLY what the order sends
        files = [f] + [dict(f, placement=t) for t in pf.get("extra_placements") or []]
        # No option group: the MAIN picture stays Printful's default style, as before.
        payload = {"variant_ids": sorted({v for _, v in colvids}), "format": "png", "files": files}
        more = [o for o in offered if o in PRINTFUL_VIEWS]
        if extras and more and "Front" in offered:
            # "Front" FIRST: without it Printful makes another view (the back!) the main picture
            payload["options"] = ["Front"] + more
        r, err = _task(pid, payload)
        if not r:
            print("  %s/%s: mockup FAILED %s" % (it["id"], lk, err)); continue
        by_vid = {}
        for m in r.get("mockups") or []:
            for v in m.get("variant_ids") or []:
                by_vid.setdefault(v, m)
        others = {}
        for col, vid in colvids:
            m = by_vid.get(vid)
            if not m:
                print("  %s/%s/%s: no mockup" % (it["id"], col, lk)); continue
            base = "%s__%s__%s" % (it["id"], slug(col), lk)
            main = _studio(fetch(m["mockup_url"]))
            old_png = os.path.join(VAR_DIR, base + ".png")
            # the CLOSE-UP needs the same garment with another logo: the old picture of the
            # other edition (same camera), read before anything is overwritten
            save_jpg(main, os.path.join(VAR_DIR, base + ".jpg"), MAIN_PX, 88)
            if os.path.exists(old_png):
                os.remove(old_png)
            views = ["main"]
            seen = set()
            for e in (m.get("extra") or []) if extras else []:
                view = PRINTFUL_VIEWS.get(e.get("title") or e.get("option"))
                if not view or view in seen:
                    continue
                seen.add(view)
                save_jpg(_studio(fetch(e["url"])), os.path.join(VIEW_DIR, "%s__%s.jpg" % (base, view)), VIEW_PX)
                if view == "closeup":
                    open(os.path.join(VIEW_DIR, base + "__closeup.vendor"), "w").close()
                views.append(view)
            if not extras or "closeup" in seen:       # Printful's own zoomed view wins
                pass
            elif os.path.exists(os.path.join(VIEW_DIR, base + "__closeup.jpg")):
                os.remove(os.path.join(VIEW_DIR, base + "__closeup.jpg"))   # stale: redone by `closeups`
            made += 1
            print("  %s/%s/%s: %s" % (it["id"], col, lk, ", ".join(views)))
        time.sleep(2)                                  # pace create-task calls
    return made


def _reference_pictures(item_id, colour, logo):
    """Every other main picture of the SAME product and colour with a DIFFERENT logo
    (same vendor camera): both editions' logos."""
    pre = "%s__%s__" % (item_id, slug(colour))
    out = []
    for f in sorted(os.listdir(VAR_DIR)):
        if f.startswith(pre) and f.rsplit(".", 1)[-1] in ("png", "jpg"):
            k = f[len(pre):].rsplit(".", 1)[0]
            if k != logo and "__" not in k:
                out.append(os.path.join(VAR_DIR, f))
    return out


def printful_closeups(raw):
    """Logo close-ups for a Printful item's current pictures (offline: no vendor calls).
    Run after every edition's main pictures are rendered, so the reference shows the
    logo at the same print position."""
    it = branding.for_edition(raw, ED)
    n = 0
    for col in it["colors"]:
        for lk in branding.item_logo_options(it, col):
            base = "%s__%s__%s" % (it["id"], slug(col), lk)
            main = os.path.join(VAR_DIR, base + ".jpg")
            dest = os.path.join(VIEW_DIR, base + "__closeup.jpg")
            if not os.path.exists(main) or (os.path.exists(dest) and _vendor_zoom(base)):
                continue
            refs = _reference_pictures(it["id"], col, lk)
            crop = closeup(Image.open(main), [Image.open(r) for r in refs]) if refs else None
            if crop:
                save_jpg(crop, dest, VIEW_PX)
                n += 1
            elif os.path.exists(dest):
                os.remove(dest)
            print("  %s/%s/%s: %s" % (it["id"], col, lk, "closeup" if crop else "no close-up (%s)" % (
                "no reference picture" if not refs else "logo already large, or not found")))
    return n


def _vendor_zoom(base):
    """True when the close-up file came from Printful's own Zoomed-in view."""
    return os.path.exists(os.path.join(VIEW_DIR, base + "__closeup.vendor"))


def refresh_hero(raw):
    """The STANDARD edition's catalog hero (assets/products/<id>.png) = its default
    colour x default logo main picture, after that picture was re-rendered."""
    it = branding.for_edition(raw, "standard")
    col = it["colors"][0]
    lk = branding.item_logo_options(it, col)[0]
    src = os.path.join(VAR_DIR, "%s__%s__%s.jpg" % (it["id"], slug(col), lk))
    dest = os.path.join(ROOT, (raw.get("image") or "").lstrip("/").replace("asset/", "assets/", 1))
    if os.path.exists(src) and dest.endswith(".png"):
        Image.open(src).convert("RGB").save(dest, "PNG", optimize=True)
        print("  %s: hero %s refreshed" % (raw["id"], os.path.basename(dest)))


def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, only = argv[0], argv[1:]
    items = [i for i in _load() if i.get("published")]
    print("edition: %s" % ED)
    if cmd == "printify":
        for raw in items:
            if raw.get("fulfillment") == "printify" and (not only or raw["id"] in only):
                printify_item(raw)
    elif cmd == "closeups":
        for raw in items:
            if raw.get("fulfillment") == "printful" and (not only or raw["id"] in only):
                printful_closeups(raw)
    elif cmd in ("printful", "printful-main"):
        config.PRINTFUL_STORE_ID = config.PRINTFUL_STORE_ID or printful.store_id()
        for raw in items:
            if raw.get("fulfillment") == "printful" and (not only or raw["id"] in only):
                printful_item(raw, extras=(cmd == "printful"))
                if ED == "standard":
                    refresh_hero(raw)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
