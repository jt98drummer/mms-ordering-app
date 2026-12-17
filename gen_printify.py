"""
Build the Printify apparel line (Jayce's launch picks, 2026-12-01).

  python gen_printify.py build [key ...]   create the Printify products, previews and catalog entries
  python gen_printify.py retire            unpublish the Printful apparel these picks replace
  python gen_printify.py descriptions      use each vendor's own product description (Printify / Printful)
  python gen_printify.py cleanup [--yes]   delete MMS TEMPLATE / PROBE products the catalog doesn't use
  python gen_printify.py edition [key ...] build the products for ANOTHER logo edition (LOGO_EDITION=75th):
                                           same garments, colours and sizes as the standard products, with
                                           that edition's logo. The standard products are left alone.
  python gen_printify.py scenes [key ...]  lifestyle pictures of the drinkware, for the edition in force
  python gen_printify.py leadtimes         freeze what the delivery estimate needs per item (printify.lead):
                                           Printify's average business days to make it, the days it allows
                                           itself to ship, and standard transit days in the US. Re-run when
                                           Printify's times change (the store also reads the average live).

For each pick:
  1. PROBE  - a throwaway product with every colour, to read Printify's real colour hexes
  2. DECIDE - colours + one logo per colour, with branding's contrast rule:
                embroidered -> the script-only "MMS" mark (the tagline is too small to
                               stitch): red thread where it reads, else white thread
                printed     -> red MMS + black text on light, red + white text on dark,
                               all-white where red doesn't read
  3. CREATE - the real store product with exactly those colours and logos
  4. FREEZE - cost per size, US shipping and variant ids into swag_catalog.json
  5. SHOW   - Printify's own mockup per colour becomes the storefront preview. An order
              references this same product, so the vendor prints what the preview shows.
"""
import os, sys, json, re, time, base64
from io import BytesIO
import requests
from PIL import Image
import config, branding, printify

HERE = os.path.dirname(os.path.abspath(__file__))
CATALOG = os.path.join(HERE, "swag_catalog.json")
PROD_DIR = os.path.join(HERE, "assets", "products")
VAR_DIR = os.path.join(PROD_DIR, "variants")
SIZE_ORDER = ["XS", "S", "M", "L", "XL", "2XL", "XXL", "3XL", "XXXL", "4XL", "5XL", "6XL",
              "LT", "XLT", "2XLT", "3XLT", "4XLT"]
EMB, PRINT = "embroidery", "print"
MAX_VARIANTS = 100          # Printify's limit per product

