"""
MMS brand logo variants + which ones suit which garment color.

Four print-ready logos (from the MMS Brand Guide, transparent PNGs in
assets/print/, vectors in assets/print/vector/):
  red_black  Red MMS + black text   -> light garments
  red_white  Red MMS + white text   -> dark garments (keep the red script)
  white      All-white MMS          -> dark garments / one-colour print
  icon_red   Red MMS icon, no text  -> small spots; light or non-red darks

The store lets the shopper pick a logo from the set that suits the garment
colour; the choice flows through checkout to fulfillment (print file +
embroidery thread colours) so the item ships exactly as previewed.

LOGO EDITIONS (Jayce 2026-12-14): for 2027 every product carries the "MMS 75
YEARS" anniversary logo; in 2028 the store goes back to the logos above. The
anniversary set is the three files the designer supplied, used byte-for-byte:
  mms75_red_black  Red MMS + black "75 YEARS"  -> light garments
  mms75_white      All white                   -> dark garments
  mms75_red        All red                     -> light garments, one-colour look
There is NO red + white anniversary file, so dark garments get the all-white one.
EDITION says which set the store sells; for_edition() gives a catalog item as it
is sold in that set (its own previews, print positions and Printify product).
"""
import datetime
import config

# key -> file (in assets/print), display label, embroidery thread palette
LOGOS = {
    "red_black": {"file": "mms_red_black.png", "label": "Red MMS + black text",  "threads": ["#C8102E", "#000000"]},
    "red_white": {"file": "mms_red_white.png", "label": "Red MMS + white text",  "threads": ["#C8102E", "#FFFFFF"]},
    "white":     {"file": "mms_white.png",     "label": "All-white MMS",          "threads": ["#FFFFFF"]},
    "icon_red":  {"file": "mms_icon_red.png",  "label": "Red MMS icon (no text)", "threads": ["#C8102E"]},
    # The script-only mark in white thread (Jayce 2026-12-01): the brand guide's approved
    # white MMS, without the tagline that can't be stitched. Embroidery on Printify only.
    "icon_white": {"file": "mms_icon_white.png", "label": "White MMS icon (no text)", "threads": ["#FFFFFF"]},
    # 75th-anniversary edition (2027): the designer's files, unchanged.
    "mms75_red_black": {"file": "mms75_red_black.png", "label": "MMS 75 Years, red + black", "threads": ["#C8102E", "#000000"]},
    "mms75_white":     {"file": "mms75_white.png",     "label": "MMS 75 Years, all white",   "threads": ["#FFFFFF"]},
    "mms75_red":       {"file": "mms75_red.png",       "label": "MMS 75 Years, all red",     "threads": ["#C8102E"]},
}
# Which logos each edition sells. A logo key belongs to exactly one edition, so a
# preview file (<item>__<colour>__<logo>) can never be mistaken for the other set's.
EDITIONS = {
    "standard": ["red_black", "red_white", "white", "icon_red", "icon_white"],
    "75th":     ["mms75_red_black", "mms75_white", "mms75_red"],
}
# Width / height of each edition's print files (every file in a set is the same
# size). Print boxes are sized from this, so the box matches the artwork exactly.
ASPECTS = {"standard": 4555.0 / 1482.0, "75th": 3000.0 / 1122.0}


def pick_edition(today=None):
    """The edition in force: config.LOGO_EDITION, or by date when it is "auto"."""
    e = (config.LOGO_EDITION or "auto").strip().lower()
    if e in EDITIONS:
        return e
    try:
        until = datetime.date.fromisoformat(config.LOGO_EDITION_UNTIL)
    except (TypeError, ValueError):
        until = datetime.date(2027, 12, 31)
    return "75th" if (today or datetime.date.today()) <= until else "standard"


EDITION = pick_edition()          # decided when the app starts


def edition_of(key):
    return next((e for e, keys in EDITIONS.items() if key in keys), "standard")


def aspect(key=None):
    """Width / height of a logo's print file (of the edition in force when no key)."""
    return ASPECTS[edition_of(key) if key else EDITION]


