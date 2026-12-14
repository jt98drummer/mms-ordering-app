"""Turns marketing's business-card PDFs into the artwork the app prints and previews.

    python gen_card_art.py          (needs: pip install pymupdf -- a build tool, not used by the app)

Source files, from marketing (assets/cards/source/). Each is 3.75 x 2.25 in: the 3.5 x 2 in
card plus 0.125 in of bleed on every side.
    front.pdf         the front, filled in for a sample person ("John Doe") with their contact QR
    back_south.pdf    IA / NE / Western IL line card
    back_north.pdf    MN / WI / Dakotas line card
    back_both.pdf     both line cards (technicians, and anyone who picks "Both")

The QR codes on the backs are REPLACED with ones that open LINE_CARD_URLS (marketing's
files carry whatever link was current when they were made). Each new QR fills exactly
the printed square of the one it replaces, in the same navy; nothing else on the back changes.

Writes:
    assets/cards/front_blank.png    the front at 600 dpi, bleed included, with the sample
                                    name / title / email / phone and the sample QR taken out
                                    (card_render.py puts each person's own in the same spots)
    assets/cards/back_<kind>.png    each back at 600 dpi, bleed included (what gets printed)
    assets/backs/<kind>.png         the finished back (no bleed) shown on the card page

    assets/cards/front_blank_75th.png   the same front with the 75th-anniversary logo where
                                    the MMS logo is (2027 only; see LOGO EDITIONS below)

For a new design: replace the PDFs, run this, compare the numbers it prints with
card_render.FIELDS / QR_BOX, then run test_cards.py.

LOGO EDITIONS (Jayce 2026-12-14): for 2027 the cards carry the "MMS 75 YEARS" logo; in
2028 they go back. Nothing else on the card changes: the standard logo's exact area is
cleared to the card's white and the designer's anniversary logo (assets/print/
mms75_red_black.png, only scaled) is placed at the same top-left corner, 90% as wide, so
its taller "75 YEARS" line keeps clear of the name below. The backs carry no logo.
"""
import os
import pymupdf, qrcode
from PIL import Image, ImageChops, ImageDraw

import card_render

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "assets", "cards", "source")
OUT = os.path.join(HERE, "assets", "cards")
PREVIEW = os.path.join(HERE, "assets", "backs")

# What the QR codes on the card backs open: the current line cards on the company
# website (Jayce, 2026-12-07). For a new line card, put its link here, run this,
# update LINE_CARDS in test_cards.py, then run test_cards.py.
LINE_CARD_URLS = {
    "south": "https://www.mmsinconline.com/_files/ugd/0d9581_c6d0a4f419d64dd4ab992dc5f377885c.pdf",  # IA / NE / Western IL
    "north": "https://www.mmsinconline.com/_files/ugd/0d9581_2703168fdcbe40d39872285df1ae71ed.pdf",  # MN / WI / Dakotas
}
BACK_QRS = {"south": ["south"], "north": ["north"], "both": ["south", "north"]}   # left to right

SAMPLE = {"name": "John Doe", "title": "Account Manager",
          "email": "jdoe@mmsinconline.com", "phone": "555-123-4567"}
PAGE_PT = (270.0, 162.0)          # 3.75 x 2.25 in