# key, name, category, blueprint, provider, decoration, position, scale, camera, default colour, description
PICKS = [
    ("mm1014", "MMS Stretch Golf Polo", "Polos", 1983, 217, EMB, "front_left_chest", 1, "front", "Night Navy",
     "Mercer+Mettle stretch jersey polo cut like a golf shirt: a short three-button placket and sleeves that end above the elbow. Wrinkle-resistant. MMS embroidered on the left chest."),
    ("mm1020", "MMS Heathered Stretch Polo", "Polos", 1982, 217, EMB, "front_left_chest", 1, "front", "Insignia Blue Heather",
     "Mercer+Mettle Recharge jersey polo in soft heathered colours, with stretch and a modern fit. MMS embroidered on the left chest."),
    ("cs418", "MMS Snag-Proof Work Polo", "Polos", 1985, 217, EMB, "front_left_chest", 1, "front", "Dark Navy",
     "CornerStone lightweight snag-proof polo: tough enough for the job site, wrinkle-resistant, and comes in the widest colour range. MMS embroidered on the left chest."),
    ("mm1015", "MMS Women's Stretch Polo", "Polos", 3210, 217, PRINT, "left_chest_dtf", 1, "left-chest", "Night Navy",
     "Mercer+Mettle women's stretch jersey polo with an open, modern collar. MMS printed on the left chest."),
    ("s608", "MMS Easy Care Button-Down", "Shirts", 1965, 217, EMB, "above_pocket", 1, "front", "Navy/Light Stone",
     "Port Authority long sleeve Easy Care shirt: wrinkle-resistant, with a front chest pocket. Sizes to 6XL. MMS embroidered above the pocket."),
    ("lw960", "MMS Women's UV Daybreak Shirt", "Shirts", 4035, 217, PRINT, "left_chest_dtf", 1, "left-chest", "True Navy",
     "Port Authority women's long sleeve UV Daybreak shirt: lightweight polyester, wrinkle-resistant, UPF sun protection. MMS printed on the left chest."),
    ("j763", "MMS Duck Cloth Work Jacket", "Outerwear", 1976, 217, EMB, "front_left_chest", 1, "front", "Duck Brown",
     "CornerStone duck canvas work jacket with a quilted lining, the classic Carhartt-style workwear look. MMS embroidered on the left chest."),
    ("csv40", "MMS Duck Cloth Vest", "Outerwear", 1971, 217, EMB, "front_left_chest", 1, "front", "Duck Brown",
     "CornerStone washed duck cloth vest for layering on the job site. MMS embroidered on the left chest."),
    ("csf630", "MMS Tough Fleece Hoodie", "Sweatshirts", 3448, 217, PRINT, "front_dtf", 0.6, "front", "Navy",
     "CornerStone Tough Fleece heavyweight pullover hoodie, built for cold mornings. MMS printed across the chest."),
    ("csf635", "MMS Tough Fleece Job Shirt", "Sweatshirts", 3451, 217, PRINT, "left_chest_dtf", 1, "left-chest", "Navy Blue",
     "CornerStone 12-oz Tough Fleece quarter-zip job shirt, a heavyweight work layer. MMS printed on the left chest."),
    ("cs620", "MMS Thermal-Lined Zip Hoodie", "Sweatshirts", 3445, 217, PRINT, "left_chest_dtf", 1, "left-chest", "Duck Brown",
     "CornerStone heavyweight full-zip hoodie with a thermal lining. MMS printed on the left chest."),
    ("st850", "MMS Stretch Quarter-Zip", "Outerwear", 2023, 217, EMB, "front_left_chest", 1, "front", "True Navy",
     "Sport-Tek Sport-Wick stretch quarter-zip: a light, moisture-wicking layer for the office or a cool job site. MMS embroidered on the left chest."),
    ("j325", "MMS Soft Shell Vest", "Outerwear", 1973, 217, EMB, "front_left_chest", 1, "front", "Dress Blue Navy",
     "Port Authority core soft shell vest: wind- and water-resistant. MMS embroidered on the left chest."),
    ("mm7200", "MMS Quilted Jacket", "Outerwear", 1961, 217, EMB, "front_left_chest", 1, "front", "Deep Black",
     "Mercer+Mettle quilted full-zip jacket, a dressier layer for customer visits. MMS embroidered on the left chest."),
    ("aa9410", "MMS Heavyweight Long Sleeve Pocket Tee", "T-Shirts", 6175, 217, PRINT, "left_pocket_dtf", 1, "front", "Black",
     "American Apparel super heavyweight cotton long sleeve tee with a chest pocket. MMS printed on the pocket."),
    # Drinkware (Jayce, 2026-12-16: "every drinkware option is over $20 which is insane")
    ("ev20", "MMS 20oz Tumbler", "Drinkware", 966, 86, PRINT, "front", 0.27, "front", "White",
     "Stainless steel 20oz tumbler with a clear sliding lid. MMS printed on the front."),
    ("ev21", "MMS Sport Bottle", "Drinkware", 614, 75, PRINT, "front", 0.27, "front", "Clear",
     "Clear 20oz Tritan plastic sport bottle with a straw lid. MMS printed on the front."),
    ("ev22", "MMS Coffee Mug", "Drinkware", 635, 99, PRINT, "front", 0.31, "right", "Navy",
     "White 11oz ceramic mug with a coloured inside and handle. MMS printed on both sides."),
]

# What a non-apparel pick needs beyond the tuple above:
#   colours / sizes - sell only these (default: everything Printify has in stock)
#   layout  - where the logo goes: [(x, y, scale), ...] as shares of the print area, one per
#             copy of the logo (default: one, centred, at the pick's scale). A mug's print area
#             wraps from one side of the handle to the other: a logo in the MIDDLE faces away
#             from whoever holds it and from both sides only half shows, so it goes on each side.
#   logo_on - the surface the logo is printed on when that isn't the colour's own shade (a
#             "Navy" mug is white outside). The contrast rule uses it.
#   name    - the store's name for it, when the vendor's title lists sizes we don't sell
#   text    - [(vendor's words, ours)]: description lines that aren't true of what we sell
#   views   - extra vendor pictures for the gallery {camera: view name} (gen_views.py). Only ones
#             that show the WHOLE logo or none: a side view with half a logo looks like a misprint
#   scenes  - lifestyle pictures {camera: view name}; Printify only returns them in the answer to
#             "create product", then drops them, so `gen_printify.py scenes` fetches them
# The mug is 11oz only and the tumbler white only because the store prices an item by SIZE:
# 15oz mugs ship for more, silver tumblers cost $1.74 more, black ones were sold out.
SWAG = {
    "ev20": {"colours": ["White"], "views": {}, "scenes": {"context-2": "scene"},
             "text": [("for higher color fidelity we recommend oversaturating your colors or overall image. ", ""),
                      ("less bright than on the mockup, ", "less bright than in the picture. ")]},
    "ev21": {"colours": ["Clear"], "views": {}, "scenes": {"opened": "opened"}},
    "ev22": {"name": "Accent Coffee Mug, 11oz",          # Printify's title says "(11, 15oz)"
             "colours": ["Navy", "Black", "Red"], "sizes": ["11oz"], "logo_on": "#ffffff",
             "layout": [(0.2, 0.5, 0.31), (0.8, 0.5, 0.31)],
             "views": {"left": "left"}, "scenes": {"context-1": "scene"},
             "text": [("Available in two generous sizes, 11oz (0.33 l) and 15oz (0.44 l), this mug", "This 11oz (0.33 l) mug"),
                      ("Available in two sizes: 11oz (0.33 l) and 15oz (0.44 l)", "Size: 11oz (0.33 l)")]},
}

