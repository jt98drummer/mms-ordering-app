"""
Renders the business-card FRONT: each person's name, title, email, phone and
contact QR on marketing's official card design (assets/cards/front_blank.png,
made from assets/cards/source/front.pdf by gen_card_art.py).

Everything is drawn once, at print resolution, on the full card INCLUDING its
0.125 in bleed. The preview on the card page and the print file are both cut
from that one image, so the card that's printed is the card that was previewed.

All positions below are in points (1/72 in) on marketing's 3.75 x 2.25 in page
(the 3.5 x 2 in card plus bleed), copied from the designer's front.pdf: font,
size, weight, colour and baseline of each line, and the QR's exact square.
"""
import os, io, qrcode
from PIL import Image, ImageDraw, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE, "assets")
CARDS = os.path.join(ASSETS, "cards")
BLANK = os.path.join(CARDS, "front_blank.png")


def blank_path(edition=None):
    """The front design for a logo edition: marketing's design as it is (standard),
    or the same design with that edition's logo in the logo's place
    (front_blank_<edition>.png, made by gen_card_art.py)."""
    if edition is None:
        import branding
        edition = branding.EDITION
    p = os.path.join(CARDS, "front_blank_%s.png" % edition)
    return p if edition != "standard" and os.path.exists(p) else BLANK
FONT = os.path.join(ASSETS, "fonts", "Raleway-Variable.ttf")   # Raleway (SIL Open Font License)

DPI = 600                                   # artwork resolution
PT = DPI / 72.0                             # pixels per point
ART_BLEED_PX = int(round(0.125 * DPI))      # bleed in marketing's files: 0.125 in = 75 px
TRIM_PX = (int(round(3.5 * DPI)), int(round(2.0 * DPI)))       # the finished card: 2100 x 1200
PREVIEW_W = 1050                            # width of the preview images (the card page shows ~460 px)

NAVY = (30, 45, 59)                         # #1e2d3b, the design's text and QR colour

# field: (x, baseline, font size, weight)  -- weight 800 = ExtraBold, 600 = SemiBold
FIELDS = {
    "name":  (21.0, 74.25, 15.0, 800),
    "title": (21.0, 87.75, 8.625, 600),
    "email": (21.0, 104.25, 7.875, 600),
    "phone": (21.0, 116.25, 7.875, 600),
}
QR_BOX = (168.0, 24.75, 249.0, 105.75)      # left, top, right, bottom: the contact QR's square
TEXT_MAX_X = 158.0                          # a long name/email shrinks to end here, clear of the QR
COMPANY_URL = "www.mmsinconline.com"

_blank = None
_fonts = {}


def _load(size_pt, weight):
    f = ImageFont.truetype(FONT, size_pt * PT, layout_engine=ImageFont.Layout.BASIC)
    f.set_variation_by_axes([weight])
    return f


def fitted_font(text, size_pt, weight, x_pt):
    """The field's font, made smaller only if the text would otherwise run into the QR."""
    if (size_pt, weight) not in _fonts:
        _fonts[(size_pt, weight)] = _load(size_pt, weight)
    f = _fonts[(size_pt, weight)]
    room = (TEXT_MAX_X - x_pt) * PT
    width = f.getlength(text)
    s = size_pt * room / width if width > room else size_pt
    while width > room and s > 2:
        f = _load(s, weight)
        width = f.getlength(text)
        s -= 0.05
    return f


def vcard(emp):
    first, last = (emp.get("name", "").split(" ", 1) + [""])[:2]
    return ("BEGIN:VCARD\nVERSION:3.0\n"
            f"N:{last};{first}\nFN:{emp.get('name','')}\n"
            "ORG:Miller Mechanical Specialties Inc.\n"
            f"TITLE:{emp.get('title','')}\n"
            f"EMAIL;TYPE=WORK:{emp.get('email','')}\n"
            f"TEL;TYPE=WORK,VOICE:{emp.get('phone','')}\n"
            f"URL:https://{COMPANY_URL}\nEND:VCARD\n")


def _draw_qr(img, emp):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    qr.add_data(vcard(emp)); qr.make(fit=True)
    m = qr.get_matrix()
    n = len(m)
    x0, y0, x1, y1 = (v * PT for v in QR_BOX)
    step = (x1 - x0) / n
    d = ImageDraw.Draw(img)
    for r, row in enumerate(m):
        for c, on in enumerate(row):
            if on:
                d.rectangle([round(x0 + c * step), round(y0 + r * step),
                             round(x0 + (c + 1) * step) - 1, round(y0 + (r + 1) * step) - 1], fill=NAVY)


def render_front_art(emp):
    """The personalized front at 600 dpi, bleed included (2250 x 1350): what gets printed."""
    global _blank
    if _blank is None:
        _blank = Image.open(blank_path()).convert("RGB")
    img = _blank.copy()
    d = ImageDraw.Draw(img)
    for key in ("name", "title", "email", "phone"):
        text = (emp.get(key, "") or "").strip()
        if not text:
            continue
        x, baseline, size, weight = FIELDS[key]
        d.text((x * PT, baseline * PT), text, font=fitted_font(text, size, weight, x),
               fill=NAVY, anchor="ls")
    _draw_qr(img, emp)
    return img


def trim(art):
    """Cut away the bleed: what's left is the finished card."""
    b = ART_BLEED_PX
    return art.crop((b, b, art.width - b, art.height - b))


def preview(card, width=PREVIEW_W):
    return card.resize((width, round(width * card.height / card.width)), Image.LANCZOS)


def back_art(kind):
    """A back at 600 dpi, bleed included: 'south', 'north' or 'both'."""
    return Image.open(os.path.join(CARDS, "back_%s.png" % kind)).convert("RGB")


def render_front(emp, width=None):
    """The finished front (no bleed), as the card page shows it. Full 600 dpi if no width."""
    card = trim(render_front_art(emp))
    return preview(card, width) if width else card


def front_png_bytes(emp, width=PREVIEW_W):
    img = render_front(emp, width=width)
    buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
    return buf.getvalue()
