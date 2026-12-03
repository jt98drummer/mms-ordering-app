"""Turns marketing's business-card PDFs into the artwork the app prints and previews.

    python gen_card_art.py          (needs: pip install pymupdf -- a build tool, not used by the app)

Source files, from marketing (assets/cards/source/). Each is 3.75 x 2.25 in: the 3.5 x 2 in
card plus 0.125 in of bleed on every side.
    front.pdf         the front, filled in for a sample person ("John Doe") with their contact QR
    back_south.pdf    IA / NE / Western IL line card
    back_north.pdf    MN / WI / Dakotas line card
    back_both.pdf     both line cards (technicians, and anyone who picks "Both")

Writes:
    assets/cards/front_blank.png    the front at 600 dpi, bleed included, with the sample
                                    name / title / email / phone and the sample QR taken out
                                    (card_render.py puts each person's own in the same spots)
    assets/cards/back_<kind>.png    each back at 600 dpi, bleed included (what gets printed)
    assets/backs/<kind>.png         the finished back (no bleed) shown on the card page

For a new design: replace the PDFs, run this, compare the numbers it prints with
card_render.FIELDS / QR_BOX, then run test_cards.py.
"""
import os
import pymupdf
from PIL import Image, ImageChops

import card_render

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "assets", "cards", "source")
OUT = os.path.join(HERE, "assets", "cards")
PREVIEW = os.path.join(HERE, "assets", "backs")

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


def backs():
    for kind in ("south", "north", "both"):
        page = pymupdf.open(os.path.join(SRC, "back_%s.pdf" % kind))[0]
        check_page(page, "back_%s.pdf" % kind)
        img = raster(page)
        img.save(os.path.join(OUT, "back_%s.png" % kind), optimize=True)
        card_render.preview(card_render.trim(img)).save(os.path.join(PREVIEW, "%s.png" % kind), optimize=True)
        print("wrote assets/cards/back_%s.png %s and assets/backs/%s.png" % (kind, img.size, kind))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    blank_front()
    backs()