# The Printful apparel these picks replace (Jayce: "orient what we currently have around the ideas").
RETIRE = ["ap1", "ap2", "ap8", "ap9", "ap12", "ap13", "ap14", "ap15", "ap17", "ap18", "ap19", "ap20",
          "ev5", "ev6", "ev15", "ev17", "ev18"]        # drinkware over $25 delivered (2026-12-16)


def vendor_name(brand, title):
    """'Mercer+Mettle™' + 'Mercer+Mettle™ Men's Stretch Jersey Polo' -> "Mercer+Mettle Men's Stretch Jersey Polo"."""
    clean = lambda t: re.sub(r"\s+", " ", re.sub(r"[\u00ae\u2122\ufffd]|\(Embroidery\)", "", t or "")).strip(" -|")
    b, t = clean(brand), clean(title)
    if b and b.lower() != "generic brand" and not t.lower().startswith(b.lower()):
        t = b + " " + t
    return t


def gender_of(title):
    """Men's / Women's / Unisex, from the vendor's own product name."""
    t = (title or "").lower()
    if "women" in t or "ladies" in t:
        return "womens"
    if "men's" in t or "mens " in t:
        return "mens"
    return "unisex"


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def size_key(s):
    return SIZE_ORDER.index(s) if s in SIZE_ORDER else 99


def must(st, data, what):
    if st not in (200, 201) or not isinstance(data, (dict, list)) or (isinstance(data, dict) and data.get("error")):
        raise RuntimeError("%s failed (%s): %s" % (what, st, str(data)[:400]))
    return data


_uploads = {}


def upload(logo_key):
    """Upload a logo print file once per run; returns Printify's image id."""
    if logo_key not in _uploads:
        fn = branding.LOGOS[logo_key]["file"]
        with open(os.path.join(HERE, "assets", "print", fn), "rb") as f:
            st, d = printify.upload_image(fn, base64.b64encode(f.read()).decode())
        _uploads[logo_key] = must(st, d, "upload " + fn)["id"]
    return _uploads[logo_key]


def logo_for(decoration, colour, hexes, edition="standard"):
    """The ONE logo this colour gets, or None when no MMS logo reads on it.
    `hexes` is every shade Printify lists for the colour: a two-tone colour
    ("Red/Light Stone") lists its trim FIRST and its body LAST, so a logo must
    read against all of them, never just the first."""
    def reads(key):
        return min(branding.logo_contrast(colour, key, h) for h in hexes) >= branding.min_contrast(key)
    if edition == "75th":
        # The anniversary logo is ONE design for stitching and printing alike (its
        # "75 YEARS" line is far larger than the old tagline). Red + black where both
        # read (light garments), all white on dark ones, all red as the last resort.
        for key in ("mms75_red_black", "mms75_white", "mms75_red"):
            if reads(key):
                return key
        return None
    if decoration == EMB:                                    # script-only mark: red thread, else white
        return "icon_red" if reads("icon_red") else ("icon_white" if reads("icon_white") else None)
    for key in ("red_black", "red_white", "white"):          # brand red first, all-white last
        if reads(key):
            return key
    return None


def colour_hexes(product):
    """{colour title: [hex, ...]} from a created product's options. Two-tone
    colours list the trim first and the garment body last."""
    out = {}
    for opt in product.get("options", []):
        if opt.get("type") == "color" or opt.get("name", "").lower().startswith("colo"):
            for v in opt.get("values", []):
                if v.get("colors"):
                    out[v["title"]] = list(v["colors"])
    return out


