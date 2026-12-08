"""Renders every page of each document PDF to an image, for the document's own page
(/documents/<id>), so people can read what they're ordering before it goes in the cart.

    python gen_doc_pages.py          (needs: pip install pymupdf -- a build tool, not used by the app)

Reads assets/flyers/<pdf> for every document in data_catalog.json and writes
assets/docs/<id>_p<N>.jpg (1400 px wide, readable when zoomed), assets/docs/pages.json
({id: {"pages": N, "w_in": ..., "h_in": ...}}) and the store's thumbnail of page 1,
static/thumbs/<thumb> (440 px wide). Re-run after adding or replacing a document.
Every document must be 8.5 x 11 in (Gelato prints them all on letter paper): refit
another size with tools/fit_to_letter.py first.
"""
import io, json, os
import pymupdf
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "assets", "flyers")
OUT = os.path.join(HERE, "assets", "docs")
THUMBS = os.path.join(HERE, "static", "thumbs")
WIDTH = 1400
THUMB_W = 440


def main():
    os.makedirs(OUT, exist_ok=True)
    docs = json.load(open(os.path.join(HERE, "data_catalog.json"), encoding="utf-8"))
    manifest = {}
    keep = set()
    for d in docs:
        pdf = pymupdf.open(os.path.join(SRC, d["pdf"]))
        for n, page in enumerate(pdf, 1):
            zoom = WIDTH / page.rect.width
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            name = "%s_p%d.jpg" % (d["id"], n)
            img.save(os.path.join(OUT, name), "JPEG", quality=84, optimize=True, progressive=True)
            keep.add(name)
        r = pdf[0].rect
        assert all((round(p.rect.width), round(p.rect.height)) == (612, 792) for p in pdf),             "%s is not 8.5 x 11 in: refit it with tools/fit_to_letter.py" % d["pdf"]
        if d.get("thumb"):
            first = Image.open(os.path.join(OUT, "%s_p1.jpg" % d["id"]))
            first.resize((THUMB_W, round(THUMB_W * first.height / first.width)), Image.LANCZOS).save(
                os.path.join(THUMBS, d["thumb"]), "JPEG", quality=85, optimize=True, progressive=True)
        manifest[d["id"]] = {"pages": pdf.page_count, "w_in": round(r.width / 72, 2), "h_in": round(r.height / 72, 2)}
        print("%-6s %d page(s)  %.2f x %.2f in  %s" % (d["id"], pdf.page_count, r.width / 72, r.height / 72, d["title"]))
    for f in os.listdir(OUT):                       # drop pages of removed / shortened documents
        if f.endswith(".jpg") and f not in keep:
            os.remove(os.path.join(OUT, f))
    with open(os.path.join(OUT, "pages.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    print("wrote %d page images to assets/docs/" % len(keep))


if __name__ == "__main__":
    main()
