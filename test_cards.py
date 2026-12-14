"""Business cards: the printed card must match the preview -- run after ANY change
to card_render.py, card_engine.py, gen_card_art.py or the card artwork.

    python test_cards.py          (needs: pip install pymupdf zxing-cpp -- test-only tools)

1. Marketing's design: the source PDFs are the 3.5 x 2 in card + 0.125 in bleed, and
   our renderer reproduces their sample card ("John Doe") line for line.
2. For a south, a north and a technician card it renders the real print PDF the way
   the printer sees it, cuts away the 4 mm bleed the printer trims off, and checks:
     * the page is 3.5 x 2 in plus 4 mm bleed on every side (Gelato's card file)
     * what's left after trimming matches the preview pixel for pixel (front + back)
     * the bleed is filled with the card's own edge colours (no white slivers after cutting)
     * the contact QR on the print file scans to the right name, email and phone
     * the back is the one the preview showed, and its QR codes open the right line cards
3. Long names and emails shrink instead of running into the QR code.
Saves side-by-side proof images to files/card_proof/ for the launch report.
"""
import io, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pymupdf, zxingcpp
from PIL import Image, ImageChops, ImageStat
import card_engine, card_render, config

FAILS = []
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(config.FILES_DIR, "card_proof"); os.makedirs(OUT, exist_ok=True)
PT = card_render.PT


def check(label, got, want):
    ok = got == want
    print(("  PASS " if ok else "  FAIL ") + label + ("" if ok else "  got=%r want=%r" % (got, want)))
    if not ok:
        FAILS.append(label)


def raster(pdf, page_no=0, dpi=card_engine.DPI):
    """The PDF page as the printer rasterizes it."""
    page = pymupdf.open(pdf)[page_no]
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples), page.rect


def trimmed(page_img):
    b = card_engine.BLEED_PX
    w, h = card_engine.TRIM_PX
    return page_img.crop((b, b, b + w, b + h))


def diff(a, b):
    """Mean difference per pixel, 0-255 (0 = identical)."""
    b = b.resize(a.size, Image.LANCZOS) if b.size != a.size else b
    return round(sum(ImageStat.Stat(ImageChops.difference(a.convert("RGB"), b.convert("RGB"))).mean) / 3, 2)


def ink_box(img, box):
    """Bounding box of anything not white inside box (page pixels)."""
    return ImageChops.invert(img.crop(box).convert("L")).point(lambda v: 255 if v > 40 else 0).getbbox()


# What each back's QR codes open (left to right): the Dec 2026 line cards on the website.
IA_NE = "https://www.mmsinconline.com/_files/ugd/0d9581_c6d0a4f419d64dd4ab992dc5f377885c.pdf"
MN_WI = "https://www.mmsinconline.com/_files/ugd/0d9581_2703168fdcbe40d39872285df1ae71ed.pdf"
LINE_CARDS = {"south": [IA_NE], "north": [MN_WI], "both": [IA_NE, MN_WI]}

print("\n=== MARKETING'S DESIGN ===")
SRC = os.path.join(HERE, "assets", "cards", "source")
for fn in ("front.pdf", "back_south.pdf", "back_north.pdf", "back_both.pdf"):
    r = pymupdf.open(os.path.join(SRC, fn))[0].rect
    check("%s is 3.75 x 2.25 in (3.5 x 2 card + 0.125 in bleed)" % fn,
          (round(r.width / 72, 3), round(r.height / 72, 3)), (3.75, 2.25))
sample = {"name": "John Doe", "title": "Account Manager", "email": "jdoe@mmsinconline.com", "phone": "555-123-4567"}
theirs, _ = raster(os.path.join(SRC, "front.pdf"))
ours = card_render.render_front_art(sample)
check("artwork is 600 dpi with marketing's bleed (2250 x 1350 px)", ours.size, (2250, 1350))
for key, (x, base, size, _w) in card_render.FIELDS.items():
    box = (int((x - 2) * PT), int((base - size) * PT), int(card_render.TEXT_MAX_X * PT), int((base + size * 0.35) * PT))
    a, b = ink_box(ours, box), ink_box(theirs, box)
    off = max(abs(p - q) for p, q in zip(a, b)) / PT
    check("sample %s sits where marketing's file has it (within %.2f pt)" % (key, off), off <= 0.75, True)