def for_edition(item, ed=None):
    """A catalog item as it is sold in a logo edition. The item itself is the
    standard edition; `editions[<name>]` holds what differs (print positions, the
    Printify product that carries that logo, logo per colour, colours). An item
    that was never built for the edition is NOT sold in it: showing or ordering it
    would mean a preview or a print with the other edition's logo."""
    ed = ed or EDITION
    out = {k: v for k, v in (item or {}).items() if k != "editions"}
    if ed == "standard":
        return out
    over = ((item or {}).get("editions") or {}).get(ed)
    if not over:
        if out.get("fulfillment") in ("printful", "printify"):
            out["published"] = False
        return out
    for k, v in over.items():
        if k in ("printful", "printify") and isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = dict(out[k], **v)
        else:
            out[k] = v
    return out
# Logos used ONLY as a Printify item's fixed per-colour logo, never offered by the
# generic picker (Printful items have no pre-rendered mockups for them).
FIXED_ONLY = {"icon_white"}

# The ink colours each logo actually puts on the garment. A logo is only
# offered when EVERY one of its inks contrasts the garment colour — that's why
# the all-white mark is hidden on white, and the black wordmark on navy.
LOGO_INKS = {
    "red_black": ["#C8102E", "#000000"],
    "red_white": ["#C8102E", "#FFFFFF"],
    "white":     ["#FFFFFF"],
    "icon_red":  ["#C8102E"],
    "icon_white": ["#FFFFFF"],
    "mms75_red_black": ["#C8102E", "#000000"],
    "mms75_white":     ["#FFFFFF"],
    "mms75_red":       ["#C8102E"],
}
# Minimum contrast ratio between an ink and the garment. Lower than the WCAG
# 3:1 text rule on purpose: these are large, bold embroidered/printed marks on
# fabric, not small screen text. 2.0 keeps red-on-navy (2.43) — which reads
# well in the real mockups — while dropping white-on-heather-grey (1.84).
MIN_CONTRAST = 2.0
# A logo that needs MORE than MIN_CONTRAST. The all-red anniversary logo sets its
# thin "75 YEARS" lettering in red too: bold red script reads on navy (2.43), thin
# red lettering does not, so it is only offered where red is clearly legible.
LOGO_MIN = {"mms75_red": 3.0}
# Tie-break order when several logos contrast equally well.
_PREFERENCE = ["white", "red_black", "red_white", "icon_red", "icon_white",
               "mms75_red_black", "mms75_white", "mms75_red"]


def min_contrast(key):
    return LOGO_MIN.get(key, MIN_CONTRAST)

# display colour -> hex chip (for the storefront swatch preview)
COLOR_HEX = {
    "Navy": "#1c2a46", "Black": "#222428", "Grey": "#969ea7", "Gray": "#969ea7",
    "White": "#f4f6f8", "Red": "#c8102e", "Charcoal": "#42484d",
    "Heather Grey": "#b9c0c7", "Heather Charcoal": "#3f4247",
    "Natural": "#d8caaa", "Stone": "#d9d2c2", "Stainless": "#c6ced4",
    "Silver": "#c6ced4", "Navy/Silver": "#1c2a46", "Cool Heather": "#b9c0c7",
    "Steel Grey": "#8a9299", "Sport Grey": "#b9c0c7", "Athletic Heather": "#c7ccd1",
    "Safety Yellow": "#d3db28", "Safety Orange": "#f07616", "Loden": "#4b5320",
}

_RED = {"red"}
_LIGHT = {"white", "grey", "gray", "natural", "stone", "stainless", "silver",
          "safety yellow", "heather grey", "cool heather", "steel grey",
          "sport grey", "athletic heather", "birch", "tan", "sand", "cream"}
_LIGHT_WORDS = ("white", "grey", "gray", "natural", "stone", "silver",
                "birch", "tan", "sand", "cream", "stainless")


def tone(color):
    c = (color or "").strip().lower()
    if c in _RED:
        return "red"
    if c in _LIGHT:
        return "light"
    if any(w in c for w in _LIGHT_WORDS):   # e.g. "heather grey", "steel grey"
        return "light"
    return "dark"                            # navy/black/charcoal/forest/loden/orange...


def _srgb_lum(hex_color):
    """WCAG relative luminance of a hex colour."""
    h = hex_color.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = out
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a, b):
    la, lb = _srgb_lum(a), _srgb_lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def logo_contrast(color, key, hexcode=None):
    """Weakest contrast between this logo's inks and the garment colour."""
    bg = hexcode or color_hex(color)
    return min(contrast_ratio(bg, ink) for ink in LOGO_INKS[key])


