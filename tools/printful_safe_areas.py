"""Measure each Printful product's SAFE AREA from Printful's own design template and
freeze it into swag_catalog.json (`printful.safe_area`).

Why: Printful's print area includes bleed / wrap-around, and its design template marks
the part that is sure to show with a DASHED guide ("keep important elements inside").
A logo box that runs past that guide is cut off on the real product: the 75th-logo car
magnet lost the bottom of "75 YEARS" (seen 2026-12-15). `printful_mockups.make_position`
fits the logo inside `safe_area`, and test_print_accuracy.py checks every frozen
position against it, so the order and the preview both stay inside the guide.

The guide is modelled as a rounded rectangle, in PRINT-FILE pixels:
  {"top": T, "right": R, "bottom": B, "left": L, "radius": r, "template": id}
(a circle is a rounded rectangle whose radius is half its size). Solid lines are not
guides (cylinders draw solid panel lines at 1/4, 1/2, 3/4 of the wrap), so a side only
counts when its line is DASHED.

Read-only against Printful (GET templates + image downloads); writes the catalog only
with --write. Run:  python tools/printful_safe_areas.py [--write] [--sheet DIR] [item ...]
"""
import json, math, os, sys
from io import BytesIO

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import requests
from PIL import Image, ImageDraw
import config, printful, printful_mockups as pm

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG = os.path.join(ROOT, "swag_catalog.json")
ALPHA = 60                 # a template pixel at least this opaque is "ink" (guide or outline)


