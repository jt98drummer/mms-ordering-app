"""Refit a document PDF onto US Letter (8.5 x 11 in) pages, for the Documents store.

    python tools/fit_to_letter.py IN.pdf OUT.pdf [--fill navy|white]

Every document prints on Gelato's letter-size paper, so every PDF in assets/flyers/
must be 8.5 x 11 in (test_rules.py checks this). Marketing sometimes supplies other
sizes; this scales each page up or down EVENLY (never stretched, nothing cut off),
centres it, and fills the leftover strips at the sides or top/bottom:
    --fill navy   MMS navy #1d2d3b, for dark full-bleed designs (the strips blend in)
    --fill white  for light designs (default)
The artwork stays vector: the page is placed, not rasterized.
Afterwards run gen_doc_pages.py so the store's page images and thumbnail match.
"""
import argparse
import pymupdf

LETTER = (612, 792)                     # points
FILLS = {"navy": (29 / 255, 45 / 255, 59 / 255), "white": None}


def fit(src_path, out_path, fill="white"):
    src = pymupdf.open(src_path)
    out = pymupdf.open()
    W, H = LETTER
    for i, page in enumerate(src):
        r = page.rect
        k = min(W / r.width, H / r.height)
        w, h = r.width * k, r.height * k
        x, y = (W - w) / 2, (H - h) / 2
        p = out.new_page(width=W, height=H)
        if FILLS[fill]:
            p.draw_rect(p.rect, color=None, fill=FILLS[fill])
        p.show_pdf_page(pymupdf.Rect(x, y, x + w, y + h), src, i)
        print("page %d: %.2f x %.2f in -> %.2f x %.2f in on letter (scale %.3f, %s strips %.2f in)"
              % (i + 1, r.width / 72, r.height / 72, w / 72, h / 72, k, fill,
                 max(W - w, H - h) / 2 / 72))
    out.save(out_path, garbage=4, deflate=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src"); ap.add_argument("out")
    ap.add_argument("--fill", choices=sorted(FILLS), default="white")
    a = ap.parse_args()
    fit(a.src, a.out, a.fill)
