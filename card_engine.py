"""
Builds the print-ready business-card PDF Gelato prints: 2 pages, front + back,
each 3.5 x 2 in finished size + 4 mm bleed on every side.

The artwork (card_render.py) is marketing's design at 600 dpi with 0.125 in
(3.2 mm) of its own bleed. Gelato's card file takes 4 mm, so the last 0.8 mm is
filled by extending the artwork's own edge colours outward. The finished card
sits exactly inside the trim line, so after Gelato cuts the bleed off, what's
left is the preview on the card page, pixel for pixel (test_cards.py checks it).
"""
from PIL import Image
from reportlab.lib.units import inch, mm
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
import card_render

TRIM_W, TRIM_H = 3.5 * inch, 2.0 * inch          # 88.9 x 50.8 mm, Gelato's card size
BLEED = 4 * mm
PAGE_W, PAGE_H = TRIM_W + 2 * BLEED, TRIM_H + 2 * BLEED

DPI = card_render.DPI
TRIM_PX = card_render.TRIM_PX
BLEED_PX = int(round(4 / 25.4 * DPI))            # 94 px: where the trim line starts (left / top)
PAGE_PX = (int(round(PAGE_W / 72 * DPI)), int(round(PAGE_H / 72 * DPI)))   # 2289 x 1389: exactly 600 dpi


def pick_back(emp):
    """Which back the card gets: 'both' for technicians or the both-territory
    card, else the territory's own line card (the card page's backKind() agrees)."""
    t = (emp.get("territory") or "").lower()
    if (emp.get("role") or "").lower() == "technician" or t == "both":
        return "both"
    return "north" if t == "north" else "south"


def extend_edges(img, left, top, right, bottom):
    """Grow img by the given pixels, filling the new margin with its outermost pixels."""
    img = img.convert("RGB")
    w, h = img.size
    out = Image.new("RGB", (w + left + right, h + top + bottom))
    out.paste(img, (left, top))
    if left:   out.paste(img.crop((0, 0, 1, h)).resize((left, h)), (0, top))
    if right:  out.paste(img.crop((w - 1, 0, w, h)).resize((right, h)), (left + w, top))
    full_w = w + left + right
    if top:    out.paste(out.crop((0, top, full_w, top + 1)).resize((full_w, top)), (0, 0))
    if bottom: out.paste(out.crop((0, top + h - 1, full_w, top + h)).resize((full_w, bottom)), (0, top + h))
    return out


def to_page(art):
    """Artwork with marketing's 0.125 in bleed -> Gelato page with 4 mm bleed."""
    b = card_render.ART_BLEED_PX
    assert art.size == (TRIM_PX[0] + 2 * b, TRIM_PX[1] + 2 * b), "card artwork is %s" % (art.size,)
    left = top = BLEED_PX - b
    right = PAGE_PX[0] - TRIM_PX[0] - BLEED_PX - b            # 4 mm is 94.5 px, so right/bottom get 95
    bottom = PAGE_PX[1] - TRIM_PX[1] - BLEED_PX - b
    return extend_edges(art, left, top, right, bottom)


def generate_card_pdf(emp, out_path):
    c = canvas.Canvas(out_path, pagesize=(PAGE_W, PAGE_H))
    c.drawImage(ImageReader(to_page(card_render.render_front_art(emp))), 0, 0, width=PAGE_W, height=PAGE_H)
    c.showPage()
    c.drawImage(ImageReader(to_page(card_render.back_art(pick_back(emp)))), 0, 0, width=PAGE_W, height=PAGE_H)
    c.showPage()
    c.save()
    return out_path