def product_body(title, desc, bp, pp, variants, groups, position, scale, layout=None):
    """groups: {logo_key: [variant ids]}; layout: see SWAG (one centred logo by default)"""
    spots = [tuple(s) for s in layout or [(0.5, 0.5, scale)]]
    return {"title": title, "description": desc, "blueprint_id": bp, "print_provider_id": pp,
            "variants": [{"id": v, "price": 19999, "is_enabled": True} for v in variants],
            "print_areas": [{"variant_ids": vids, "placeholders": [{"position": position, "images": [
                {"id": upload(k), "x": x, "y": y, "scale": s, "angle": 0} for x, y, s in spots]}]}
                for k, vids in groups.items() if vids]}


def build(pick):
    key, name, cat, bp, pp, dec, pos, scale, camera, default_colour, desc = pick
    extra = SWAG.get(key) or {}
    layout = extra.get("layout")
    st, cat_v = printify.blueprint_variants(bp, pp)
    cat_v = must(st, cat_v, "variants %s" % bp)
    vlist = cat_v.get("variants", cat_v) if isinstance(cat_v, dict) else cat_v
    vlist = [v for v in vlist if v["options"].get("color") in (extra.get("colours") or [v["options"].get("color")])
             and v["options"].get("size") in (extra.get("sizes") or [v["options"].get("size")])]
    if not vlist:
        raise RuntimeError("%s: none of the colours / sizes we want are in stock at Printify" % key)
    vinfo = {v["id"]: v["options"] for v in vlist}
    all_ids = list(vinfo)

    # 1. PROBE: every colour, to learn the real hexes. Printify allows at most
    #    100 variants per product, so big colour ranges are probed in batches.
    hexes, batch = {}, []
    by_colour = {}
    for vid, o in vinfo.items():
        by_colour.setdefault(o.get("color"), []).append(vid)
    colour_batches, cur = [], []
    for colour, vids in by_colour.items():
        if len(cur) + len(vids) > MAX_VARIANTS:
            colour_batches.append(cur)
            cur = []
        cur += vids
    if cur:
        colour_batches.append(cur)
    for ids in colour_batches:
        st, probe = printify.create_product(product_body("MMS PROBE - " + key, "colour probe", bp, pp, ids,
                                                         {"icon_red": ids}, pos, scale))
        probe = must(st, probe, "probe product %s" % key)
        hexes.update(colour_hexes(probe))
        printify.delete_product(probe["id"])

    # 2. DECIDE colours + logo per colour
    logos, dropped = {}, []
    for colour in sorted({o.get("color") for o in vinfo.values()}):
        lk = logo_for(dec, colour, [extra["logo_on"]] if extra.get("logo_on")
                      else hexes.get(colour) or [branding.color_hex(colour)])
        (logos.__setitem__(colour, lk) if lk else dropped.append(colour))
    if not logos:
        raise RuntimeError("%s: no colour takes an MMS logo" % key)
    # Printify's 100-variant cap: keep the default colour first, then the rest in
    # order until full; anything left over is reported, never silently lost.
    order = ([default_colour] if default_colour in logos else []) + [c for c in sorted(logos) if c != default_colour]
    kept, n = [], 0
    for c in order:
        if n + len(by_colour[c]) <= MAX_VARIANTS:
            kept.append(c)
            n += len(by_colour[c])
        else:
            dropped.append(c + " (Printify 100-variant cap)")
    logos = {c: logos[c] for c in kept}
    groups = {}
    keep_ids = []
    for vid, o in vinfo.items():
        lk = logos.get(o.get("color"))
        if lk:
            groups.setdefault(lk, []).append(vid)
            keep_ids.append(vid)

    # 3. CREATE the store product
    st, prod = printify.create_product(product_body(name, desc, bp, pp, keep_ids, groups, pos, scale, layout))
    prod = must(st, prod, "product %s" % key)

    # 4. FREEZE costs, sizes, variant ids, shipping
    cost = {}
    variants = {}
    for v in prod.get("variants", []):
        if not v.get("is_enabled") or v["id"] not in vinfo:
            continue
        o = vinfo[v["id"]]
        variants["%s|%s" % (o.get("color"), o.get("size"))] = v["id"]
        cost[o.get("size")] = max(cost.get(o.get("size"), 0), v["cost"] / 100.0)
    sizes = sorted(cost, key=size_key)
    reg = [c for s, c in cost.items() if size_key(s) <= SIZE_ORDER.index("XL")]
    st, ship = printify.blueprint_shipping(bp, pp)
    ship = must(st, ship, "shipping %s" % key)
    us = [p for p in ship.get("profiles", []) if p.get("countries") == ["US"]
          and set(p.get("variant_ids", [])) & set(keep_ids)]
    ship_first = max((p["first_item"]["cost"] for p in us), default=0) / 100.0
    ship_addl = max((p["additional_items"]["cost"] for p in us), default=0) / 100.0

    # 5. SHOW: Printify's own mockup per colour (cached to disk as JPEG)
    colours = [c for c in sorted(logos) if any(k.startswith(c + "|") for k in variants)]
    if default_colour in colours:
        colours.remove(default_colour)
        colours.insert(0, default_colour)
    os.makedirs(VAR_DIR, exist_ok=True)
    images = prod.get("images", [])
    for colour in colours:
        cids = {vid for k, vid in variants.items() if k.startswith(colour + "|")}
        mine = [im for im in images if cids & set(im.get("variant_ids", []))]
        pick_im = (next((im for im in mine if im["src"].endswith("camera_label=" + camera)), None)
                   or next((im for im in mine if im["src"].endswith("camera_label=front")), None)
                   or (mine[0] if mine else None))
        if not pick_im:
            raise RuntimeError("%s: no mockup for %s" % (key, colour))
        im = Image.open(BytesIO(requests.get(pick_im["src"], timeout=90).content)).convert("RGB")
        im.thumbnail((900, 900))
        im.save(os.path.join(VAR_DIR, "%s__%s__%s.jpg" % (key, slug(colour), logos[colour])), quality=86)
        if colour == colours[0]:
            im.save(os.path.join(PROD_DIR, "%s.jpg" % key), quality=86)
        time.sleep(0.1)

    st, bpd = printify._req("GET", "/catalog/blueprints/%d.json" % bp)
    bpd = bpd if st == 200 and isinstance(bpd, dict) else {}
    paras, specs = vendor_text(bpd.get("description", ""))
    entry = {
        "id": key, "name": extra.get("name") or vendor_name(bpd.get("brand"), bpd.get("title")) or name,
        "group": "Swag" if extra else "Apparel", "category": cat, "icon": "cup" if extra else "shirt",
        **({} if extra else {"gender": gender_of(bpd.get("title") or name)}),
        "specs": specs, "desc_source": "printify",
        "colors": colours, "sizes": sizes, "price": round(min(reg or cost.values()), 2),
        "price_by_size": {s: round(cost[s], 2) for s in sizes},
        "decoration": dec, "fulfillment": "printify", "image": "/asset/products/%s.jpg" % key,
        "published": True, "desc": "\n\n".join(paras),
        "color_hex": {c: (hexes.get(c) or [branding.color_hex(c)])[-1] for c in colours},   # body shade
        "fixed_logo": {c: logos[c] for c in colours},
        "sizes_by_color": {c: [z for z in sizes if "%s|%s" % (c, z) in variants] for c in colours},
        "ship_first": round(ship_first, 2), "ship_addl": round(ship_addl, 2),
        "printify": {"blueprint_id": bp, "print_provider_id": pp, "product_id": prod["id"],
                     "position": pos, "scale": scale, "variants": variants, "lead": lead_times(bp, pp)},
    }
    if layout:
        entry["printify"]["layout"] = [list(s) for s in layout]
    if extra.get("logo_on"):
        entry["logo_on"] = {c: extra["logo_on"] for c in colours}
    return entry, dropped