qr_px = tuple(int(v * PT) for v in card_render.QR_BOX)
check("contact QR fills the same square as marketing's", ink_box(ours, qr_px), ink_box(theirs, qr_px))
rest = Image.new("L", ours.size, 255)
for key, (x, base, size, _w) in card_render.FIELDS.items():
    rest.paste(0, (int((x - 2) * PT), int((base - size) * PT), int(card_render.TEXT_MAX_X * PT), int((base + size * 0.35) * PT)))
rest.paste(0, (qr_px[0] - 3, qr_px[1] - 3, qr_px[2] + 3, qr_px[3] + 3))
# A logo edition (the 75th-anniversary logo, 2027 only) swaps the logo in the top-left and
# nothing else. Its box is taken from marketing's own file; the new logo must be the
# designer's artwork, scaled only, starting at the same corner.
import branding, gen_card_art                                          # noqa: E402
ED = branding.EDITION
print("logo edition:", ED)
if ED != "standard":
    lx0, ly0, lx1, ly1 = gen_card_art.logo_box()
    art = Image.open(os.path.join(HERE, "assets", "print", gen_card_art.EDITION_LOGOS[ED])).convert("RGBA")
    art = art.crop(art.getbbox())
    lw = round((lx1 - lx0) * gen_card_art.EDITION_LOGO_SCALE * PT)
    lh = round(lw * art.height / art.width)
    at = (round(lx0 * PT), round(ly0 * PT))
    # everything the old or the new logo can cover (the old box + 1.5 pt, and the new art)
    area = (int((lx0 - 1.5) * PT), int((ly0 - 1.5) * PT),
            max(int((lx1 + 1.5) * PT) + 1, at[0] + lw), max(int((ly1 + 1.5) * PT) + 1, at[1] + lh))
    rest.paste(0, area)
    want_logo = Image.new("RGB", (area[2] - area[0], area[3] - area[1]), (255, 255, 255))
    small = art.resize((lw, lh), Image.LANCZOS)
    want_logo.paste(small, (at[0] - area[0], at[1] - area[1]), small)
    logo_off = ImageChops.difference(ours.crop(area).convert("RGB"), want_logo).convert("L")
    check("the %s logo on the front is the designer's file, scaled only, where the logo sits" % ED,
          logo_off.point(lambda v: 255 if v > 8 else 0).getbbox(), None)
    check("...the same shape as the designer's file (no stretching)", abs(lw / lh - art.width / art.height) < 0.01, True)
    name_top = (card_render.FIELDS["name"][1] - card_render.FIELDS["name"][2] * 0.72) * PT
    check("...clear of the name below it and the QR beside it",
          (at[1] + lh < name_top - 6 * PT, at[0] + lw < card_render.TEXT_MAX_X * PT), (True, True))
    check("...and the standard front is still marketing's logo (for 2028)",
          os.path.exists(os.path.join(HERE, "assets", "cards", "front_blank.png")), True)
untouched = ImageChops.multiply(ImageChops.difference(ours, theirs).convert("L"), rest)
check("everything else on the front is marketing's file unchanged", untouched.point(lambda v: 255 if v > 8 else 0).getbbox(), None)