def raster(page):
    pix = page.get_pixmap(dpi=card_render.DPI, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def check_page(page, name):
    w, h = page.rect.width, page.rect.height
    assert (round(w, 2), round(h, 2)) == PAGE_PT, \
        "%s is %.3f x %.3f in; expected 3.75 x 2.25 in (3.5 x 2 card + 0.125 in bleed)" % (name, w / 72, h / 72)


def blank_front():
    doc = pymupdf.open(os.path.join(SRC, "front.pdf"))
    page = doc[0]
    check_page(page, "front.pdf")
    before = raster(page)
    spans = {}
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                spans[s["text"]] = s
    removed = []
    print("Sample text on the front (page points, bleed included):")
    for key, text in SAMPLE.items():
        s = spans.get(text)
        assert s, "front.pdf has no %r: the sample person changed, update SAMPLE" % text
        print("  %-5s x=%.3f baseline=%.3f size=%.3f font=%s colour=#%06x" %
              (key, s["origin"][0], s["origin"][1], s["size"], s["font"], s["color"]))
        r = pymupdf.Rect(s["bbox"]) + (-1, -1, 1, 1)
        page.add_redact_annot(r, fill=False)
        removed.append(r)
    page.apply_redactions(images=0, graphics=0, text=0)          # text only; logo and shapes untouched
    # the sample contact QR: the one vector path inside the QR area
    qr = [d for d in page.get_drawings() if d["rect"].x0 > 150 and d["rect"].y1 < 108]
    assert len(qr) == 1, "expected the sample QR as one path, found %d" % len(qr)
    r = qr[0]["rect"]
    print("  sample QR path %s (card_render.QR_BOX = %s)" % (tuple(round(v, 3) for v in r), card_render.QR_BOX))
    box = pymupdf.Rect(card_render.QR_BOX) + (-1, -1, 1, 1)
    page.add_redact_annot(box, fill=False)
    removed.append(box)
    page.apply_redactions(images=0, graphics=1, text=1)          # only paths fully inside the QR area
    after = raster(page)
    # nothing else on the card changed, and the removed areas are now plain white
    k = card_render.DPI / 72
    mask = Image.new("L", before.size, 255)
    for r in removed:
        mask.paste(0, (int(r.x0 * k) - 2, int(r.y0 * k) - 2, int(r.x1 * k) + 3, int(r.y1 * k) + 3))
    outside = ImageChops.multiply(ImageChops.difference(before, after).convert("L"), mask)
    assert outside.getbbox() is None, "removing the sample text changed something else on the front"
    for r in removed:
        area = after.crop((int(r.x0 * k), int(r.y0 * k), int(r.x1 * k), int(r.y1 * k)))
        assert area.convert("L").getextrema() == (255, 255), "leftover sample ink in %s" % r
    after.save(os.path.join(OUT, "front_blank.png"), optimize=True)
    print("wrote assets/cards/front_blank.png", after.size)


EDITION_LOGOS = {"75th": "mms75_red_black.png"}
EDITION_LOGO_SCALE = 0.90                 # of the standard logo's width (see the docstring)


def logo_box():
    """The MMS logo on marketing's front, in points: its red script and the black
    company line under it (every vector shape above the name that isn't the QR)."""
    page = pymupdf.open(os.path.join(SRC, "front.pdf"))[0]
    rects = [d["rect"] for d in page.get_drawings()
             if len(d["items"]) > 20 and d["rect"].x1 < 150 and d["rect"].y1 < 60]
    assert len(rects) >= 4, "couldn't find the logo on front.pdf"
    return (min(r.x0 for r in rects), min(r.y0 for r in rects), max(r.x1 for r in rects), max(r.y1 for r in rects))


def front_edition(edition):
    """front_blank_<edition>.png: the front with that edition's logo in the logo's place."""
    k = card_render.DPI / 72
    x0, y0, x1, y1 = logo_box()
    img = Image.open(os.path.join(OUT, "front_blank.png")).convert("RGB")
    pad = 1.5                                                  # points of clear white around the old logo
    clear = (int((x0 - pad) * k), int((y0 - pad) * k), int((x1 + pad) * k) + 1, int((y1 + pad) * k) + 1)
    # the frame just outside the logo must be plain white, so clearing the box removes the logo and nothing else
    frame = Image.new("L", img.size, 0)
    ImageDraw.Draw(frame).rectangle([clear[0] - 6, clear[1] - 6, clear[2] + 5, clear[3] + 5], fill=255)
    ImageDraw.Draw(frame).rectangle([clear[0], clear[1], clear[2] - 1, clear[3] - 1], fill=0)
    ring = ImageChops.multiply(ImageChops.invert(img.convert("L")), frame)
    assert ring.getbbox() is None, "the old logo's surroundings are not plain white"
    ImageDraw.Draw(img).rectangle([clear[0], clear[1], clear[2] - 1, clear[3] - 1], fill=(255, 255, 255))
    logo = Image.open(os.path.join(HERE, "assets", "print", EDITION_LOGOS[edition])).convert("RGBA")
    logo = logo.crop(logo.getbbox())                           # the artwork without its transparent margin
    w = round((x1 - x0) * EDITION_LOGO_SCALE * k)
    h = round(w * logo.height / logo.width)
    logo = logo.resize((w, h), Image.LANCZOS)                  # scaled only: same shape, same colours
    at = (round(x0 * k), round(y0 * k))
    name_top = (card_render.FIELDS["name"][1] - card_render.FIELDS["name"][2] * 0.72) * k
    assert at[1] + h < name_top - 6 * k, "the %s logo would crowd the name" % edition
    assert at[0] + w < card_render.TEXT_MAX_X * k, "the %s logo would run into the QR" % edition
    img.paste(logo, at, logo)
    img.save(os.path.join(OUT, "front_blank_%s.png" % edition), optimize=True)
    print("wrote assets/cards/front_blank_%s.png: logo %.1f x %.1f pt at (%.1f, %.1f); the standard logo was %.1f x %.1f pt"
          % (edition, w / k, h / k, x0, y0, x1 - x0, y1 - y0))


def _qr_paths(page):
    """The line-card QR codes on a back: the navy vector paths with hundreds of
    segments (everything else on the back is a handful of shapes and text), left to right."""
    return sorted([d for d in page.get_drawings() if len(d["items"]) > 50], key=lambda d: d["rect"].x0)


def _ink_square(img, rect):
    """Pixel box of the ink inside rect (points, padded): the QR as it is printed."""
    k = card_render.DPI / 72
    box = (int((rect.x0 - 3) * k), int((rect.y0 - 3) * k), int((rect.x1 + 3) * k), int((rect.y1 + 3) * k))
    inner = ImageChops.invert(img.crop(box).convert("L")).point(lambda v: 255 if v > 40 else 0).getbbox()
    return (box[0] + inner[0], box[1] + inner[1], box[0] + inner[2], box[1] + inner[3])


def _draw_qr(img, url, box, colour):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    qr.add_data(url); qr.make(fit=True)
    m = qr.get_matrix()
    n = len(m)
    x0, y0, x1, y1 = box
    sx, sy = (x1 - x0) / n, (y1 - y0) / n
    d = ImageDraw.Draw(img)
    for r, row in enumerate(m):
        for c, on in enumerate(row):
            if on:
                d.rectangle([round(x0 + c * sx), round(y0 + r * sy),
                             round(x0 + (c + 1) * sx) - 1, round(y0 + (r + 1) * sy) - 1], fill=colour)
    return n


def backs():
    for kind in ("south", "north", "both"):
        page = pymupdf.open(os.path.join(SRC, "back_%s.pdf" % kind))[0]
        check_page(page, "back_%s.pdf" % kind)
        img = raster(page)
        paths = _qr_paths(page)
        assert len(paths) == len(BACK_QRS[kind]),             "back_%s.pdf: expected %d QR code(s), found %d" % (kind, len(BACK_QRS[kind]), len(paths))
        for d, region in zip(paths, BACK_QRS[kind]):
            # The ink square is ALL the ink within 3 pt of the QR, so the QR stands
            # alone on white: blanking that square removes the old code and nothing else.
            sq = _ink_square(img, d["rect"])
            w, h = sq[2] - sq[0], sq[3] - sq[1]
            assert abs(w - h) <= 2, "back_%s.pdf: QR at %s is not square (%d x %d px)" % (kind, d["rect"], w, h)
            assert img.getpixel((sq[0] - 4, sq[1] - 4)) == (255, 255, 255), "back_%s: QR is not on white" % kind
            colour = tuple(round(v * 255) for v in (d.get("color") or d.get("fill")))
            ImageDraw.Draw(img).rectangle([sq[0], sq[1], sq[2] - 1, sq[3] - 1], fill=(255, 255, 255))
            n = _draw_qr(img, LINE_CARD_URLS[region], sq, colour)
            print("  back_%s: %s QR -> %s (%d modules, %.2f in square)"
                  % (kind, region, LINE_CARD_URLS[region], n, w / card_render.DPI))
        img.save(os.path.join(OUT, "back_%s.png" % kind), optimize=True)
        card_render.preview(card_render.trim(img)).save(os.path.join(PREVIEW, "%s.png" % kind), optimize=True)
        print("wrote assets/cards/back_%s.png %s and assets/backs/%s.png" % (kind, img.size, kind))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    blank_front()
    for _ed in EDITION_LOGOS:
        front_edition(_ed)
    backs()