def load_items():
    return json.load(open(CATALOG, encoding="utf-8"))


def save_items(items):
    """Write the catalog the way it is stored (line endings, ending)."""
    old = open(CATALOG, "rb").read()
    text = json.dumps(items, indent=2, ensure_ascii=False)
    if old.endswith(b"\n"):
        text += "\n"
    if b"\r\n" in old:
        text = text.replace("\n", "\r\n")
    with open(CATALOG, "wb") as f:
        f.write(text.encode("utf-8"))


def build_edition(item, ed):
    """Another logo edition of a store item that already exists: the SAME garment,
    colours, sizes and print position, with that edition's logo per colour. Returns
    (what differs from the standard item, colours no logo of this edition reads on).
    The standard Printify product is not touched."""
    py = item["printify"]
    bp, pp, pos, scale = py["blueprint_id"], py["print_provider_id"], py["position"], py.get("scale", 1)
    dec = item.get("decoration")
    # every shade of each colour, from the standard product Printify already holds
    st, std = printify.get_product(py["product_id"])
    std = must(st, std, "standard product of %s" % item["id"])
    hexes = colour_hexes(std)
    # what Printify lists for this garment today (sold-out sizes can't be enabled)
    st, cat_v = printify.blueprint_variants(bp, pp)
    cat_v = must(st, cat_v, "variants %s" % bp)
    listed = {v["id"] for v in (cat_v.get("variants", cat_v) if isinstance(cat_v, dict) else cat_v)}
    logos, dropped = {}, []
    for colour in item["colors"]:
        on = (item.get("logo_on") or {}).get(colour)          # a "Navy" mug is white where the logo goes
        lk = logo_for(dec, colour, [on] if on else hexes.get(colour) or [branding.item_hex(item, colour)], ed)
        (logos.__setitem__(colour, lk) if lk else dropped.append(colour))
    if not logos:
        raise RuntimeError("%s: no colour takes a %s logo" % (item["id"], ed))
    groups, keep, gone = {}, [], []
    for name, vid in py["variants"].items():
        colour = name.split("|")[0]
        if colour not in logos:
            continue
        if vid not in listed:
            gone.append(name)
            continue
        groups.setdefault(logos[colour], []).append(vid)
        keep.append(vid)
    title = "%s (%s logo)" % (item["name"], ed)
    st, prod = printify.create_product(product_body(title, item.get("desc") or item["name"], bp, pp, keep, groups, pos, scale,
                                                    py.get("layout")))
    prod = must(st, prod, "product %s (%s)" % (item["id"], ed))
    # Printify's own mockup per colour = the storefront preview for this edition
    camera = next((p[8] for p in PICKS if p[0] == item["id"]), "front")
    colours = [c for c in item["colors"] if c in logos and any(n.startswith(c + "|") and v in keep
                                                                 for n, v in py["variants"].items())]
    os.makedirs(VAR_DIR, exist_ok=True)
    images = prod.get("images", [])
    for colour in colours:
        cids = {vid for n, vid in py["variants"].items() if n.startswith(colour + "|") and vid in keep}
        mine = [im for im in images if cids & set(im.get("variant_ids", []))]
        pick_im = (next((im for im in mine if im["src"].endswith("camera_label=" + camera)), None)
                   or next((im for im in mine if im["src"].endswith("camera_label=front")), None)
                   or (mine[0] if mine else None))
        if not pick_im:
            printify.delete_product(prod["id"])
            raise RuntimeError("%s: no %s mockup for %s" % (item["id"], ed, colour))
        im = Image.open(BytesIO(requests.get(pick_im["src"], timeout=90).content)).convert("RGB")
        im.thumbnail((900, 900))
        im.save(os.path.join(VAR_DIR, "%s__%s__%s.jpg" % (item["id"], slug(colour), logos[colour])), quality=86)
        time.sleep(0.1)
    # The variants THIS product has switched on: an order names a product + variant,
    # so a size that was sold out when this edition was built must not be offered in it.
    over = {"fixed_logo": {c: logos[c] for c in colours},
            "printify": {"product_id": prod["id"],
                         "variants": {n: v for n, v in py["variants"].items() if v in keep}}}
    if colours != item["colors"]:
        over["colors"] = colours                   # a colour this edition's logo can't be read on
    return over, dropped, gone


