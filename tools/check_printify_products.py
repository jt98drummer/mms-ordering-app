"""Check every published Printify item against its Printify product (read-only:
nothing is created, changed or ordered).

    python tools/check_printify_products.py

For each item: the product still exists; every size x colour the store offers is
in the product, enabled, and still IN STOCK in Printify's catalog; and the product
prints the logo the store promises for that colour (`fixed_logo`). Needs
PRINTIFY_API_KEY (.env). Exit code 1 if anything is wrong.

Run it before launch and now and then after: stock changes. A combo that sells
out -> remove it from the item's printify.variants in swag_catalog.json (the store
stops offering it), or rebuild with `gen_printify.py build <key>`.
(2026-12-10 it found 3 sold-out combos: mm1014 Deep Black XS, j763 Black M and
Duck Brown S; removed.)
"""
import os, sys, json, collections

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)
import printify, branding                                            # noqa: E402

cat = json.load(open("swag_catalog.json", encoding="utf-8"))
items = cat if isinstance(cat, list) else cat["items"]
# Every logo edition of every published item (the standard product AND its 75th-
# anniversary twin): the one not on sale today is the one sold after the switch.
pub = []
for i in items:
    if i.get("published") and i.get("fulfillment") == "printify":
        for ed in ["standard"] + sorted(i.get("editions") or {}):
            sold = branding.for_edition(i, ed)
            pub.append(dict(sold, id="%s[%s]" % (i["id"], ed)))
print("logo edition on sale now:", branding.EDITION)
st, shops = printify._req("GET", "/shops.json")
print("shops:", st, [(s.get("id"), s.get("title"), s.get("sales_channel")) for s in (shops or [])] if st == 200 else shops)
print("shop used:", printify.shop_id())
problems = 0
for it in pub:
    p = it["printify"]
    st, prod = printify.get_product(p["product_id"])
    if st != 200:
        print("XX", it["id"], "product", p["product_id"], "HTTP", st, str(prod)[:200]); problems += 1; continue
    pv = {v["id"]: v for v in prod.get("variants", [])}
    st2, cv = printify.blueprint_variants(p["blueprint_id"], p["print_provider_id"])
    instock = {v["id"] for v in (cv or {}).get("variants", [])} if st2 == 200 else None
    # which image id is printed on which variant
    img_of = {}
    for pa in prod.get("print_areas", []):
        imgs = [im.get("name") or im.get("id") for ph in pa.get("placeholders", []) for im in ph.get("images", [])]
        poss = [ph.get("position") for ph in pa.get("placeholders", [])]
        for vid in pa.get("variant_ids", []):
            img_of[vid] = (tuple(poss), tuple(imgs))
    bad = []
    logos_by_colour = collections.defaultdict(set)
    for key, vid in p["variants"].items():
        colour = key.split("|")[0]
        v = pv.get(vid)
        if not v:
            bad.append("%s missing from product" % key); continue
        if not v.get("is_enabled"):
            bad.append("%s disabled" % key)
        if instock is not None and vid not in instock:
            bad.append("%s out of stock" % key)
        pos, imgs = img_of.get(vid, ((), ()))
        if p.get("position") not in pos:
            bad.append("%s position %s" % (key, pos))
        logos_by_colour[colour].add(imgs)
    expect = it.get("fixed_logo") or {}
    logo_bad = []
    for colour, sets in logos_by_colour.items():
        if len(sets) != 1:
            logo_bad.append("%s: sizes differ %s" % (colour, sets))
        names = " ".join(" ".join(s) for s in sets).lower()
        want = expect.get(colour, "")
        if want and want.replace("_", "") not in names.replace("_", "").replace("-", ""):
            logo_bad.append("%s: want %s, product prints %s" % (colour, want, names))
    status = "OK" if not (bad or logo_bad) else "XX"
    if bad or logo_bad:
        problems += 1
    print("%s %-16s %-48s variants=%d visible=%s locked=%s %s %s" % (
        status, it["id"], it["name"][:48], len(p["variants"]), prod.get("visible"), prod.get("is_locked"),
        ("; ".join(bad[:5]) + (" (+%d)" % (len(bad) - 5) if len(bad) > 5 else "")) if bad else "",
        "; ".join(logo_bad[:3]) if logo_bad else ""))
print("PROBLEMS:", problems, "of", len(pub))
sys.exit(1 if problems else 0)