def _variant(it):
    pf = it["printful"]
    col = (it.get("colors") or [None])[0]
    szs = it.get("sizes") or []
    size = None if (it.get("category") == "Headwear" or not szs) else szs[len(szs) // 2]
    return printful.resolve_variant(pf["product_id"], (pf.get("color_map") or {}).get(col, col), size)


def template_for(it):
    """(template dict, RGBA image) of the design template this item's variant +
    placement uses, or (None, None)."""
    pf = it["printful"]
    st, d = pm._req("GET", "/mockup-generator/templates/%s" % pf["product_id"])
    r = (d or {}).get("result") or {}
    tmap = {t["template_id"]: t for t in r.get("templates") or []}
    vid = _variant(it)
    for vm in r.get("variant_mapping") or []:
        if vm.get("variant_id") != vid:
            continue
        for t in vm.get("templates") or []:
            if t.get("placement") == pf.get("print_placement") and t.get("template_id") in tmap:
                tpl = tmap[t["template_id"]]
                if not tpl.get("is_template_on_front"):
                    return tpl, None            # an opaque background: no guide to read
                img = Image.open(BytesIO(requests.get(tpl["image_url"], timeout=60).content)).convert("RGBA")
                return tpl, img
    return None, None


def _first_guide(get, length):
    """Distance from an edge to the first guide pixel along one scanline: skip the
    solid outline that touches the edge, then the transparent gap, then stop at ink."""
    d = 0
    while d < length and get(d) >= ALPHA:      # the print area's own outline
        d += 1
    while d < length and get(d) < ALPHA:
        d += 1
    return d if d < length // 2 else None


def _dashed(rgba, axis, pos, lo, hi, reach=1):
    """Is the line at `pos` (a column for axis='x', a row for 'y') DASHED between lo..hi?
    Printful draws its guide as alternating dark and light dashes (both opaque), so a
    guide is ink that keeps switching between dark and light along the line; a solid
    panel line (cylinders) stays one shade. `reach` = how far off `pos` the ink may sit
    (a curved guide drifts off a straight scanline)."""
    px = rgba.load()
    w, h = rgba.size
    seq = []
    for t in range(lo, hi):
        state = "n"                              # n = no ink, d = dark dash, l = light dash
        for o in sorted(range(-reach, reach + 1), key=abs):
            x, y = (pos + o, t) if axis == "x" else (t, pos + o)
            if 0 <= x < w and 0 <= y < h:
                r, g, b, al = px[x, y]
                if al >= ALPHA:
                    lum = 0.299 * r + 0.587 * g + 0.114 * b
                    state = "d" if lum < 110 else ("l" if lum > 150 else state)
                    if state != "n":
                        break
        seq.append(state)
    if len(seq) < 12:
        return False
    flips = sum(1 for i in range(1, len(seq)) if seq[i] != seq[i - 1])
    most = max(seq.count(k) for k in "ndl") / len(seq)
    return flips >= 6 and most <= 0.85


def measure(tpl, img):
    """The dashed guide inside the print area, in TEMPLATE pixels relative to the
    print area: dict(top, right, bottom, left, radius) or None."""
    box = (int(tpl["print_area_left"]), int(tpl["print_area_top"]),
           int(tpl["print_area_left"] + tpl["print_area_width"]),
           int(tpl["print_area_top"] + tpl["print_area_height"]))
    rgba = img.crop(box)
    a = rgba.split()[3]
    w, h = a.size
    px = a.load()
    sides = {}
    for side in ("left", "right", "top", "bottom"):
        found = []
        for frac in (0.38, 0.42, 0.58, 0.62):  # off centre: the centre line often carries a marker
            for o in range(-3, 4):
                if side in ("left", "right"):
                    y = int(h * frac) + o
                    get = (lambda d, y=y: px[d, y]) if side == "left" else (lambda d, y=y: px[w - 1 - d, y])
                    v = _first_guide(get, w)
                else:
                    x = int(w * frac) + o
                    get = (lambda d, x=x: px[x, d]) if side == "top" else (lambda d, x=x: px[x, h - 1 - d])
                    v = _first_guide(get, h)
                if v is not None:
                    found.append(v)
        if not found:
            continue
        # a curved guide is hit later off-centre; the smallest hit is closest to the true inset
        sides[side] = min(found)
    if len(sides) < 4:
        return None
    L, R, T, B = sides["left"], sides["right"], sides["top"], sides["bottom"]
    # every side must be a DASHED line, checked along its middle stretch; a circle's or a
    # rounded corner's sides are arcs, so allow the ink to drift off the scanline there
    span = lambda n: (int(n * 0.40), int(n * 0.60))
    checks = [("x", L) + span(h), ("x", w - 1 - R) + span(h), ("y", T) + span(w), ("y", h - 1 - B) + span(w)]
    if not all(_dashed(rgba, ax, p, lo, hi) or _dashed(rgba, ax, p, lo, hi, reach=10)
               for ax, p, lo, hi in checks):
        return None
    # Corner radius: walk the 45-degree line in from each corner of the guide's box. Skip
    # the ink the walk starts on (the opaque surround of a round item, or the guide's own
    # square corner), then the clear gap; the next ink is the guide's rounded corner, at
    # r * (sqrt(2) - 1) along the diagonal. No second ink = a square corner.
    half = min(w - L - R, h - T - B) / 2
    r = 0.0
    for (cx, cy, dx, dy) in ((L, T, 1, 1), (w - 1 - R, T, -1, 1), (L, h - 1 - B, 1, -1), (w - 1 - R, h - 1 - B, -1, -1)):
        def get(s_, cx=cx, cy=cy, dx=dx, dy=dy):
            x, y = cx + dx * s_, cy + dy * s_
            return max(px[x + ox, y + oy] for ox in (-1, 0, 1) for oy in (-1, 0, 1)
                       if 0 <= x + ox < w and 0 <= y + oy < h)
        s_ = 0
        lim = int(half)
        while s_ < lim and get(s_) >= ALPHA:
            s_ += 1
        while s_ < lim and get(s_) < ALPHA:
            s_ += 1
        if 0 < s_ < lim and s_ > 2:
            r = max(r, s_ * math.sqrt(2) / (math.sqrt(2) - 1))   # the roundest corner rules
    r = min(r, half)
    if r > 0.9 * half:
        r = half                                 # a dashed circle reads a little short: it IS a circle
    return dict(top=T, right=R, bottom=B, left=L, radius=r)


def to_printfile(g, tpl, it):
    """Template pixels -> print-file pixels (the units of `print_position`)."""
    pos = it["printful"].get("print_position") or {}
    aw, ah = pos.get("area_width"), pos.get("area_height")
    sx, sy = aw / tpl["print_area_width"], ah / tpl["print_area_height"]
    return {"top": round(g["top"] * sy), "right": round(g["right"] * sx), "bottom": round(g["bottom"] * sy),
            "left": round(g["left"] * sx), "radius": round(g["radius"] * min(sx, sy)), "template": tpl["template_id"]}


def main(argv):
    write = "--write" in argv
    sheet = argv[argv.index("--sheet") + 1] if "--sheet" in argv else None
    only = [a for a in argv if not a.startswith("--") and a != sheet]
    if not config.PRINTFUL_API_KEY:
        sys.exit("PRINTFUL_API_KEY is not set")
    raw = open(CATALOG, "rb").read()
    cat = json.loads(raw.decode("utf-8"))
    items = cat["items"] if isinstance(cat, dict) else cat
    tiles = []
    changed = 0
    for it in items:
        if it.get("fulfillment") != "printful" or not it.get("published"):
            continue
        if only and it["id"] not in only:
            continue
        tpl, img = template_for(it)
        if tpl is None:
            print("  %-5s no template for its variant/placement" % it["id"])
            continue
        g = measure(tpl, img) if img is not None else None
        safe = to_printfile(g, tpl, it) if g else None
        old = it["printful"].get("safe_area")
        print("  %-5s %-36s %s" % (it["id"], it["name"][:36], safe if safe else "no dashed guide"))
        if write and safe != old:
            if safe:
                it["printful"]["safe_area"] = safe
            else:
                it["printful"].pop("safe_area", None)
            changed += 1
        if sheet and img is not None:
            box = (int(tpl["print_area_left"]), int(tpl["print_area_top"]),
                   int(tpl["print_area_left"] + tpl["print_area_width"]),
                   int(tpl["print_area_top"] + tpl["print_area_height"]))
            view = Image.alpha_composite(Image.new("RGBA", img.size, (255, 0, 255, 255)), img).crop(box).convert("RGB")
            dr = ImageDraw.Draw(view)
            if g:
                w, h = view.size
                dr.rounded_rectangle([g["left"], g["top"], w - 1 - g["right"], h - 1 - g["bottom"]],
                                     radius=g["radius"], outline=(0, 160, 255), width=max(2, w // 200))
            view.thumbnail((320, 320))
            tiles.append((it["id"], view))
    if sheet and tiles:
        cols, sz = 6, 330
        out = Image.new("RGB", (cols * sz, ((len(tiles) + cols - 1) // cols) * (sz + 16)), "white")
        d = ImageDraw.Draw(out)
        for k, (iid, v) in enumerate(tiles):
            x, y = (k % cols) * sz, (k // cols) * (sz + 16)
            out.paste(v, (x + 5, y + 16))
            d.text((x + 4, y + 2), iid, fill="black")
        out.save(os.path.join(sheet, "safe_areas.png"))
        print("sheet:", os.path.join(sheet, "safe_areas.png"))
    if write and changed:
        text = json.dumps(cat, indent=2, ensure_ascii=False)
        if raw.rstrip(b"\r\n") != raw:          # keep the file's own ending
            text += "\n"
        if b"\r\n" in raw:
            text = text.replace("\n", "\r\n")
        open(CATALOG, "wb").write(text.encode("utf-8"))
        print("wrote safe_area for %d items" % changed)


if __name__ == "__main__":
    main(sys.argv[1:])