def scenes(item):
    """Printify's lifestyle pictures of an item as sold in the edition in force, for the gallery.
    Printify hands them out only while a product is being created, so this creates a throwaway
    product with exactly the item's colours, logo and placement, saves them and deletes it."""
    want = (SWAG.get(item["id"]) or {}).get("scenes") or {}
    it = branding.for_edition(item, branding.EDITION)
    py = it["printify"]
    groups = {}
    for name, vid in py["variants"].items():
        groups.setdefault(it["fixed_logo"][name.split("|")[0]], []).append(vid)
    st, prod = printify.create_product(product_body(
        "MMS TEST - scenes " + item["id"], "pictures only", py["blueprint_id"], py["print_provider_id"],
        list(py["variants"].values()), groups, py["position"], py.get("scale", 1), py.get("layout")))
    prod = must(st, prod, "scenes product %s" % item["id"])
    made = []
    try:
        out = os.path.join(PROD_DIR, "views")
        os.makedirs(out, exist_ok=True)
        for colour in it["colors"]:
            vids = {v for k, v in py["variants"].items() if k.startswith(colour + "|")}
            for cam, view in want.items():
                src = next((im["src"] for im in prod.get("images", []) if vids & set(im.get("variant_ids", []))
                            and im["src"].endswith("camera_label=" + cam)), None)
                if not src:
                    print("%-7s %s: Printify sent no %s picture" % (item["id"], colour, cam)); continue
                im = Image.open(BytesIO(requests.get(src + "&s=2048", timeout=90).content)).convert("RGB")
                im.thumbnail((1200, 1200), Image.LANCZOS)
                im.save(os.path.join(out, "%s__%s__%s__%s.jpg" % (item["id"], slug(colour), it["fixed_logo"][colour], view)),
                        "JPEG", quality=86, optimize=True, progressive=True)
                made.append("%s/%s" % (colour, view))
    finally:
        printify.delete_product(prod["id"])
    return made