def logo_options(color, hexcode=None):
    """Every logo that genuinely contrasts this garment, strongest first.

    ALWAYS pass the product's real colour hex when you have it: the same
    display name is a different physical colour per product ("Grey" is
    #5c5e5d on the UA polo but #cececc on the Bella tee), so deciding from
    the display name alone would offer a white logo on a near-white garment.
    """
    scored = [(logo_contrast(color, k, hexcode), -_PREFERENCE.index(k), k)
              for k in EDITIONS[EDITION] if k not in FIXED_ONLY]
    ok = [t for t in scored if t[0] >= min_contrast(t[2])]
    if not ok:                                  # never leave an item unbrandable
        ok = [max(scored)]
    return [k for _c, _p, k in sorted(ok, reverse=True)]


def default_logo(color, hexcode=None):
    return logo_options(color, hexcode)[0]


def valid_logo(color, key, hexcode=None):
    """The shopper's pick if it's allowed for this colour, else the default.
    Pass the product's real hex so this agrees with what the storefront showed."""
    opts = logo_options(color, hexcode)
    return key if key in opts else opts[0]


def item_hex(item, color):
    """Real garment hex for a catalog item + display colour (falls back to the
    generic display-name map for non-Printful items)."""
    return ((item or {}).get("color_hex") or {}).get(color) or color_hex(color)


def item_print_hex(item, color):
    """What the logo is actually printed ON for this item + colour: the catalog's
    `logo_on` when that isn't the colour's own shade (a "Navy" mug is white outside,
    with a navy inside and handle), else the item's real shade."""
    return ((item or {}).get("logo_on") or {}).get(color) or item_hex(item, color)


def item_logo_options(item, color):
    """Logos a shopper may pick for this item + colour. A Printify item carries
    ONE logo per colour baked into its product (catalog `fixed_logo`), so that is
    the only option: the order prints exactly that design."""
    fixed = ((item or {}).get("fixed_logo") or {}).get(color)
    if fixed:
        return [fixed]
    return logo_options(color, item_hex(item, color))


def item_valid_logo(item, color, key):
    """The logo this item + colour is really made with: the shopper's pick when the
    colour offers it, else the default. A Printify item's colour has ONE logo baked
    into its product (`fixed_logo`), so that is always the answer for it, whatever
    was asked for (it used to answer from the generic list, so an order line could
    name a logo the product doesn't carry, and its email picture fell back to the
    item's first colour)."""
    fixed = ((item or {}).get("fixed_logo") or {}).get(color)
    if fixed:
        return fixed
    return valid_logo(color, key, item_hex(item, color))


def label(key):
    return LOGOS.get(key, LOGOS["white"])["label"]


def threads(key):
    """Brand-accurate thread colours (used for display / vendor POs)."""
    return LOGOS.get(key, LOGOS["white"])["threads"]


# Printful embroidery accepts ONLY this fixed thread palette (same list on every
# embroidery product — verified via the catalog `options`). Our brand red
# #C8102E is NOT orderable, so brand colours are snapped to the nearest thread.
PRINTFUL_THREADS = ["#FFFFFF", "#000000", "#96A1A8", "#A67843", "#FFCC00",
                    "#E25C27", "#CC3366", "#CC3333", "#660000", "#333366",
                    "#005397", "#3399FF", "#6B5294", "#01784E", "#7BA35A"]


def _rgb(h):
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def snap_thread(hex_color):
    """Nearest orderable Printful thread to a brand colour (#C8102E -> #CC3333)."""
    r, g, b = _rgb(hex_color)
    return min(PRINTFUL_THREADS,
               key=lambda t: sum((a - c) ** 2 for a, c in zip(_rgb(t), (r, g, b))))


def printful_threads(key):
    """Thread colours for a Printful ORDER — snapped to their allowed palette,
    de-duplicated, order preserved. Sending an unlisted hex is a hard 400."""
    out = []
    for c in threads(key):
        s = snap_thread(c)
        if s not in out:
            out.append(s)
    return out


def logo_path_rot(key):
    """Vertical (90°-rotated) print file — for cylinders like bottles/tumblers,
    where a horizontal logo wraps off the visible face. Generated into
    assets/print/rot/ by gen_products.py rotate."""
    return "/asset/print/rot/" + LOGOS.get(key, LOGOS["white"])["file"]