print("\n=== THE PRINTED CARD MATCHES THE PREVIEW ===")
PEOPLE = [
    ("south", {"name": "Pat Example", "title": "Account Manager", "email": "pat.example@mmsinconline.com",
               "phone": "515-555-0100", "role": "sales", "territory": "south"}),
    ("north", {"name": "Jordan Sample", "title": "Inside Sales", "email": "jordan.sample@mmsinconline.com",
               "phone": "651-555-0142", "role": "sales", "territory": "north"}),
    ("tech", {"name": "Chris Placeholder", "title": "Service Technician", "email": "chris.placeholder@mmsinconline.com",
              "phone": "402-555-0199", "role": "technician", "territory": "both"}),
]
tmp = tempfile.mkdtemp()
for key, emp in PEOPLE:
    pdf = card_engine.generate_card_pdf(emp, os.path.join(tmp, key + ".pdf"))
    front_page, rect = raster(pdf, 0)
    back_page, _ = raster(pdf, 1)
    check("%s: page is 3.5 x 2 in + 4 mm bleed (Gelato's card file)" % key,
          (round(rect.width, 2), round(rect.height, 2)), (round(252 + 8 / 25.4 * 72, 2), round(144 + 8 / 25.4 * 72, 2)))
    img = pymupdf.open(pdf)[0].get_images(full=True)[0]
    check("%s: print image is 600 dpi (%d x %d px on the page)" % (key, img[2], img[3]),
          (round(img[2] / (rect.width / 72)), round(img[3] / (rect.height / 72))), (600, 600))
    front_cut = trimmed(front_page)
    d = diff(card_render.render_front(emp), front_cut)
    check("%s: front after trimming matches the preview (difference %.2f of 255)" % (key, d), d < 1.0, True)
    web = Image.open(io.BytesIO(card_render.front_png_bytes(emp))).convert("RGB")      # /api/card_front.png
    d = diff(web, front_cut)
    check("%s: the card page's preview image matches the print (difference %.2f of 255)" % (key, d), d < 1.5, True)
    kind = card_engine.pick_back(emp)
    want_back = "both" if key == "tech" else key
    check("%s: print uses the %s back, as the preview showed" % (key, want_back), kind, want_back)
    back_preview = Image.open(os.path.join(HERE, "assets", "backs", kind + ".png")).convert("RGB")   # what the card page shows
    d2 = diff(back_preview, trimmed(back_page))
    check("%s: back after trimming matches the preview (difference %.2f of 255)" % (key, d2), d2 < 1.5, True)
    b = card_engine.BLEED_PX
    for name, page in (("front", front_page), ("back", back_page)):
        cut = trimmed(page)
        worst = 0
        for (px, py), (cx, cy) in [((b // 2, page.height // 2), (1, cut.height // 2)),
                                   ((page.width - b // 2, page.height // 2), (cut.width - 2, cut.height // 2)),
                                   ((page.width // 2, b // 2), (cut.width // 2, 1)),
                                   ((page.width // 2, page.height - b // 2), (cut.width // 2, cut.height - 2))]:
            worst = max(worst, max(abs(x - y) for x, y in zip(page.getpixel((px, py)), cut.getpixel((cx, cy)))))
        check("%s: %s bleed is filled with the card's edge colour" % (key, name), worst < 12, True)
    codes = zxingcpp.read_barcodes(front_cut)
    check("%s: contact QR on the print file scans to this person" % key,
          [c.text for c in codes], [card_render.vcard(emp)])
    check("%s: back QR codes open the %s line cards" % (key, kind),
          [c.text for c in sorted(zxingcpp.read_barcodes(trimmed(back_page)), key=lambda c: c.position.top_left.x)],
          LINE_CARDS[kind])
    # proof image: preview | printed card (after trimming), front and back
    W = 900
    pv = web.resize((W, int(W * web.height / web.width)), Image.LANCZOS)
    pf = front_cut.resize(pv.size, Image.LANCZOS)
    bp = back_preview.resize(pv.size, Image.LANCZOS)
    bc = trimmed(back_page).resize(pv.size, Image.LANCZOS)
    sheet = Image.new("RGB", (W * 2 + 30, pv.height * 2 + 30), "white")
    sheet.paste(pv, (0, 0)); sheet.paste(pf, (W + 30, 0)); sheet.paste(bp, (0, pv.height + 30)); sheet.paste(bc, (W + 30, pv.height + 30))
    sheet.save(os.path.join(OUT, "%s_preview_vs_print.png" % key))

print("\n=== LONG NAMES AND EMAILS STAY CLEAR OF THE QR ===")
long = {"name": "Christopher Montgomery-Placeholder", "title": "Senior Field Service Engineer, Process Instrumentation",
        "email": "christopher.montgomery-placeholder@mmsinconline.com", "phone": "(515) 555-0100 ext. 2214"}
art = card_render.render_front_art(long)
gap = (int(card_render.TEXT_MAX_X * PT) + 2, int(20 * PT), qr_px[0] - 2, int(120 * PT))
check("nothing is printed between the text and the QR", ink_box(art, gap), None)
check("the long card's QR still scans", [c.text for c in zxingcpp.read_barcodes(art)], [card_render.vcard(long)])
check("a normal name keeps the design's size", card_render.fitted_font("Pat Example", 15.0, 800, 21.0).size, 15.0 * PT)

print("\n=== THE OLD PROBLEM (ART STRETCHED OVER THE BLEED) WOULD BE CAUGHT ===")
emp = PEOPLE[0][1]
front = card_render.render_front(emp)
old_page = front.resize((round(card_engine.PAGE_W / 72 * card_engine.DPI), round(card_engine.PAGE_H / 72 * card_engine.DPI)))
old_d = diff(front, trimmed(old_page))
check("stretching the card over the bleed differs from the preview: %.2f of 255" % old_d, old_d > 5, True)

print("\n" + ("ALL CARD CHECKS PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
sys.exit(1 if FAILS else 0)
