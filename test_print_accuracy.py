"""Guard: the Printful ORDER must print exactly what the storefront PREVIEW showed.

    MAIL_MODE=off PRINTFUL_MODE=dry python test_print_accuracy.py

The storefront mockups were rendered with a specific placement + position; those
values are frozen into swag_catalog.json (`gen_products.py printspec`). This
test builds the real order payload via _fulfill_swag() and asserts it carries
that exact placement + position — plus a colour-appropriate logo and matching
embroidery threads. Runs offline (dry mode); no API calls, no orders created.

Regression this prevents: fulfillment used to send {"type":"default"} with no
position, so Printful auto-fitted the logo to the whole print area — a 12" tee
print where the preview showed 7.7".
"""
import os, re, sys, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("PRINTFUL_MODE", "dry")
os.environ.setdefault("MAIL_MODE", "off")

import config, printful, branding, app                      # noqa: E402

FAILS = []


def check(label, ok, detail=""):
    print(("  PASS " if ok else "  FAIL ") + label + (("  " + detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(label)


# Every item as it is sold in the logo edition in force (standard, or the 75th-
# anniversary logos during 2027): its own logos and its own frozen print boxes.
CAT = {i["id"]: branding.for_edition(i) for i in json.load(open(os.path.join(config.BASE_DIR, "swag_catalog.json"),
                                                               encoding="utf-8"))}
print("logo edition:", branding.EDITION)

captured = []
printful.create_order = lambda items, r, external_id=None: (captured.extend(items), (0, {"mode": "dry"}))[1]
# Run fully offline: variant resolution is validated separately (all catalog
# colour/size combos resolve against the live Printful catalog). Here we only
# assert how the print file is placed on whatever variant is chosen.
config.PRINTFUL_ENABLED = True
printful.resolve_variant = lambda pid, color, size: 999999

SHIP = {"firstName": "A", "lastName": "B", "addressLine1": "1 Main", "city": "DSM",
        "state": "IA", "postCode": "50266", "country": "US", "email": "e@x", "phone": "5"}

print("\n=== Printful order payload vs storefront preview spec ===")
for iid, item in sorted(CAT.items()):
    if item.get("fulfillment") != "printful" or not item.get("published"):
        continue
    pf = item["printful"]
    for color in item["colors"]:
        for logo in branding.item_logo_options(item, color):
            captured.clear()
            size = item["sizes"][len(item["sizes"]) // 2] if item.get("sizes") else ""
            app._fulfill_swag({
                "oid": "T", "orderer": "x", "orderer_email": "x@y", "purpose": "p",
                "_ship": SHIP,
                "items": [{"type": "swag", "id": iid, "name": item["name"], "color": color,
                           "size": size, "qty": 1, "logo": logo}],
            })
            tag = "%s/%s/%s" % (iid, color, logo)
            if not captured:
                check(tag + " produced an order line", False)
                continue
            f = captured[0]["files"][0]
            check(tag + " placement matches preview",
                  f.get("type") == pf.get("print_placement"),
                  "%r != %r" % (f.get("type"), pf.get("print_placement")))
            check(tag + " position matches preview",
                  f.get("position") == pf.get("print_position"),
                  "%r != %r" % (f.get("position"), pf.get("print_position")))
            # several printed pieces (the five pins): the logo on EVERY piece, same file + box
            want_types = [pf.get("print_placement")] + list(pf.get("extra_placements") or [])
            got = captured[0].get("files") or []
            check(tag + " logo printed on every piece of the product",
                  [g.get("type") for g in got] == want_types
                  and all(g.get("url") == f.get("url") and g.get("position") == f.get("position") for g in got),
                  "%r != %r" % ([g.get("type") for g in got], want_types))
            check(tag + " logo file is the chosen variant",
                  f.get("url", "").endswith(branding.LOGOS[logo]["file"]))
            check(tag + " logo contrasts the garment",
                  branding.logo_contrast(color, logo, branding.item_hex(item, color))
                  >= branding.min_contrast(logo))
            check(tag + " logo belongs to the edition being sold", logo in branding.EDITIONS[branding.EDITION])
            # the print box was frozen for THIS artwork's shape (a box made for the other
            # edition's logo would stretch it or print it at another size than previewed)
            pos = f.get("position") or {}
            if pos.get("width") and pos.get("height"):
                box = pos["width"] / float(pos["height"])
                want_shape = branding.aspect(logo)
                if "/rot/" in f.get("url", ""):
                    want_shape = 1 / want_shape
                check(tag + " print box has the logo's own shape",
                      abs(box / want_shape - 1) < 0.02, "box %.3f vs logo %.3f" % (box, want_shape))
            # the picture the shopper saw for exactly this colour + logo exists
            slug = re.sub(r"[^a-z0-9]+", "-", color.lower()).strip("-")
            check(tag + " has its own preview picture",
                  any(os.path.exists(os.path.join(config.BASE_DIR, "assets", "products", "variants",
                                                  "%s__%s__%s.%s" % (iid, slug, logo, ext))) for ext in ("png", "jpg")))
            if item.get("decoration") == "embroidery":
                opts = {o["id"]: o["value"] for o in captured[0].get("options", [])}
                want_id = pf.get("thread_option") or "thread_colors"
                # the option id is placement-specific; a wrong id is a hard 400
                check(tag + " uses the product's thread option id",
                      want_id in opts, "%r not in %r" % (want_id, list(opts)))
                # values must be from Printful's fixed palette (brand red is not)
                check(tag + " thread colours are orderable + match the logo",
                      opts.get(want_id) == branding.printful_threads(logo),
                      "%r != %r" % (opts.get(want_id), branding.printful_threads(logo)))
                check(tag + " no unorderable thread hex sent",
                      all(v in branding.PRINTFUL_THREADS for v in (opts.get(want_id) or [])))

# The logo must sit inside Printful's SAFE area, not just its print area: Printful's
# template draws a dashed guide (measured by tools/printful_safe_areas.py into
# `printful.safe_area`) and anything outside it can be cut off or wrap round the
# edge. Found 2026-12-15: the car magnet's logo filled the whole 3150x1050 area and
# its ends were cut; the pins, can cooler, mouse pad and coaster ran past the guide.
# Checked for BOTH editions, since each has its own frozen print boxes.
import printful_mockups as pm                                  # noqa: E402
print("\n=== Print boxes inside Printful's safe area (both logo editions) ===")
RAW = json.load(open(os.path.join(config.BASE_DIR, "swag_catalog.json"), encoding="utf-8"))
for raw_item in RAW:
    if raw_item.get("fulfillment") != "printful" or not raw_item.get("published"):
        continue
    for ed in branding.EDITIONS:
        it = branding.for_edition(raw_item, ed)
        pf = it["printful"]
        pos, safe = pf.get("print_position") or {}, pf.get("safe_area")
        if not safe or not pos.get("width"):
            continue
        check("%s [%s] print box inside the safe area" % (raw_item["id"], ed),
              pm.in_safe(pos, safe, pos["area_width"], pos["area_height"]), "box %r safe %r" % (pos, safe))
# the CamelBak's logo is printed where its front faces you, not on the side seam
cb = next((i for i in RAW if i["id"] == "ev17"), None)
if cb and cb.get("published"):
    for ed in branding.EDITIONS:
        pos = branding.for_edition(cb, ed)["printful"]["print_position"]
        mid = (pos["left"] + pos["width"] / 2.0) / pos["area_width"]
        check("ev17 [%s] logo centred on the bottle's front (1/4 of the wrap)" % ed, abs(mid - 0.25) < 0.01,
              "centre at %.3f of the wrap" % mid)

print("\n" + ("ALL PRINT-ACCURACY CHECKS PASSED" if not FAILS else "FAILURES: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