def item_logo_path(item, key):
    """Print-file path for THIS item — rotated when the product asks for a
    vertical logo (catalog `printful.logo_rotate`)."""
    if (item or {}).get("printful", {}).get("logo_rotate"):
        return logo_path_rot(key)
    return logo_path(key)


def item_logo_url(item, key):
    """Absolute URL of the print file for this item (Printful/Gelato fetch it)."""
    return config.PUBLIC_BASE_URL + item_logo_path(item, key)


def logo_path(key):
    """Site-relative path (works on any host) — use in templates."""
    return "/asset/print/" + LOGOS.get(key, LOGOS["white"])["file"]


def logo_url(key):
    """Absolute public URL — use for Printful/Gelato (their servers fetch it)."""
    return config.PUBLIC_BASE_URL + logo_path(key)


def color_hex(color):
    return COLOR_HEX.get(color, "#8a9299")


def client_logos():
    """Compact map for the frontend: key -> {label, path}."""
    return {k: {"label": v["label"], "path": logo_path(k)} for k, v in LOGOS.items()}


# ---------------- colour families (the storefront's colour filter) ----------------
# Vendors name colours freely ("Night Navy", "Dress Blue Navy", "True Navy Heather"),
# so shoppers filter by family instead. The NAME decides first (for a two-tone
# "Red/Light Stone" the part before "/" is the garment body); the hex is the fallback.
FAMILIES = [  # key, label, swatch
    ("black", "Black", "#1d1f22"), ("navy", "Navy", "#1f2a44"), ("blue", "Blue", "#2f6db5"),
    ("grey", "Grey", "#8c949c"), ("white", "White & light", "#f2f0ea"), ("green", "Green", "#3f6b43"),
    ("red", "Red & maroon", "#a3192f"), ("brown", "Brown & tan", "#9a6a3a"),
    ("purple", "Purple & pink", "#9b5fa8"), ("orange", "Orange & yellow", "#e8a317"),
]
_FAMILY_WORDS = [  # checked in this order: "Light Blue" is blue, "Light Grey" is grey
    ("navy", ("navy", "midnight", "night sky", "oxford blue")),
    ("black", ("black", "jet", "onyx")),
    ("blue", ("blue", "royal", "cobalt", "aqua", "cyan", "harbor", "lake", "ultramarine", "parisian")),
    ("green", ("green", "sage", "olive", "forest", "loden", "tundra", "seafoam", "teal", "mint", "army",
               "lieutenant")),
    ("red", ("red", "maroon", "burgundy", "crimson", "cardinal", "sienna", "terracotta", "brick")),
    ("purple", ("purple", "pink", "lavender", "violet", "plum", "amethyst", "berry", "rose")),
    ("brown", ("brown", "tan", "duck", "khaki", "sand", "coyote", "wheat", "camel", "copper")),
    ("orange", ("orange", "yellow", "gold", "safety")),
    ("grey", ("grey", "gray", "charcoal", "heather", "graphite", "steel", "silver", "gravel", "smoke", "iron",
              "anchor", "battleship", "concrete", "metal", "shadow", "castlerock")),
    ("white", ("white", "bone", "stone", "natural", "cream", "oat", "ivory")),
]


def colour_family(name, hexcode=None):
    body = (name or "").lower().split("/")[0].strip()
    for fam, words in _FAMILY_WORDS:
        if any(w in body for w in words):
            return fam
    h = (hexcode or "").lstrip("#")
    if len(h) != 6:
        return "grey"
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    mx, mn = max(r, g, b), min(r, g, b)
    light, sat = (mx + mn) / 2, (mx - mn)
    if light < 0.14:
        return "black"
    if sat < 0.12:
        return "white" if light > 0.8 else "grey"
    hue = 0.0
    if mx == r:
        hue = ((g - b) / sat) % 6
    elif mx == g:
        hue = (b - r) / sat + 2
    else:
        hue = (r - g) / sat + 4
    hue *= 60
    if hue < 15 or hue >= 340:
        return "red"
    if hue < 45:
        return "brown" if light < 0.5 else "orange"
    if hue < 70:
        return "orange"
    if hue < 170:
        return "green"
    if hue < 255:
        return "navy" if light < 0.3 else "blue"
    return "purple"