def lead_times(bp, pp):
    """What Printify's catalog says about time, for one product at one maker:
    {"production_days": 3.6, "ship_within_days": 10, "transit_days": {"standard": [2, 5]}}.
    production = its average BUSINESS days to make it; ship_within = the days it
    allows itself before shipping; transit = business days in the post to a US address."""
    out = {}
    prod = printify.production_days(bp, pp)
    if prod:
        out["production_days"] = prod
    st, v1 = printify.blueprint_shipping(bp, pp)
    ht = (v1 or {}).get("handling_time") or {} if st == 200 and isinstance(v1, dict) else {}
    if ht.get("unit") == "day" and ht.get("value"):
        out["ship_within_days"] = int(ht["value"])
    url = "https://api.printify.com/v2/catalog/blueprints/%s/print_providers/%s/shipping/standard.json" % (bp, pp)
    r = requests.get(url, headers=printify._headers(), timeout=40)
    lo, hi = set(), set()
    if r.status_code == 200:
        for row in r.json().get("data") or []:
            a = row.get("attributes") or {}
            if (a.get("country") or {}).get("code") == "US" and a.get("handlingTime"):
                lo.add(a["handlingTime"].get("from")); hi.add(a["handlingTime"].get("to"))
    lo.discard(None); hi.discard(None)
    if lo and hi:
        out["transit_days"] = {"standard": [min(lo), max(hi)]}
    return out


def save_entry(entry):
    items = json.load(open(CATALOG, encoding="utf-8"))
    for i, it in enumerate(items):
        if it.get("id") == entry["id"]:
            old = (it.get("printify") or {}).get("product_id")
            if old and old != entry["printify"]["product_id"]:
                printify.delete_product(old)          # replace, don't orphan, the previous build
            items[i] = entry
            break
    else:
        items.append(entry)
    save_items(items)


