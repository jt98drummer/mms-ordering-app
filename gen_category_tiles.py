"""Build one designed tile per swag-store category, in the same style as the
hub's front-page tiles (gen_swag_tile.py): MMS navy, a coloured glow, the red
MMS mark, the category name in gold, and REAL product mockups from that
category cut out and arranged over it.

    python gen_category_tiles.py [slug ...]   -> assets/tiles/cat_<slug>.jpg (all, or just these)

Re-run after the catalog or its product photos change.
"""
import os, sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

APP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP)
os.environ.setdefault("MAIL_MODE", "off")
import app                                             # noqa: E402  (catalog + store categories)
from gen_swag_tile import vgrad, brand_logo, cutout, place, FB, GOLD, W, H, TILES   # noqa: E402

# glow colour per category, so neighbouring tiles don't look identical
ACCENT = {"polos": (200, 16, 46), "long-sleeve-shirts": (214, 170, 20), "outerwear": (36, 140, 120),
          "sweatshirts": (200, 16, 46), "tees": (52, 104, 196), "hats": (214, 170, 20),
          "drinkware": (36, 140, 120), "office": (52, 104, 196), "giveaways": (200, 16, 46)}
# where the products sit: (centre x, centre y, height, rotation) for 1, 2 or 3 products
SPOTS = {1: [(720, 255, 380, -3)],
         2: [(650, 262, 370, -3), (872, 250, 300, 4)],
         3: [(625, 262, 350, -3), (828, 178, 225, 4), (884, 345, 225, -2)]}
# Flat or see-through goods (stickers, magnets, glassware, a mouse pad) can't be lifted
# off their studio backdrop cleanly, so these categories show framed product cards.
CARD_STYLE = {"drinkware", "office", "giveaways"}
CARDS = {1: [(720, 250, 300, -4)],
         2: [(640, 260, 270, -5), (850, 238, 250, 5)],
         3: [(590, 270, 240, -6), (770, 220, 230, 3), (918, 300, 210, -4)]}
SKIP_FOR_TILE = {"ev19", "ev8"}       # can glass, mouse pad: they don't read at tile size
# Items to feature on a tile, when the category's usual preview items are mostly white
TILE_PICKS = {"giveaways": ["ev10", "ev13", "ev12"], "drinkware": ["ev20", "ev4", "ev22"]}


def place_card(base, path, cx, cy, size, angle):
    """The product photo on a white rounded card with a soft shadow."""
    from PIL import ImageOps
    ph = Image.open(path).convert("RGB")
    ph = ImageOps.contain(ph, (size - 24, size - 24))
    card = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    card.paste(ph, ((size - ph.width) // 2, (size - ph.height) // 2))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=22, fill=255)
    card.putalpha(mask)
    card = card.rotate(angle, expand=True, resample=Image.BICUBIC)
    x, y = int(cx - card.width / 2), int(cy - card.height / 2)
    sh = Image.new("RGBA", card.size, (0, 0, 0, 0)); sh.putalpha(card.split()[3].point(lambda p: 130 if p > 8 else 0))
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(12)), (x + 8, y + 14))
    base.alpha_composite(card, (x, y))


def image_path(url):
    return os.path.join(APP, url.lstrip("/").replace("asset/", "assets/", 1))


def pick_images(items):
    """One photo per item, each in a different colour family where possible, and
    never white (a white garment can't be lifted off a white studio backdrop)."""
    used, out = set(), []
    for it in items:
        cols = [c for c in it.get("colors") or [None] if c is None or it.get("color_family", {}).get(c) != "white"]
        cols.sort(key=lambda c: (it.get("color_family", {}).get(c) in used, (it.get("colors") or [None]).index(c)))
        chosen = None
        for c in cols:
            iv = (it.get("img_variants") or {}).get(c) or {}
            lk = (it.get("logo_default") or {}).get(c)
            url = iv.get(lk) or next(iter(iv.values()), None)
            if url and os.path.exists(image_path(url)):
                chosen = url
                used.add(it.get("color_family", {}).get(c))
                break
        chosen = chosen or it.get("image")
        if chosen and os.path.exists(image_path(chosen)):
            out.append(chosen)
    return out


def title_lines(d, text, maxw):
    """Fit the category name in the left column: one line if it fits at a good
    size, otherwise two lines."""
    words = text.upper().split()
    for size in range(40, 33, -1):
        f = ImageFont.truetype(FB, size)
        if d.textlength(" ".join(words), font=f) <= maxw:
            return [" ".join(words)], f
    for size in range(40, 18, -1):
        f = ImageFont.truetype(FB, size)
        for cut in range(1, len(words)):
            a, b = " ".join(words[:cut]), " ".join(words[cut:])
            if d.textlength(a, font=f) <= maxw and d.textlength(b, font=f) <= maxw:
                return [a, b], f
    return [" ".join(words)], ImageFont.truetype(FB, 18)


def build(cat, items):
    base = vgrad((W, H), (36, 54, 70), (18, 28, 38)).convert("RGBA")
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([W - 500, -160, W + 150, 330], fill=ACCENT.get(cat["slug"], (200, 16, 46)) + (78,))
    base.alpha_composite(glow.filter(ImageFilter.GaussianBlur(80)))

    lg = brand_logo()
    lw = 230
    lg = lg.resize((lw, max(1, int(lg.height * lw / lg.width))), Image.LANCZOS)
    d = ImageDraw.Draw(base)
    lines, fnt = title_lines(d, cat["title"], 330)
    lh = int(fnt.size * 1.2)
    top = int((H - (lg.height + 22 + lh * len(lines))) / 2)
    base.alpha_composite(lg, (44, top))
    for n, line in enumerate(lines):
        d.text((46, top + lg.height + 22 + n * lh), line, font=fnt, fill=GOLD)

    photos = pick_images([it for it in items if it["id"] not in SKIP_FOR_TILE])[:3]
    if cat["slug"] in CARD_STYLE:
        for url, (cx, cy, sz, ang) in zip(photos, CARDS[max(1, len(photos))]):
            place_card(base, image_path(url), cx, cy, sz, ang)
    else:
        for url, (cx, cy, th, ang) in zip(photos, SPOTS[max(1, len(photos))]):
            place(base, cutout(image_path(url)), cx, cy, th, ang)
    dest = os.path.join(TILES, "cat_%s.jpg" % cat["slug"])
    base.convert("RGB").save(dest, "JPEG", quality=90)
    return dest, len(photos)


def main(only=()):
    pub = app._published()
    for cat in app._store_cats():
        slug = cat["slug"]
        if only and slug not in only:
            continue
        _s, _t, _g, cats, _b, prefer = next(c for c in app.STORE_CATS if c[0] == slug)
        items = [s for s in pub if s.get("category") in cats]
        prefer = TILE_PICKS.get(slug, prefer)
        items.sort(key=lambda s: (prefer.index(s["id"]) if s["id"] in prefer else 99))
        dest, n = build(cat, items)
        print("%-20s %d photos -> %s" % (slug, n, os.path.relpath(dest, APP)))


if __name__ == "__main__":
    main(sys.argv[1:])