def vendor_text(raw):
    """A vendor description (Printify HTML or Printful text) -> (paragraphs, specs),
    in the vendor's own words. Bullet lines (".:", "•", "-") become specs."""
    import html as _html
    t = raw or ""
    t = re.sub(r"(?i)<\s*br\s*/?>|</\s*(p|div|li|h\d)\s*>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = _html.unescape(t).replace("\r", "")
    t = re.sub(r"(?<=[a-z.])\.:(?=\S)", ".\n.:", t).replace("..\n.:", ".\n.:")   # a bullet glued to the text before it
    paras, specs = [], []
    for line in (l.strip() for l in t.split("\n")):
        if not line:
            continue
        m = re.match(r"^(?:\.:|•|-|\*)\s*(.+)$", line)
        if m:
            specs.append(m.group(1).strip())
        else:
            paras.append(line)
    return paras, specs


def descriptions(only=None):
    """Replace published items' descriptions with the vendor's own. Name the items to
    do: a few others were corrected by hand (ev2 is sold in one size, ap22's name) and
    doing everything would bring the vendor's wrong lines back."""
    import printful
    items = load_items()
    for it in items:
        if not it.get("published") or (only and it["id"] not in only):
            continue
        raw = ""
        if it.get("printify"):
            st, d = printify._req("GET", "/catalog/blueprints/%d.json" % it["printify"]["blueprint_id"])
            raw = (d or {}).get("description", "") if st == 200 else ""
        elif (it.get("printful") or {}).get("product_id"):
            st, d = printful._req("GET", "/products/%s" % it["printful"]["product_id"])
            raw = (((d or {}).get("result") or {}).get("product") or {}).get("description", "") if st == 200 else ""
        for theirs, ours in (SWAG.get(it["id"]) or {}).get("text") or []:
            if theirs not in raw:
                print("%-7s vendor text changed, check: %s" % (it["id"], theirs[:60]))
            raw = raw.replace(theirs, ours)
        paras, specs = vendor_text(raw)
        vname = ""
        if it.get("printify"):
            vname = (SWAG.get(it["id"]) or {}).get("name") or vendor_name((d or {}).get("brand"), (d or {}).get("title"))
        elif (it.get("printful") or {}).get("product_id") and raw:
            pr = ((d or {}).get("result") or {}).get("product") or {}
            # Printful titles read "Unisex Staple T-Shirt | Bella + Canvas 3001"
            parts = [x.strip() for x in (pr.get("title") or "").split("|")]
            vname = vendor_name(parts[1].rsplit(" ", 1)[0] if len(parts) > 1 else "", parts[0])
        if vname:
            it["name"] = vname
        if not (paras or specs):
            print("%-7s no vendor description found - left empty" % it["id"])
        it["desc"] = "\n\n".join(paras)
        it["specs"] = specs
        it["desc_source"] = "printify" if it.get("printify") else ("printful" if it.get("printful") else "")
        print("%-7s %d paragraph(s), %d spec(s)" % (it["id"], len(paras), len(specs)))
    save_items(items)


def main(argv):
    if not config.PRINTIFY_API_KEY:
        sys.exit("PRINTIFY_API_KEY is not set (.env)")
    cmd = argv[0] if argv else "build"
    if cmd == "build":
        only = set(argv[1:])
        for pick in PICKS:
            if only and pick[0] not in only:
                continue
            entry, dropped = build(pick)
            save_entry(entry)
            print("%-7s %-38s $%6.2f  %2d colours  %s%s" % (
                entry["id"], entry["name"], entry["price"], len(entry["colors"]), entry["printify"]["product_id"],
                ("   dropped (logo won't read): " + ", ".join(dropped)) if dropped else ""))
    elif cmd == "edition":
        ed = branding.EDITION
        if ed == "standard":
            sys.exit("Set LOGO_EDITION to the edition to build (e.g. LOGO_EDITION=75th).")
        only = set(argv[1:])
        items = load_items()
        for it in items:
            if it.get("fulfillment") != "printify" or not it.get("published") or (only and it["id"] not in only):
                continue
            old = ((it.get("editions") or {}).get(ed) or {}).get("printify", {}).get("product_id")
            over, dropped, gone = build_edition(it, ed)
            it.setdefault("editions", {})[ed] = over
            save_items(items)                       # after each one: a later failure loses nothing
            if old and old != over["printify"]["product_id"]:
                printify.delete_product(old)        # replace this edition's previous build only
            print("%-7s %-40s %2d colours  %s%s%s" % (
                it["id"], it["name"][:40], len(over["fixed_logo"]), over["printify"]["product_id"],
                ("   NOT in this edition (no logo reads): " + ", ".join(dropped)) if dropped else "",
                ("   sold out at Printify: " + ", ".join(gone)) if gone else ""))
    elif cmd == "scenes":
        only = set(argv[1:])
        for it in load_items():
            if (SWAG.get(it["id"]) or {}).get("scenes") and it.get("published") and (not only or it["id"] in only):
                print("%-7s %s" % (it["id"], ", ".join(scenes(it))))
    elif cmd == "leadtimes":
        items = load_items()
        for it in items:
            py = it.get("printify") or {}
            if it.get("fulfillment") != "printify" or not py.get("blueprint_id"):
                continue
            lead = lead_times(py["blueprint_id"], py["print_provider_id"])
            if not {"production_days", "transit_days"} <= set(lead):
                print("%-7s could NOT read its times from Printify (%s): left as it was" % (it["id"], lead))
                continue
            py["lead"] = lead
            print("%-7s makes in ~%s business days, ships within %s days, %s-%s business days in transit"
                  % (it["id"], lead["production_days"], lead.get("ship_within_days", "?"), *lead["transit_days"]["standard"]))
            time.sleep(0.3)
        save_items(items)
    elif cmd == "descriptions":
        descriptions(set(argv[1:]))
    elif cmd == "retire":
        items = load_items()
        for it in items:
            if it["id"] in RETIRE and it.get("published"):
                it["published"] = False
                print("unpublished", it["id"], it["name"])
        save_items(items)
    elif cmd == "cleanup":
        used = set()
        for it in json.load(open(CATALOG, encoding="utf-8")):
            used.add((it.get("printify") or {}).get("product_id"))
            for over in (it.get("editions") or {}).values():      # every edition's product is in use
                used.add((over.get("printify") or {}).get("product_id"))
        page, doomed = 1, []
        while True:
            st, d = printify.list_products(page)
            d = must(st, d, "list products")
            for p in d.get("data", []):
                if p["id"] not in used and p.get("title", "").startswith(("MMS TEMPLATE", "MMS PROBE", "MMS TEST")):
                    doomed.append((p["id"], p["title"]))
            if page >= d.get("last_page", 1):
                break
            page += 1
        for pid, title in doomed:
            if "--yes" in argv:
                st, _ = printify.delete_product(pid)
                print("deleted", pid, title, st)
            else:
                print("would delete", pid, title)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
