# CLAUDE.md — MMS Material Ordering Hub

Handoff/context file for continuing this project in Claude Code. Keep it updated as things change.

## 👉 START HERE — 2026-12-17: all drinkware back, receipt timing fixed, prices re-checked (pushed 2026-12-17; needs a Render Manual Deploy)

Jayce: "just because I wanted to get cheaper items into the store doesn't mean you needed to remove the old ones. We can
have a range of pricing". **Adding cheaper items never means retiring the dearer ones: ask first.** ev5, ev6, ev15, ev17
and ev18 are back on sale (10 drinkware items, 41 published).

- **Receipt bug (a real one, $0.78 short):** Printify's order record leaves `cost-calculation` within seconds with
  `total_tax` still 0 and fills the tax in later. `_fulfill_swag` took that as the final bill. Now
  `printify.bill_final()` decides: in production, or tax present AND the same total on two looks. Until then the
  receipt waits (up to 30 min), then goes out with our ESTIMATE marked "Not confirmed yet", never as $0 tax.
- **Minnesota tax:** shipping is taxed only for the taxable items' share of the order. Second real bill:
  $0.78 billed, $0.79 estimated (was $1.76).
- **Both vendors now add $0.40 to every order's shipping.** It isn't in Printify's catalog shipping profiles, so
  `tools/refresh_prices.py` now takes Printify's live quotes. `ship_first` is only used for the cart's first total,
  before an address is typed; after that the cart asks the vendors live.
- `refresh_prices.py --write` also waits out Printful's per-minute limit instead of skipping items, and keeps the
  last price of a sold-out size. 1,302 Printify size x color costs and every Printful size checked: all right.
- Sold out and taken off sale: mm1020 Anchor Grey Heather M-2XL, s608 Royal/Classic Navy 4XL.
- An order reaches production about a MINUTE after it's placed, and Printify then refuses to cancel. Offered Jayce a
  30-minute hold with a Cancel button (no answer yet).

## 2026-12-16: cheaper drinkware + sales tax in the cart (pushed and live 2026-12-17)

Jayce: "every drinkware option is over $20 which is insane"; then "Swap the drinkware. Only swap the richardson
truck hat if the one on printify also does embroidery and looks exactly the same".

**Drinkware now** (one delivered to Des Moines, tax included): mug `ev22` $14.54 · sport bottle `ev21` $18.88 ·
can glass `ev19` $19.28 · steel tumbler `ev20` $26.22 · pint glass `ev15` $27.62 · straw tumbler `ev4` $29.30 ·
`ev5` $34.62 · `ev6` $37.39 · CamelBak `ev17` $38.98 · copper bottle `ev18` $39.25.
- ev20-ev22 are Printify, made by three DIFFERENT print shops (86 / 75 / 99; all apparel is 217), each in both logo
  editions. `gen_printify.SWAG` holds what a non-garment needs: colours/sizes sold, `layout` (the mug's logo is on
  BOTH sides: a centred one faces away from everyone), `logo_on` (a "Navy" mug is WHITE where the logo goes;
  `branding.item_print_hex`), corrected vendor wording, extra pictures.
- The store prices Printify items by SIZE only. Tumbler is white only (silver costs $1.74 more, black was sold out)
  and the mug 11oz only (15oz ships for more). Adding a dearer colour needs per-colour prices first.
- `gen_printify.py scenes` gets lifestyle pictures: Printify only returns them while a product is being created.
  `gen_printify.py descriptions <ids>`: always name the ids, all = overwrites the hand-corrected ev2 / ap22.
- ev19 (Printful 690) has a second variant with lid + straw ($12.43). The size "16 oz" is what selects the plain one.
- **Richardson cap `ap10` stays on Printful.** Printify's embroidered one costs $20.46 ($25.15 delivered vs $29.84;
  the $15.71 version is PRINTED). Same cap, size and position, but its preview thread is visibly lighter red on the
  grey cap, and one product = one logo per colour, so the logo choice would go.

**Sales tax (`salestax.py`):** Gelato and Printify quote no tax, so carts read low. The rate now comes from three
read-only Printful cost estimates for the ZIP (city + ZIP only, kept 7 days in DATA_DIR/tax_rates.json; handles
states that don't tax clothing or do tax shipping). Matches the two real bills to the cent. Lines say "estimated"
(`kind: "tax_est"`) and `_settle_actual` REPLACES them with the vendor's own tax. No rate -> the order still goes and
the cart names the vendor whose tax is missing. Printful's /tax/rates endpoint is gone (410). Unverified: whether
Printify taxes shipping in states that do (only an Iowa bill exists), so that follows the state's rule.
- The cart counts packages per print shop (`parcels`): a Printify polo + tumbler is two.
- Sold out at Printify 2026-12-16 and removed: mm1015 Anchor Grey 2XL, s608 Dark Green/Navy 6XL.

## 2026-12-15: logo placement inside Printful's safe areas + product picture galleries

Jayce (2026-12-15): some logos were cut off or misplaced, the jacket/polo pictures were too small and blurry
to read the logo, and he wants every picture the vendors have. Pushed to main 2026-12-16 together with the receipt fixes and hidden
testing tools below (Jayce: "push"); needs a Render Manual Deploy.

**Placing a live test order with NO approval email:** testing tools on (`/admin/tools`), View as **Manager**,
check out. Manager orders place at once and the only email is the accounting receipt (simulated 2026-12-16 with
cards + document + Printful + Printify: 1 email). Nobody can approve their own order while a vendor is live
(`_self_test`), so "send the approval to me" is not an option without loosening that rule.

### Logo placement = inside what the vendor allows
- Printful's mockup templates draw a dashed SAFE-AREA guide inside the print area; anything outside it can be
  cut or wrap off the edge. `tools/printful_safe_areas.py` measures it from Printful's own template PNG
  (`/mockup-generator/templates/{pid}`) and writes `printful.safe_area` = insets + corner radius in print-file
  px (`--write`; `--sheet DIR` draws the measured guides for a visual check). Found on: ev2 can cooler, ev7
  journal, ev8 mouse pad, ev11 pins (a circle), ev12 coaster, ev14 car magnet. Apparel, caps and wraps have no
  dashed guide.
- `printful_mockups.make_position` now fits the logo inside the safe area (fill is relative to the safe width,
  shrunk 1 % at a time until no corner sits in a rounded-off corner, `in_safe`). `gen_products.py printspec`
  passes it via `pm.spec_kwargs(pf)`. Re-frozen for BOTH editions; only those 7 items moved.
- **Car magnet (ev14):** the logo used to fill the full 3150x1050 area (no margin); Printful's guide is
  ~0.5 in in. **Pins (ev11):** a wide logo ran past the round safe area; now 563x210 in the circle.
- **CamelBak (ev17):** the logo sat at the middle of the wrap = the bottle's SIDE. `printful.print_front_x`
  = 0.25 puts it where the front faces the camera (checked with a test render). The other bottles/tumblers
  and the pint glass are fine at the centre.
- ⚠️ **Set of Pin Buttons (ev11) printed ONE logo pin + four blank ones.** The product is five pins with five
  placements (`front`, `first`, `second`, `third`, `fourth`); we sent only `front`. Now
  `printful.extra_placements` lists the other four and `_printful_parts` sends the same file + position to each
  (Printful's estimate: same price, $14.37 to Des Moines, either way). `gen_views.py` renders them the same way.
  Any future multi-piece Printful product: check `/mockup-generator/printfiles/{pid}` `available_placements`.
- `test_print_accuracy.py` now checks every frozen box (both editions) is inside its safe area, ev17 is
  centred at 1/4 of the wrap, and every placement of a product carries the logo. The safe-area check fails on
  the old positions of all five items that overran.
- `printful._req` sends `X-PF-Store-Id` on `/mockup-generator` paths too (Printful: "This endpoint requires
  `store_id`!").

### More pictures per product: `gen_views.py`, product page gallery
- Every picture is the vendor's own render of exactly what is ordered (same product / logo file / position):
  - **Printify:** main picture from the 2048 px mockup (`&s=2048` on the image URL; the old ones were 900 px,
    hence the blur), saved at 1400 px; views `back`, `folded`, `person` (worn); a size chart per item.
  - **Printful:** main = Printful's default Front (unchanged look, now 1000 px native); extra options the
    product offers (Back, Left, Right, Left/Right Front, Zoomed-in). ⚠️ "Front" MUST be first in `options`:
    without it Printful makes the BACK the main picture (happened once in the trial).
  - **Logo close-up:** a crop of the vendor's own hi-res main picture around the logo. Where the logo is, is
    found by diffing against the same garment + camera with OTHER logos (Printify: the other edition's
    product; Printful: every other logo's picture, union of the boxes). Skipped when the logo is already
    > 40 % of the picture's width OR height (caps, beanie, flat goods, the tall logos on ev5/ev6).
    Printful's own Zoomed-in view wins when offered. The pin set gets none (Printful's single-pin view
    isn't generated for this variant).
  - Printify's mockups for the CornerStone / Port Authority / Mercer+Mettle 1015 items are flat DRAWINGS;
    Printify has no photo for those blueprints (only the Sport-Tek quarter-zip has a worn view). The close-up
    is the best we can show for them.
- Files: `assets/products/variants/<id>__<colour>__<logo>.jpg` (main; replaces the old .png),
  `assets/products/views/<id>__<colour>__<logo>__<view>.jpg`, `assets/products/sizecharts/<id>.jpg`.
  `app.py` builds `img_views` (per colour x logo, ordered by `VIEW_ORDER`) and `size_chart` at start-up.
- Commands (read-only at the vendors; Printful mockup TASKS never create orders):
  `LOGO_EDITION=75th python gen_views.py printify` · `... printful` · `... closeups` (offline, run LAST, after
  every edition's mains exist) · `LOGO_EDITION=standard python gen_views.py printful-main <ids>` (mains only;
  also refreshes the standard hero `assets/products/<id>.png`).
- ⏳ **Before 2028:** the standard edition still has its old single picture per colour (only the 7 re-placed
  Printful items got new standard mains). Run `LOGO_EDITION=standard python gen_views.py printify` and
  `... printful`, then `... closeups`, before switching back.
- Product page: thumbnails under the main picture (main, close-up, other views, size chart), the picture is
  shown whole (`object-fit: contain`, it used to crop), click = full-screen zoom (click again to magnify where
  you click, arrows / keys step through pictures). Changing colour or logo keeps the same kind of view.
- `/asset/products/...` is served `Cache-Control: no-cache` so a re-rendered picture under the same name is
  never shown stale.

## Earlier — 2026-12-14: delivery dates + shipping speeds, 75th-anniversary logo edition

Built for Jayce's two asks of 2026-12-14 (all 8 suites pass in BOTH logo editions; run them with
`LOGO_EDITION=standard` and again with no override).

### Shipping: what the cart shows is the vendors' own, and people can pay for a faster speed
- A cart ships as up to THREE packages (Gelato = cards + documents; Printful; Printify). The cart, the
  "Sent for approval" / "Placed" message, the Approvals page and every email show each package with its
  speed, price and arrival (`app._swag_quote` -> `packages`, `_delivery_rows`, `_delivery_block`).
- **Printful:** `printful.shipping_rates()` (POST /shipping/rates) gives Standard and, when the address has
  a PHONE NUMBER and every item qualifies, **Express** (`PRINTFUL_FAST`), each with Printful's own delivery
  dates (they include production). The pick is priced by `estimate_costs(..., shipping=...)` and sent as
  `shipping` on the order. The carbon-offset twin and any dearer-but-no-sooner choice are hidden.
- **Printify:** `printify.shipping_rates()` gives Standard and **Priority** prices. Printify quotes NO
  delivery date before an order exists (checked: order + catalog APIs), so the store shows a labelled
  ESTIMATE: Printify's live average production days for that blueprint/provider (`production_days`,
  cached 6 h, catalog `printify.lead` as fallback, refreshed by `gen_printify.py leadtimes`) + transit
  business days (standard from Printify's catalog, 2-5; Priority 2-3 from its help center), counted with
  `_add_workdays` (weekends + US holidays skipped). The basis is printed under the option.
  ⚠️ Priority is priced by Printify's order-shipping endpoint for all 15 items, but its v2 catalog lists no
  priority rows: prove `shipping_method: 2` is accepted with a DRAFT order before relying on it.
- The pick travels as `ship_methods` ({"printful": "PRINTFUL_FAST", "printify": "priority"}) in
  `/api/quote/swag` and `/api/checkout`, is stored on the order, and survives approval. The checkout
  re-quotes strictly: a speed no longer offered -> 409 (`SHIP_GONE`), never swapped. A default speed sends
  NO shipping field, so default orders are byte-identical to the rehearsed ones.
- Pending requests say "Arrives X if approved today"; an order approved on a later day gets fresh dates
  (`_refresh_arrivals`), or the old ones marked as old. Anniversary gifts and own-card orders ship
  Standard only (my call: MMS pays gift shipping; Jayce can change it).

### Logo editions: the 75th-anniversary logo for 2027, the standard logo again in 2028
- `config.LOGO_EDITION` = `auto` (default) | `75th` | `standard`; `auto` = 75th through
  `LOGO_EDITION_UNTIL` (2027-12-31), standard from 2028-01-01, decided when the app starts. **It is ON
  NOW** (Dec 2026). To hold it back, set `LOGO_EDITION=standard` in Render.
- The catalog item itself is the STANDARD edition; `item["editions"]["75th"]` holds what differs and
  `branding.for_edition()` merges it at load. An item with no edition data (or no preview picture) is NOT
  sold in that edition. Logos: `mms75_red_black` (light), `mms75_white` (dark), `mms75_red` (needs 3.0
  contrast). ⚠️ The designer supplied no red+white file, so dark garments get all-white; never derive one.
- **Printful:** `editions.75th.printful.print_position` per item (the 75th file is 3000x1122, a different
  shape, so every print box was re-frozen with `gen_products.py printspec`); previews
  `assets/products/variants/<id>__<colour>__mms75_*.png`. Checked live 2026-12-14: Printful accepts all
  94 combinations (estimates only). After any change run `tools/check_printful_combos.py` against the
  DEPLOYED site (Printful downloads the logo from `PUBLIC_BASE_URL/asset/print/...`; a file that isn't
  deployed is a hard 400 at quote time).
- **Printify:** each item has a SECOND product "<name> (75th logo)" (`gen_printify.py edition`); the
  standard products are kept for 2028 (`cleanup` treats both as in use). Stitched items now carry the
  whole 75th logo, not the script-only mark (legibility of "75 YEARS" in thread is unproven until a real
  garment arrives). s608 loses "Navy/Light Stone" and "Black/Light Stone" in this edition (no 75th logo
  reads on both body and trim). `tools/check_printify_products.py` checks BOTH editions (0 problems of 30
  on 2026-12-14, after removing 4 sold-out combos from the standard products).
- **Business cards:** `assets/cards/front_blank_75th.png` (`gen_card_art.py`: the old logo box cleared,
  the designer's file pasted at 90% width, same corner). Documents keep the standard logo.
- **Site art:** header `assets/header_logo_75th.png` (`app.edition_asset`), email logo
  (`mail_design.LOGO_FILE`), tiles in `assets/tiles/75th/` (`app.tile_url`; rebuild with
  `gen_swag_tile.py`, `gen_category_tiles.py`, `gen_tiles.py cards`).
- A cart line saved with the other edition's logo is refused at quote/checkout ("logo choices ... have
  changed ... add it again"), never silently re-logoed. `branding.item_valid_logo` now returns a Printify
  item's baked-in logo whatever was asked.

### Also in this build
- Internal store, not a public shop: every response carries `X-Robots-Tag: noindex` and `/robots.txt`
  disallows everything. ⏸️ Custom domain / Azure: parked by Jayce ("ignore the domains for now"). He does
  NOT want an mmsinconline.com subdomain; he wants a separate, clearly-internal MMS domain.

### ⚠️ Steph's live order, approved 2026-12-14 21:40 UTC: only Printify went through
- **Gelato refused**: "To be able to place an order please complete the company information in the
  portal." The marketing@ Gelato account's Company page (https://dashboard.gelato.com/company-info) had
  no company name, billing address, billing email or support email. Draft orders never needed it; live
  orders do. Once Jayce fills it in, the cards + line cards have to be ordered again (the failed part
  is not retried by itself).
- **Printful stayed a DRAFT** (order 195793723, $8.82) while the store and accounting's receipt said
  "placed". Cause: `confirm` was sent in the JSON body, but it is a QUERY parameter of POST /orders.
  Every live Printful order would have done this. Fixed: `?confirm=true`, then
  `printful._submitted()` confirms a draft via POST /orders/{id}/confirm, looks the order up when the
  reply is unclear, and reports draft / failed / canceled as NOT placed (502). Also `_req` now sends
  `X-PF-Store-Id` on /orders paths: without it a lookup by OUR order number (/orders/@oid) is a 404
  even when the order exists, so `recover()` never worked for Printful. 11 new checks in
  test_launch_safety.py.
- **Printify** order 6b20624418d15012620d3d03 accepted and sending to production: $35.74 + $5.79 +
  **$2.50 sales tax** = $44.03. The store and the receipt showed no Printify tax ($41.53), so
  accounting's $50.35 receipt understates the real bill (≈$52.85 with Printful confirmed). Printify
  now charges tax (billing state moved to IA); the store needs a Printify tax figure before checkout.

- Jayce will NOT confirm Printful drafts by hand ("that's against the entire point"): after a manager
  approves, the store must send the order straight into production. That is what `_submitted()` does.
  Steph's draft 195793723 stays unconfirmed (uncharged); Jayce reorders the can cooler after the deploy.
- **Act as another person (`/actas`, built 2026-12-14 for Jayce's re-test):** Jayce wants to place a
  test order AS a colleague, so the approval email says the colleague placed it.
  A `ROLE_PREVIEW_EMAILS` user types a work email in the profile menu ("Test as another person"); the
  store looks the person up in Microsoft 365 (`card_profile.profile` + `graph.get_manager_email`) and,
  until **Stop** in the gold top-bar banner, `auth._apply_preview` makes them that person: their name,
  email, card details, THEIR manager as approver, and always the Employee rules. While acting: company
  card only (no anniversary credit, no personal card), nothing can be approved or rejected, and every
  order records `acted_by` (the real person). Form token = `_decide_token(real_email, "actas")`.
  The person acted as gets the emails an orderer gets (receipt CC, not-approved email).
  15 checks in test_launch_safety.py.
- **`APPROVER_OVERRIDES`** (test only, superseded by act-as; leave it UNSET): "orderer=approver" pairs
  send one person's requests to a stand-in instead of their Microsoft 365 manager (`approver_for`).
  /health shows `approver_overrides: N`.

### 2026-12-14 evening: second live test PASSED; receipts made exact; testing tools hidden
- **Second live test (acting as a colleague, approved by her manager):** Gelato PRNT-20261214-222228-087 =
  real order, in production, paid, $11.68 ($4.53 + $5.98 shipping + $0.40 carrier surcharge + **$0.77 Iowa
  sales tax**); Printful SWAG-20261214-222231-110 = **inprocess** (auto-confirmed, no click), $8.82. The
  receipt to accounting said $20.50 = both vendors to the cent. The Printful `?confirm=true` fix is proven.
- **Gelato adds sales tax AFTER ordering** (its quote has none; `gelato.tax()` reads the contract
  receipt's `totalVat`). Printify too (`printify.tax()`). Printful's estimate already includes it.
- **Receipts wait for the vendors' real bills** (`_send_receipts` -> `_hold_receipt`): while a LIVE vendor
  hasn't reported what it bills (Printify's cost calculation can take minutes), the receipt job is written
  to `PENDING_DIR/receipt-<oid>.todo` and finished in the background (`_receipt_worker`, every
  `RECEIPT_POLL`=20 s, up to `RECEIPT_WAIT`=600 s; the /health sweep `_receipt_sweep` finishes it after a
  restart). Then each order is settled to the vendors' bills, the FSE budget is trued up
  (`_budget_true_up`) and the ONE receipt goes out. A vendor that never answers: the receipt is sent marked
  "Not confirmed yet" and ops is alerted. Draft/dry vendors never make a receipt wait.
- **`_settle_actual` is idempotent** (keeps `checkout_usd` / `checkout_total` / `checkout_lines` once) and
  names each vendor's unquoted tax: "Sales tax (Gelato)", "Sales tax (Printify)"; anything else gets
  "Vendor's final bill was above/below the price at checkout". Returns the change since the last call.
- **Times are MMS local time** (`config.LOCAL_TZ`, America/Chicago): `_utcnow()` for every stored time
  and order number (UTC), `_to_local()` for display ("4:22 PM CST"). Receipts of approved orders show
  **Requested** and **Approved** times (`_placed_facts`).
- **Testing tools hidden** (Jayce: "remove the switch ... unless I press something hidden ... I obv need to
  retain admin access"): the View-as switch and "Test as another person" only work and show while
  `session["admin_tools"]` is on. Turn on/off at **/admin/tools** (ROLE_PREVIEW_EMAILS only, 404 for
  everyone else) or by **double-clicking the MMS logo in the page footer** (that handler is only rendered
  for those users); the × in the View-as bar turns them off. Off clears any role preview and act-as.
- **The first live test order (SWAG-20261214-212633-963): accounting's receipt was wrong** ($50.35 vs the
  real $44.03 = Printify only; the can cooler was a never-confirmed Printful draft). Jayce sends
  accounting the correction. Her polo (Printify 6b20624418d15012620d3d03) was still "sending-to-production",
  item on-hold, ~2 h after approval: Jayce to check the Printify dashboard.

### STATE 2026-12-14 ~21:30 UTC: THE SITE IS LIVE (all three vendors `live`, email test mode off)
- Build `9c02956` is deployed. `/health`: gelato / printful / printify all `live` with keys. Any order
  placed or approved on the site now is REAL and charged. Local scripts must stay read-only (quotes,
  estimates, GETs); never call a vendor `create_order` from a dev machine.
- **Steph's real test order is WAITING for her manager's approval** (nothing is at any vendor until then):
  `PRNT-20261214-212630-489` (25 cards + 5 copies of the IA-NE-IL line list, Gelato, Expedited, $26.34)
  and `SWAG-20261214-212633-963` (can cooler, Printful $3.49 + $5.09 + $0.24 tax; Mercer+Mettle polo
  Night Navy 3XL, Printify $35.74 + $5.79), group `APRV-20261214-212633-963`, total $76.69.
  After approval: check all three dashboards against the receipt (Gelato = a real order, not Draft;
  Printful = in fulfilment; Printify = In production, not On hold).
- Checked 2026-12-14 against the DEPLOYED site: Printful accepts all 94 75th-logo combinations
  (`tools/check_printful_combos.py`, 0 refused). Gelato prices a document in tiers: 1-5 copies cost the
  same ($9.20), 10 = $10.81, 25 = $17.50, so "5 copies" and "1 copy" showing the same print price is right.
- **The Mercer+Mettle polo (mm1014) is EMBROIDERED** (Printify placeholder `front_left_chest`,
  decoration `embroidery`, area 1200x1050 px = 4.0 x 3.5 in). The 75th logo stitches at 4.0 x 1.5 in:
  "75 YEARS" letters 0.28 in tall, letter strokes 0.051 in, but the two side rules are only 0.037 in
  thick and look broken in Printify's own preview. Steph's polo is the proof; the same provider also
  offers `front_left_chest_dtf` (printed) if the stitching disappoints. The logo itself must not be altered.
- If the store is not launching straight after the test, set the three modes back to `draft`: while
  live, FSEs and managers can place real orders with no approval.

### Going live for Steph's real test order (Jayce, in this order)
1. Render -> Manual Deploy. Then `/health` shows all three vendors `draft` with keys.
2. Printify billing state MN -> IA. Entra: Steph's manager set on her profile, her role Employee/unset.
3. Render: delete `MAIL_REDIRECT_TO`; set `GELATO_MODE`, `PRINTFUL_MODE`, `PRINTIFY_MODE` = `live`.
   `/health` must read every vendor `live` + key true and `email_test_mode` false.
4. Steph orders on Standard shipping (Express / Priority are unproven on a real order).
5. Don't confirm the Printful drafts (PF194438067, 195748581). Rotate `ADMIN_TOKEN`.

## Earlier — 2026-12-10 (evening): fixes from the first draft rehearsal

Jayce ran the rehearsal in draft on the live site. What it found, and what was built (NOT pushed until
Jayce says so; all 8 suites pass, incl. the new `test_launch_safety.py`):
- **False "not placed" + 30-42 s wait.** Printful accepted the swag, but the store called it failed. Cause:
  one sync gunicorn worker, so Printful couldn't download the logo from `/asset/print/` while the approval
  request held the only worker. Fix: `gunicorn.conf.py` `worker_class="gthread"`, `threads=8`. And every
  vendor order now carries OUR order number (Printful `external_id`, Gelato `orderReferenceId`, Printify
  `external_id` -> `metadata.shop_order_id`): a slow / lost / 5xx reply is LOOKED UP (`printful.recover`,
  `gelato.recover`, `printify.recover`, 6 tries 5 s apart) before anything is called failed. A clear 4xx
  rejection is never looked up. Order timeouts are 90 s.
- **Price gap ($42.07 shown vs $58.16 Printful bill):** company swag is now priced from the vendors' own
  quotes (`app._swag_quote`): Printful `estimate-costs` (items, real shipping, the $13 embroidery
  digitization, tax), Printify catalog cost + `printify.shipping_quote`. Dry mode falls back to the
  catalog estimate, labelled "estimated". No vendor price -> refused, never guessed. The cart
  (`/api/quote/swag`, `payment:"company"`) shows the parts and waits for them before showing a total.
  After placing, `_settle_actual` records what each vendor actually billed (`gelato.charged`, Printful
  `costs.total`, `printify.charged`); if it differs, the receipt total becomes the vendors' figure with a
  line saying by how much, and the FSE budget is adjusted. `TOTAL_SUB` = "shipping & fees included".
  Vendor margins (Printful/Printify store settings) don't affect API orders, which bill at cost.
- **Mode guard (`_mode_problem`):** with Microsoft sign-in on, all three vendor modes must match or every
  order is refused (503, "Ordering is paused ...") — Render had Printify unset (= dry) while the others were
  draft, so a Printify item would have looked placed without reaching Printify.
- **Approvals page (`/approvals`, `templates/approvals.html`; Jayce's design).** The email is unchanged in
  look, but Approve / Reject now open the approver's private page in the store (sign-in required): every
  request waiting for them, with who / why / each product with its picture / card front + back / costs,
  and the Approve / Reject buttons (POST `/approvals/<key>/decide`, form token `_decide_token` tied to
  the person + request). Only the request's approver or `APPROVAL_BACKUP_EMAILS` may decide, NEVER the
  orderer; the order records who really clicked (`approver`, `approver_name`), and the receipt names
  them. Rejections take an optional reason that goes in the not-approved email. Index of requests:
  `PENDING_DIR/approvals-index.json` (locked). Old `/approve/<oid>/<sig>` links only redirect to the page.
  Menu shows "Approvals" with a count for managers / backups / anyone with a request waiting.
  DEV: `/setuser/<email>` signs in as someone else (404 when sign-in is on).
- **Approvals, round 2 (Jayce, same evening):** the email has ONE button, "Approve / reject order", opening
  `/approvals?order=KEY`; the decision happens on the page. The page has two tabs: **Waiting for you** and
  **History** (decided requests the person approves for / decided, newest first, 60 rows; each row opens
  to the full request + who decided, when, and any reject reason). Requests decided before the page
  existed are added to History once (`_aidx_backfill`, marker `approvals-index.backfilled`). The menu tab
  shows for a manager by real OR previewed role, backups, and anyone who is someone's approver in the
  index. **Test-mode exception (`_self_test`):** while NO vendor is live, a `ROLE_PREVIEW_EMAILS` user may
  approve their own request (marked "Test mode: this is your own request") so one person can rehearse;
  once any vendor is live, nobody can. Why: Jayce's 7:12 / 7:20 PM test requests went to his own manager,
  so his Approvals page showed nothing.
- **Business card form is filled from Microsoft 365** (`card_profile.py`, app-only Graph, cached 1 h):
  name, title, email, phone (ddd-ddd-dddd), and the territory guessed from State / Office / City /
  Department / Street (IA/NE/IL -> south; MN/WI/ND/SD -> north; technician title -> both; else the person
  must pick). The John Doe sample is placeholder text only, and checkout refuses the sample name, email or
  phone. `/admin/cardprofiles?token=` lists whose profile is missing a title / phone / office (refused
  while ADMIN_TOKEN is the public default).
- **Card back:** it IS ordered. Gelato's dashboard previews only page 1. The order uses the 4-4
  (two-sided) card product with a 2-page PDF and file type `default`, which Gelato's docs say prints the
  pages on the print areas in order.
**Jayce still to do:** Printify billing state MN -> IA; Render `PRINTIFY_SHOP_ID=28479877` +
`PRINTIFY_MODE=draft` (the mode guard now refuses everything until all three match); optional
`APPROVAL_BACKUP_EMAILS`; rotate `ADMIN_TOKEN`; don't confirm Printful draft PF194438067 (it would charge);
push + Manual Deploy; then rerun the draft rehearsal and check all three dashboards before `live`.

## Earlier today — 2026-12-10: getting ready for Steph's LIVE smoke test

Jayce: Steph orders the smallest/cheapest item of each kind, for real (live vendors, delivered),
approval email to her manager, receipt to accounting. "We cannot afford to have any mistakes."
**Checked live (read-only, nothing ordered):** Gelato quote for 25 cards + 1 single-sided document =
$15.16 with Standard shipping; Printful accepts all 125 size/colour/logo combos and none of the 37 prices
changed (`tools/check_printful_combos.py`, `tools/refresh_prices.py`); all 15 Printify products exist and
print the promised logo per colour (`tools/check_printify_products.py`, new). It found 3 sold-out
combos (mm1014 Deep Black XS, j763 Black M + Duck Brown S), now removed from the catalog.
**Fixed before the live test (not pushed until Jayce says so):**
- **Approve / Reject links no longer act on a visit.** MMS mail goes through Microsoft Defender Safe
  Links (seen in Jayce's inbox), and scanners open the links in an email, which could approve or reject an
  order nobody looked at. A link now opens a page with the order + ONE button (`_decision_page`); only the
  button's POST acts. Tests POST; test_fulfillment checks a GET of both links changes nothing.
- **`gunicorn.conf.py`: timeout 120 s** (gunicorn's default is 30). Approving a 3-vendor order (Gelato +
  Printful + Printify's wait-then-release + card PDF + receipt with pictures) runs in one request on a
  0.1-CPU free instance; a kill half way leaves some vendors ordered and no receipt. Gunicorn 22 reads
  ./gunicorn.conf.py on its own, so the Render start command is unchanged.
- **A vendor in draft/live with NO API key now fails** (it used to fall back to a silent dry run that
  looked "placed" while nothing reached Printful/Printify).
- **`/health` now shows each vendor's mode + whether its key is set** (never the key), Stripe on/off,
  anniversary emails, mail mode. Before a live order it should read every vendor `{"mode":"live","key":true}`
  and `email_test_mode:false`.
- **Swag shipping is estimated per vendor shipment** (`ship_group`: printful / printify:<provider>), then
  summed. A Printful can cooler + a Printify polo is two packages and two first-item charges ($10.08); it
  used to be estimated as one ($6.38), understating receipts and FSE budget spend. `cart.html` does the same
  math with the server's current rates (`SHIP_INFO`), so old browser carts show the right number too.
**Approver = the manager on the person's Entra profile, read ONCE at sign-in** (`auth.callback` ->
`graph.get_manager_email`); none set -> `NOTIFY_EMAIL` (Jayce). Role: no app role = Employee (approval on
every company-card order); FSE/Manager = no approval email for a small order. The approval email CCs
`NOTIFY_EMAIL`. The receipt goes to `ACCOUNTING_EMAIL`, CC the orderer.

## Earlier: 2026-12-08

**Built 2026-12-08 (Jayce: "these emails need to be organized and visually designed around gathering the
information quickly"). Committed + pushed to main as 7bca37e, plus the Send-all / "why it wasn't sent"
follow-up after it; the follow-up needs a Render Manual Deploy.**
- **Every email is redesigned** on one shared layout, `mail_design.py`: white header with the MMS logo, gold
  stripe, a navy band with a status chip + one-line headline, then quick-read tiles (total / who / purpose),
  label-value facts, product rows WITH PICTURES (the exact colour x logo mockup, the person's rendered business
  card, the document thumbnail), cost tables and big table-cell buttons (Outlook-safe: tables + inline styles,
  MSO 600px wrapper; a phone media query trims padding, verified at 375px). **No red anywhere except the
  ops failure alert** (Jayce: red reads as "something is wrong") — `test_rules.py` enforces it.
- **Pictures are inline CID attachments** (`Mail.picture()` -> `cid:imgN@mms`; `graph.send_mail(images=...)`
  adds Graph `fileAttachment` with `isInline`+`contentId`). Each email is <=160 KB. The outbox fallback and the
  preview swap cids for data URIs (`graph.with_data_uris`).
- **Approval email**: what (every product's picture, the card front + back exactly as printed) and why
  (purpose, justification, "Why you": over budget / employee rule) before the Approve / Reject buttons.
  **Not-approved email** (`_send_rejection`, new — it used to be one line): who reviewed it, the reason they
  gave, exactly which items, "nothing was charged", and buttons to the store / to email the manager.
- **Anniversary emails** (`anniversary.email_message`): banner art from `gen_email_art.py`
  (`assets/email/anniversary.png`, `anniversary_reminder.png`), big gold $75 card, navy button, 3-step
  "how it works". The reminder's subject says what it is: "you still have $X ... (use it by <date>)".
- **Personal-card receipts go ONLY to the employee** (Jayce: accounting doesn't need to know about own-card
  purchases) with no purpose/justification. Anniversary-credit orders still go to accounting as
  "Personal use" / "Paid from the employee's work-anniversary credit".
- **`/admin/mailpreview?token=<ADMIN_TOKEN>[&kind=...]`** renders every email from sample data, with
  To/CC/BCC + subject. Its list page has a **Send all 8** button (test mode only; sends only on a click) that
  sends each sample in its OWN request (`/admin/mailtest?...&send=1&kind=<key>`) and shows sent / the exact
  reason next to each. `/admin/mailtest?...&send=1` with no kind redirects there. Why one request each: the
  first redesigned send from the live site sent nothing (2026-12-08, cause not seen — the page only said
  where the copy was saved), and 8 emails with pictures in one request could pass gunicorn's 30 s timeout.
  Jayce later confirmed the old one-request `mailtest&send=1` DID work on the 7bca37e deploy (most likely
  the first try was the preview link, which never sends); the Send-all page + reasons were pushed anyway.
- **`graph.send_mail` now says WHY a mail wasn't sent** (MAIL_MODE off / no token + Microsoft's reason /
  Graph's own HTTP status, error code and message), logged and returned as `detail`, plus where the copy
  was saved. It used to return only the saved file's path. Receipts keep it as `receipt_detail`.
- Receipt footer now says "Test order (Gelato DRAFT, Printful DRY): nothing is produced or charged" per vendor
  on THAT order (it used to always print Gelato's mode); nothing when every vendor is live.
- **Business-card backs:** the live `/asset/backs/*.png` already decoded to the new line-card links; what
  Jayce saw was the homepage Cards tile (`assets/tiles/cards.jpg`, built from the old back — rebuilt with
  `gen_tiles.py cards`). The card page now stamps the back image URLs with `?v=<mtime>` so a browser can't
  keep showing an old back.

## Earlier: 2026-12-07, before Steph's test order

**Built 2026-12-07 for Steph's test** (managers' meeting changes + Jayce's list):
- **Purposes** (`app.PURPOSES`, 5): Sales – Customer visit / gift, Sales – Trade show / event,
  Sales – Literature & business cards, New hire onboarding, Personal use (Jayce merged visit + gift
  2026-12-08: redundant). Accounting codes Sales → Advertising,
  Personal use → Employee Relations. **The purpose decides the payment and the reverse**
  (`app._order_context`, enforced server-side): Personal use = anniversary credit or own card, swag only,
  never the company card, no reason asked (auto-filled); every other purpose = company card + justification.
  **Personal and company purchases are separate orders**: a personal checkout takes only the swag and the
  cards/documents stay in the cart (`SEPARATE_ORDERS`). Yellow warning when the anniversary credit is picked.
- **Business-card back QR codes** now open the Dec 2026 line cards on mmsinconline.com (Jayce's links, verified
  byte-identical to his files). `gen_card_art.py` swaps the QR in marketing's back art (`LINE_CARD_URLS`);
  `test_cards.py` decodes them. The same two PDFs replaced doc2/doc3 in the Documents store.
- **Every document is 8.5 x 11** on Gelato letter paper: doc1 (was 5.5x8.5) and doc10 (was 10.67x16) refit with
  `tools/fit_to_letter.py`; `gen_doc_pages.py` refuses other sizes and now also writes the thumbnails;
  `test_rules.py` checks every document.
- **Email test mode** `MAIL_REDIRECT_TO` (Jayce: test every email on marketing@ first): set it in Render and
  EVERY email goes only there, subject `[TEST]`, with who it would have gone to. `/admin/mailtest?token=…&send=1`
  sends one sample of each of the 8 email kinds (refuses unless test mode is on). `/health` shows
  `email_test_mode`. **Delete `MAIL_REDIRECT_TO` in Render once the emails are verified**: while it's set,
  managers, accounting and every orderer get nothing (it all goes to the test mailbox).
- **Prices refreshed 2026-12-07** with `tools/refresh_prices.py --write` (Printful catalog + live shipping,
  Printful's own order-cost estimate as a check, Printify product costs). 22 of 37 published items changed,
  all Printful: items ~+2%, first-item shipping +$0.10 to +$0.40 (beanie ap11 also +$0.30, a fee the catalog price
  missed). The 15 Printify items were already exact. Re-run before launch / whenever a vendor reprices.
  Embroidered Printful items (caps ap10/ap21, beanie ap11, backpack ev16) also incur a $6.50 digitization fee
  per order: the personal-card charge includes it (it comes from Printful's estimate); company-card budgets
  count items + shipping only. Sales tax is added by the vendor (receipts say "before sales tax").
- **`tools/check_printful_combos.py`** asks Printful (cost estimate, nothing ordered) whether it accepts every
  size and every colour x logo of every published Printful item, built exactly as a real order. It found:
  the Can Cooler (ev2) "Regular" size refused (the print spec is the Slim's) → now **Slim only**, which is what
  its preview shows; Embroidered Patches (ev10) refused for every combination ("Invalid position" on
  `embroidery_patch_front`) → **unpublished** until fixed (accepted without a position, but then it isn't 1:1
  with the preview). After the fixes: 0 refused.
- `app.py` / `catalog.py` now open the catalogs as UTF-8 (on Windows the default codepage garbled "3″×3″"),
  and `gen_products.py` / `refresh_prices.py` write `swag_catalog.json` as UTF-8 (no `″` churn).

**Jayce wants to launch the week of 2026-12-07; finish line Wednesday 2026-12-02.**

**Apparel is now on PRINTIFY (built 2026-12-01).** Jayce picked 15 styles from a pick-list of real Printify
templates (https://claude.ai/artifact/67DEGNiPdinBFPeLzLg74h): Mercer+Mettle stretch polos (golf-style short
placket), CornerStone snag-proof polo, Port Authority Easy Care button-down with pocket, women's UV Daybreak,
CornerStone duck jacket + vest, Tough Fleece hoodie / job shirt, thermal zip hoodie, Sport-Tek stretch
quarter-zip, soft shell vest, quilted jacket, heavyweight LS pocket tee. Built by `gen_printify.py`; see
"Printify apparel" below. Printful keeps the event goods + caps + tees for launch; its replaced apparel is
unpublished (`gen_printify.py retire`).

**Purchasing rule (unchanged):** every order charged individually to the company card for its exact amount;
no prepaid wallets; zero manual order pushing; preview 1:1 with what's produced.

**Committed + pushed to main 2026-12-01 (Jayce: "commit + push to main"):** site redesign, cards/documents
hardening, one-email approvals, personal-card full-cost charging, work-anniversary credit, Printify apparel,
hire-date tool. NOT yet deployed (Render auto-deploy is still disconnected).

**Waiting on Jayce:**
- Run `tools/set_hire_dates.ps1` (hire dates -> Microsoft 365) for the anniversary credit.
- Render env (`PRINTIFY_API_KEY`, `PRINTIFY_MODE=draft`, `PRINTIFY_SHOP_ID=28479877`) + Manual Deploy (code is
  pushed to main as of 2026-12-01). Then a store test order in draft mode before `PRINTIFY_MODE=live`.
- Printify account: card on file for billing; consider Order approval = manual (we release orders ourselves).

**Local dev:** the venv is `mms-ordering-app/.venv` (gitignored). If missing:
```
python -m venv .venv && .venv/Scripts/python -m pip install flask msal requests stripe reportlab qrcode pillow
```
Keys are in the repo-local `.env` (gitignored): `PRINTFUL_API_KEY`, `GELATO_API_KEY`, `PRINTIFY_API_KEY`,
`PUBLIC_BASE_URL`. `config.py` loads `.env` automatically (real env vars win). Lines are `KEY=value`; an unquoted `  # comment` after the value is ignored (it used to become part of the value).

**Run these before ANY money- or print-related change** (all currently pass; on Windows point
`DATA_DIR` at a scratch folder):
```
python test_print_accuracy.py                                   # offline
DATA_DIR=/tmp/r GELATO_MODE=dry PRINTFUL_MODE=dry python test_rules.py
DATA_DIR=/tmp/b MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_budget.py
DATA_DIR=/tmp/f MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_fulfillment.py   # 99 checks
DATA_DIR=/tmp/a MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_anniversary.py   # 56 checks
DATA_DIR=/tmp/p MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry python test_printify.py      # Printify apparel
DATA_DIR=/tmp/l MAIL_MODE=off GELATO_MODE=dry PRINTFUL_MODE=dry PRINTIFY_MODE=dry python test_launch_safety.py  # vendor recovery, full pricing, mode guard, card prefill
powershell -ExecutionPolicy Bypass -File tools/test_set_hire_dates.ps1                     # hire-date loader
python test_cards.py                                            # business cards: print == preview (needs pymupdf zxing-cpp)
python tools/refresh_prices.py            # live: what vendors charge now vs the catalog (--write to update)
python tools/check_printful_combos.py     # live: Printful accepts every size/colour/logo as ordered (~3 min)
```

### Swag store: shop by category (Jayce, 2026-12-01)
- `/swag` = big category tiles (same family as the hub's front-page tiles), grouped Apparel / Promo swag;
  each tile previews up to 3 real products (`app.STORE_CATS` = slug, title, group, catalog categories, blurb,
  preferred preview items; `_store_cats()` builds them from what's published). Crew Favorites below.
- `/swag/c/<slug>` (and `/swag/c/all`) = that category with a LEFT filter panel (size, colour family, price
  range, embroidered/printed, women's vs men's/unisex) + sort; a drawer on phones. Filters live in the query
  string, so Back from a product restores them. A size filter only matches sizes that exist in a matching
  colour (`sizes_by_color`). With a colour filter on, cards show that colour's preview and link to
  `/swag/product/<id>?color=...`, which opens the product in that colour.
- `templates/_store_tabs.html` = category tabs pinned under the site header on the landing, category and
  product pages (jump anywhere without Back). Every published item must map to a store category — tested.
- Colour families: `branding.colour_family(name, hex)` — the NAME decides (body part before "/"), hex is
  the fallback. Add new vendor colour words to `_FAMILY_WORDS` if one lands in the wrong family.

### Printify apparel (built 2026-12-01) — `printify.py`, `gen_printify.py`, `test_printify.py`
- **One Printify product per catalog item, with the MMS logo baked in per colour.** Catalog
  `fulfillment:"printify"`, `printify:{blueprint_id, print_provider_id (217 = Fulfill Engine), product_id,
  position, scale, variants:{"Colour|Size": variant_id}}`, `fixed_logo:{colour: logo}` (branding returns ONLY
  that logo, so the storefront can't offer a design Printify won't print), `sizes_by_color` (derived at load).
  An order = `{product_id, variant_id, quantity}` → Printify prints exactly what its mockup showed.
- **Previews are Printify's own mockups**, saved as `assets/products/variants/<id>__<colour>__<logo>.jpg`
  (app accepts .png or .jpg). Hero = first colour.
- **Logo per colour (branding contrast rule, MIN 2.0):** embroidered → ONLY the script-only mark (the full
  logo's tagline turns to mush at chest size — seen in Printify's own embroidery preview): red thread
  (`mms_icon_red`) where it reads, else WHITE thread (`mms_icon_white` = the official red file recoloured
  white, shape/alpha untouched; approved by Jayce 2026-12-01; `branding.FIXED_ONLY` keeps it out of the
  Printful pickers). Two-tone colours ("Red/Light Stone") list the TRIM hex first and the BODY last — a
  logo must clear contrast against every listed hex (this once put red thread on a red shirt). printed → red+black on light, red+white on dark, all-white where red fails. Colours where no
  logo reads are DROPPED (printed by `gen_printify.py build`).
- ⚠️ **Printify puts API orders ON HOLD and auto-releases them to production after its approval delay
  (24 h default).** So `PRINTIFY_MODE=draft` creates the order and CANCELS it at once; `live` creates then
  `send_to_production`.
- ⚠️ **For the first few seconds an order is in `cost-calculation` and Printify REFUSES cancel AND release**
  ("Order status does not allow cancellation" — found with the first real test order, 2026-12-01, which was
  then cancelled by hand: Printify order 6b0f3f3bfd8155c1120fc696, status canceled). `_printify_act` polls
  `printify.wait_until_ready` up to 12 s in the request, then keeps trying in a background thread for up to
  4 min, and only then emails ops (`_alert_ops(..., placed=True)`). Verified live: $30.96 polo + $5.79
  shipping, $0 tax on that account.
- **Sequencing in `_fulfill_swag`:** Printify order created first (on hold) → Printful/Gelato/PO
  (`_fulfill_others`) → Printify released (live) / cancelled (draft). If another vendor rejects, the held
  Printify order is cancelled, so a failed checkout never leaves half an order in production.
- ⚠️ **Printify caps a product at 100 enabled variants** (the S608 shirt has 153) → `gen_printify.py` keeps the
  default colour first and drops the rest, reported. **Not every colour × size is stocked** → only real
  combos are offered (`sizes_by_color`, enforced in `_price_items` before anything is ordered).
- Catalog variants are fetched in-stock only; stock changes → re-run `gen_printify.py build <key>` to refresh
  (it replaces the old product and deletes it). `gen_printify.py cleanup --yes` removes leftover
  MMS TEMPLATE/PROBE products (never touches others, e.g. the five August "(pilot)" products).
- Costs (Printify plan as of 2026-12-01, before Premium): embroidered Mercer+Mettle polo $30.96 (S–XL),
  duck jacket $75.18, quarter-zip $41.51; shipping $4.49–$14.89 first item. Printify Premium (~$299/yr)
  takes ~20% off — not purchased.
- **Personal card + Printify items:** with Stripe ON they are refused (`PERSONAL_CARD_VENDORS` is Printful
  only — Printify gives no tax-inclusive quote before an order exists; to add: create on hold → read totals →
  charge → release). Stripe isn't on yet, so launch is unaffected.
- **Blanks / no-logo:** Printful and Printify both refuse blank orders (deferred by Jayce).

### Work-anniversary credit (Jayce, 2026-11-20) — `anniversary.py`
- **Every role** (manager, FSE, employee) gets **$75** (`ANNIV_CREDIT_USD`) on each work anniversary to
  spend on swag: **company card, no manager approval, no personal card, never the FSE budget.**
- **The credit pays the ITEMS** (server-side catalog prices). **MMS covers shipping + sales tax on top,
  even past $75** (Jayce). Items beyond the remaining credit are refused BEFORE anything is placed.
- **Anniversary MONTH, not the exact date** (managers' review 2026-12-03): the credit opens on the 1st of
  the month they were hired in and lasts to the end of that month (`ANNIV_WINDOW_MONTHS`=1; 2 = through
  the end of the next month, which can span New Year). Use it or lose it, across any number of orders.
  No carry-over: each anniversary is its own $75, keyed by the window's start (`2026-11-01`). First one =
  the hire month a year later (hired Dec 20 2025 -> Dec 1-31 2026).
- **Hire dates = Microsoft 365 `employeeHireDate`** (Jayce's choice), read app-only with the existing
  `User.Read.All` (`graph.user_hire_date` / `graph.list_users_hire_dates`; it's only returned when
  `$select`ed), cached 12h per person in `DATA_DIR/hire_dates.json`. ⚠️ **Only works if HR/IT fills that
  field in Entra** — `/admin/anniversaries?token=…` lists everyone missing one (unverified so far).
- Ledger `DATA_DIR/anniversary.json`: `try_spend()` is the ONLY safe way to spend (check + take in one
  file-locked step, `budget._FileLock`); `release()` on vendor rejection.
- Checkout `payment:"anniversary"` → `_place_anniversary_swag()`. It's a personal purchase: swag only
  (cards/documents in the cart are refused with `SEPARATE_ORDERS` and stay in the cart for their own
  company order), purpose auto-filled **"Personal use"**, no reason asked (see "Purposes" below).
  Accounting's receipt is subject-tagged "Anniversary gift" with a green banner. The cart shows a yellow
  "You're using your anniversary credit on these items" warning while it's selected.
- **Emails (daily sweep):** "Happy N-year anniversary — $75, use by <date>" when it opens, and a reminder
  at 7 days left (`ANNIV_REMINDER_DAYS`) if any is unspent. Claimed in the ledger before sending → never
  twice; un-claimed on failure → retried. Triggered by the FIRST `/health` ping of the day
  (`_maybe_sweep`, background thread, `O_EXCL` claim) — the keep-alive workflow now also pings daily
  at 13:30 UTC incl. weekends. `/admin/anniversaries` is a DRY run; `&run=1` sends.
- ⏸️ **`ANNIV_EMAILS` switch — OFF until the official launch (after Steph's test order, Jayce 2026-12-03).**
  Default off: no sweep runs, nothing is emailed AND nothing is marked sent, so setting `ANNIV_EMAILS=on`
  in Render at launch emails everyone whose anniversary month is still open (a reminder only, if ≤7 days
  are left). The credit itself (banner + checkout) works either way. ⚠️ Load hire dates into M365
  (`tools/set_hire_dates.ps1 -Apply`) only AFTER this build is deployed: the older live build has no
  switch and would email people the next morning.
- UI: site-wide green banner + cart option "Anniversary credit — $X left" (never the default, so a
  customer-visit order can't spend someone's gift by accident). DEV: `/setanniv/YYYY-MM-DD`.
- ⏸️ **Deferred by Jayce ("let's come back to this"):** a no-MMS-logo option on every item and more
  gift-style products. Printful's help center says it won't sell blanks, and Printify staff said blanks
  aren't offered — so both need another vendor (Amazon Business Ordering API was the lead: per-order
  stored-card charge + price-cap safeguards, but API access requires applying).

### Hands-off fulfillment (cards + documents, 2026-11-16)
- **Live-verified 2026-11-16:** a real Gelato quote for 250 cards + 25 sheets to Iowa returned $40.83 + $17.50
  printing and 7 carrier methods. `gelato.shipping_options()` turns those into ≤3 choices — **Standard**
  (cheapest ground), **Expedited** (cheapest express), **Fastest** (earliest arrival) — dropping any option
  that is both pricier and slower. The cart shows them as a picker with arrival dates and an order total.
- The pick is sent as `ship_method` and the order uses **exactly** that `shipmentMethodUid`
  (stored on the order as `ship_method_uid`, so an employee's order placed after approval keeps it).
  A pick the fresh quote no longer offers → **409**, never a silent swap.
- **A vendor rejection is never "placed".** `_vendor_ok()` checks every Gelato/Printful response. Print
  rejected → checkout 502, no receipt, `_alert_ops()` emails `OPS_EMAIL`; print goes first so nothing else in
  the cart was touched. Swag failing AFTER print placed → print reported placed, swag reported `failed`,
  `failed_kinds` keeps those lines in the shopper's cart. Same honesty on the approval page.
- **Approvals/rejections/Stripe finalization claim the order atomically** (`_claim()`, `O_EXCL` file in
  `PENDING_DIR`) — 4 simultaneous approve clicks place exactly one order. Budget accrues only after the
  vendor accepts.
- **Durable + private files:** card PDFs → `DATA_DIR/print/` with unguessable names (Gelato downloads them
  after the order is created, so they must survive a spin-down); vendor payload/response →
  `DATA_DIR/orders/`; audit log → `DATA_DIR/orders.csv`. `/files/<name>` now serves **only** `*.pdf` from
  the print dir (it used to expose order JSON + outbox mail with names/addresses).
- **How one cart pays several vendors (verified by trace 2026-11-17):** the cart is ONE list in the
  browser; `/api/checkout` splits it into one order PER VENDOR (`PRNT-…` → Gelato with cards + documents
  together, `SWAG-…` → the swag vendor). The app never takes a company-card payment itself — each vendor
  charges the company card saved in THAT vendor's account when the app submits the order, so a mixed cart
  is 2 card charges and 2 accounting receipts, matched by order ID (our `oid` = Gelato `orderReferenceId`).
  Personal-card swag: the vendor STILL bills MMS's account (no vendor API can charge a different card),
  so the employee first pays MMS via Stripe the FULL cost — see the next bullet. Stripe's payout to MMS
  covers the vendor's charge to the company card.
- **Personal card = the EMPLOYEE pays EVERYTHING, MMS nothing (Jayce, 2026-11-17).** Before charging,
  `_personal_charge()` asks the vendor what it will bill MMS for THIS exact order — Printful
  `POST /orders/estimate-costs` with the same items + address `_printful_parts()` later orders with — and the
  Stripe charge is: items at the vendor's CURRENT price + exact shipping + one-time fees (Printful charges a
  **$6.50 embroidery digitization** on embroidered orders) + the vendor's **sales tax** + the **card
  processing fee**, grossed up (`_card_fee`, `STRIPE_FEE_PCT`/`STRIPE_FEE_FIXED`, default 2.9% + 30c) so
  MMS nets the full vendor charge after Stripe's cut. Each part is its own line on the cart
  (`/api/quote/swag`), on Stripe and on the receipt (`stripe_pay.CHARGE_PARTS`). No full quote from the
  vendor → refused before anything (incl. cards in a mixed cart) is placed; never a guessed amount.
  After the vendor accepts, `_reconcile_personal()` compares its actual charge: **less → the difference is
  refunded to the employee automatically** (idempotent); **more → ops alert** (never re-charge silently).
  Only vendors in `PERSONAL_CARD_VENDORS` (Printful today) qualify — **the Printify build must add a
  full-cost quote (tax included) before it can take personal-card orders.**
  **No Stripe + a live swag vendor → "My own card" is hidden and refused** (`personal_pay_mode()` = `off`);
  the no-Stripe demo path only runs while nothing is live, so it can never be a free order paid by MMS.
- **Gelato surcharges are now in every quoted price:** quotes carry an order-level `carrierSurcharge`
  ($0.40 on every US quote seen) and sometimes `territorySurcharge` (+$7.26 to Alaska) — previously ignored.
- **Sales tax is NOT in our totals** (Gelato and Printify add it where they're registered; MMS is the end
  user, so it normally applies). Per Jayce (2026-11-17) the cart says "Plus sales tax, where the vendor
  charges it." under the order total, and approval emails/receipts carry the same note (`TAX_NOTE`).
- **ONE email per checkout, always (Jayce, 2026-11-17).** The approver gets exactly one approval email
  (`_request_approval` → `_notify_approver`): both vendor orders when the cart used both, or only the one
  vendor's order when it didn't. Two orders share a group key (`APRV-…` record in `PENDING_DIR` with a
  `group` list), so ONE Approve/Reject click places/rejects both (`_members()` claims each). Orders placed
  together get ONE combined accounting receipt (`_send_receipts`) listing each vendor order = each card charge.
- **Personal-card receipts go TO the employee** (it's not reimbursable). Since 2026-12-08 they NO LONGER cc
  accounting (Jayce's call), even though the vendor still bills the company card for those goods (the employee
  repays MMS through Stripe); the archive BCC keeps a copy. Sent only
  after Stripe confirms payment (`_finalize_paid`), or immediately on the no-Stripe demo path. It itemizes every
  part of the charge, any automatic refund, and "Charged to your card" (not the "before sales tax" note).
- ⚠️ **Catalog swag prices are STALE and understate company-card spend** (found 2026-11-17 via live
  estimates): Bella tee $11.69 → $11.92, Richardson 112 $17.89 → $18.25, and company-card totals/budgets
  ignore the vendor's sales tax and the $6.50 embroidery fee. Personal-card charges are unaffected (they use
  the vendor's live numbers). Fix for company cards: re-run `gen_products.py costs`, or price company swag
  from the same live estimate.
- **To be truly zero-touch in production:** `GELATO_MODE=live` in Render (draft orders sit in the Gelato
  dashboard until someone confirms them) and **Gelato Wallet OFF** (Billing → Payment → Wallets) so each order
  charges the saved card directly. `OPS_EMAIL` (defaults to `NOTIFY_EMAIL`) receives failure alerts.

## What this is
A self-service ordering web app for **Miller Mechanical Specialties (MMS)**. Three storefronts feed **ONE shared cart** with a single checkout (like any ecommerce site) — the checkout then splits the order by store for fulfillment and applies the role rules:
- **Business Cards** — personalized, auto-branded card; company card only; printed by Gelato.
- **Documents** — approved MMS/Signal flyers, line cards, sales guides; company card only; max 25 sheets each; printed by Gelato.
- **Swag / Apparel** — 27 published items; fulfilled by Printful (all published items), Gelato (mug, unpublished), or an emailed vendor PO (legacy promo items, unpublished).

Stack: **Python / Flask**, server-rendered Jinja templates, deployed on **Render** with **gunicorn**. Microsoft 365 (Entra) sign-in gates the whole app.

## Repo & deploy — READ THIS FIRST
- **Repo:** `github.com/jt98drummer/mms-ordering-app`, branch `main`.
- **Host:** Render web service `mms-self-service-hub` (id `srv-d92v9nkvikkc73b7q4ng`), free tier.
- **Live URL:** https://mms-ordering-app.onrender.com
- **Start command:** `gunicorn app:app --bind 0.0.0.0:$PORT`
- ⚠️ **Auto-deploy is DISCONNECTED.** Render lost GitHub access (build log: "we don't have access to your repo"); it still clones the public repo on a *manual* deploy but does **not** deploy on push. After every push you must go to the Render dashboard → **Manual Deploy → Deploy latest commit**. To fix permanently: Render → Settings → reconnect the GitHub repo, then Auto-Deploy = On Commit.
- Free tier **spins down after ~15 min idle** (~50s cold start). `.github/workflows/keepalive.yml` pings `/health` every 10 min on weekdays via GitHub Actions (free, no effect on Claude usage) to reduce this.

## Local dev
```
pip install -r requirements.txt
python app.py        # http://localhost:8000
```
- With no `MS_*` creds set, the app runs in **DEV mode**: a synthetic user you can re-role via `/setrole/manager|fse|employee` (handy for testing the two swag storefronts).
- To exercise Printful/Gelato locally, put the real keys in a local `.env` (see `.env.example`). (In the Cowork sandbox those APIs were network-blocked, so only the deployed app could reach them — on your own machine via Claude Code that limitation is gone.)

## Configuration (environment variables — live values live in Render, not the repo)
See `.env.example` for the full list. Key ones:
- **Gelato:** `GELATO_API_KEY`, `GELATO_MODE` = `dry|draft|live` (**currently `draft`**), `CARD_PRODUCT_UID`, `FLYER_PRODUCT_UID`.
- **Printful:** `PRINTFUL_API_KEY`, `PRINTFUL_MODE` = `dry|draft|live` (**currently `draft`**). Store id is auto-resolved from the account token.
- **Microsoft 365 / Entra:** `MS_TENANT_ID`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET`. Sign-in turns on only when all three are set. App-registration needs: redirect URI `https://mms-ordering-app.onrender.com/auth/callback`; delegated `User.Read`; **application** `Mail.Send` + `User.Read.All` (admin-consented); App Roles `Manager`/`FSE`/`Employee`.
- **Failure alerts:** `OPS_EMAIL` (defaults to `NOTIFY_EMAIL`) — emailed whenever a vendor rejects an order, so nothing fails silently.
- **Routing/email:** `ACCOUNTING_EMAIL` (default `accounting@mmsinconline.com`), `NOTIFY_EMAIL`, `ESCALATION_EMAIL`, `VENDOR_EMAIL` (**not set → emailed POs won't send until you add it**), `ARCHIVE_EMAIL` (optional receipt BCC).
- **SharePoint audit (built, inactive):** `SP_SITE_ID`, `SP_LIST_ID` (needs a `Sites.Selected` app permission + a list).
- **Stripe (personal-card swag checkout — built):** `STRIPE_SECRET_KEY` (setting it turns the real charge ON; unset → personal card stays in demo mode), `STRIPE_WEBHOOK_SECRET` (`whsec_…`, required to trust the webhook), `STRIPE_PUBLISHABLE_KEY` (unused server-side — hosted Checkout). Test vs live is the key prefix (`sk_test_`/`sk_live_`); no separate mode flag. Webhook URL: `<PUBLIC_BASE_URL>/api/stripe/webhook`, event `checkout.session.completed`. `STRIPE_FEE_PCT`/`STRIPE_FEE_FIXED` (2.9 / 0.30) = the card fee passed to the employee. The same Stripe key also issues the automatic over-quote refunds.
- **Budgets & limits (rules rewritten 2026-07-31):** **Employees** need manager approval for EVERY company-card order (cards, documents, swag) — no budget, no spend tracking. **FSEs** need no approval for cards/documents and have a `FSE_BUDGET_USD`=250 swag budget per 2-month calendar period; an order that would exceed the remainder goes to their manager. **Managers** need no approval and have no budget. `EMPLOYEE_BUDGET_USD`=0 means "no budget" (employees are gated by approval instead, so nothing accrues for them). Business-card qty per order: `CARD_MAX_QTY_EMPLOYEE`=100, `CARD_MAX_QTY_FSE`=500 (FSEs **and managers**). `DOC_MAX_QTY`=25 per document. Personal card is available for **swag only** and bypasses approval (NOT reimbursable); cards/documents are always company card. Per-user spend lives in `budget.py` under **`DATA_DIR`** (set to the mounted Render disk `/var/data` — verify with `/admin/budget`).
- **`ADMIN_TOKEN`** (default `mms-discover`) gates the `/admin/*` diagnostics: `/admin/gelato`, `/admin/printful`, and `/admin/budget` (confirms the live budget store path + writability, i.e. that the persistent disk is mounted; `&detail=1` adds per-user spend). ⚠️ Change `ADMIN_TOKEN` from the default in Render since the repo is public.
- **`ROLE_PREVIEW_EMAILS`** (default `jtomlin@mmsinconline.com`) — comma-separated allowlist of signed-in users who get a **private role-preview toggle** (FSE / Employee / Manager) in the top bar to verify the non-FSE safety net. Gated on the real email; a session `role_override` drives `auth.current_user()`'s effective role only for these users (no-op for everyone else). Reset via `/setrole/reset`.

## How ordering + approvals work
- **Cards / Documents:** added to the SHARED cart (no per-store checkout any more), company card only. Receipt auto-emailed to `ACCOUNTING_EMAIL` via Microsoft Graph with orderer/qty/price/purpose/justification. Business-card **qty per order is capped by role** (employee 100 / FSE **and manager** 500), enforced server-side in the checkout + the qty dropdown in `cards.html`. Order context (purpose / for-whom / justification) and the shipping address are collected ONCE in the cart.
- **Swag storefront (ecommerce-style):** `/swag` shows only **published** items (`published:true` in `swag_catalog.json` — currently 27: 12 apparel (incl. WOMEN'S polo + tee, long sleeve, 2 quarter-zips) and 15 tradeshow/event items ev1-ev9 (stickers, koozie, magnet, insulated + stainless tumbler, water bottle, journal, mouse pad, golf towel); the mug and the old vendor promo items stay in the catalog but unpublished) as **preview-only** cards (image, name, price, colour dots) that link to a **product detail page** `/swag/product/<id>` (route `swag_product`, `templates/product.html`). ALL customization lives on the PDP: colour swatches, size, and a colour-aware **logo picker**, with a large hero image that **swaps to the exact pre-rendered colour×logo mockup in real time**. Add-to-cart happens on the PDP. Pre-rendered combos live at `assets/products/variants/<id>__<colour-slug>__<logo-key>.png` (see `gen_products.py variants`); `app.py` builds each item's `img_variants` map from the files that exist.
- **Real costs (item vs shipping) — shown everywhere:** each Printful item's `price` (base size), `price_by_size` (2XL+ genuinely costs more), `ship_first` and `ship_addl` are pulled from the live Printful catalog + a real shipping quote and frozen by **`python gen_products.py costs`**. The storefront, PDP (live per size/qty) and cart all show *item cost + estimated shipping = total MMS pays*. `app.item_unit_cost()` prices the chosen size and `app.estimate_shipping()` mirrors Printful's model (highest first-item rate + additional per extra unit). **The budget is charged goods + shipping** (both are company money). ⚠️ Old prices were guesses and understated reality — the UA polo was listed $28 but costs $50.95. Re-run `costs` whenever Printful pricing changes.
- **Cards / Documents show REAL cost + shipping + delivery** via `gelato.quote_summary()` and `/api/quote/print` (needs `GELATO_API_KEY` and a non-dry `GELATO_MODE`). The orderer **picks the shipping speed** from the quote's options (see "Hands-off fulfillment" above); with no pick, the cheapest method of `SHIPMENT_METHOD`'s type is used. Receipts carry the real total. All three stores share ONE cart (localStorage `mms_cart_v3`) whose button lives in the **site header** (the Nov 2026 redesign moved it there); `show_cart` only gates the swag budget bar.
- **Swag:** cart + role-aware **budget** checkout (`budget.py`). Company-card orders place immediately while the user is within their 2-month budget (FSE $250 / employee $100); an order that would exceed the remaining budget routes to the manager for one approval, then places. **Money integrity:** the order total is recomputed server-side from `swag_catalog.json` (`_price_items()` — the client's price/name is never trusted; unknown/unpublished items and invalid colour/size/qty are rejected), and the budget is taken via the atomic `budget.try_reserve()`. **Managers are unlimited.** Spend accrues per user on every placed *and* approved company-card order (personal-card + manager orders never accrue). A budget bar (remaining $ + reset date, or "no limit" for managers) shows on every swag page via `base.html`. Personal card requires a "NOT reimbursable" acknowledgment; its receipt is emailed to the employee only; no self-approval. Approvals happen on the approver's `/approvals` page (see START HERE); the old `/approve/...` links only redirect there.
- **Personal-card Stripe flow** (`stripe_pay.py`): when `STRIPE_SECRET_KEY` is set, the personal-card path saves the order as `awaiting_payment` and returns a Stripe **hosted Checkout** URL (no card data touches the app). Fulfillment (`_fulfill_swag`) fires only after payment is confirmed, via `_finalize_paid()` — which is **idempotent** and reached two ways: the `checkout.session.completed` webhook (`/api/stripe/webhook`, signature-verified) and a server-side session re-fetch on the success return (`/swag/pay/return`). Cancel → `/swag/pay/cancel`. With no key set, the path falls back to the original demo behavior (places directly, nothing charged).
- **Fulfillment routing** comes from each item's `fulfillment` field in `swag_catalog.json`:
  - `printful` → apparel; `_fulfill_swag()` resolves the variant by color/size and creates a Printful order. Embroidery items (`decoration:"embroidery"`) automatically add a `thread_colors` option.
  - `gelato` → mug (`sw2`) + tote (`sw4`).
  - `vendor` → emailed PO to `VENDOR_EMAIL` (outerwear, FR, hi-vis, promo items).

## Product mappings (in `swag_catalog.json`, verified against live catalogs)
Chosen from MMS's actual buying history (Image Solutions / Fineline decorators; Port Authority polos; Carhartt/North Face outerwear; FR = Bulwark).
- **Printful product IDs:** tee `ap3`=71 (Bella+Canvas 3001) · hoodie `ap8`=146 (Gildan 18500) · crewneck `ap9`=145 (Gildan 18000) · performance polo `ap1`=766 (Under Armour Tech) · cotton polo `ap2`=340 (Port Authority K500) · cap `ap10`=422 (**Richardson 112**) · beanie `ap11`=637 (Richardson 146R cuffed).
- **Gelato UIDs:** mug `sw2` = `mug_product_msz_11-oz_mmat_ceramic-white_cl_4-0` (blue for navy) · tote `sw4` = `bag_product_bsc_tote-bag_bqa_clc_bsi_std-t_bco_natural_bpr_4-0` (black for navy).
- **Vendor PO (Printful can't make these):** softshell `ap5`, quarter-zip `ap6`, vest `ap7` (Carhartt/North Face), hi-vis tee `ap4`, all `sw` promo items (tumbler, water bottle, backpack, cooler, tech, pens, koozie, keychain).
- **Logos + colour-aware logo picker (`branding.py`):** four MMS brand-guide variants in `assets/print/` (scalable vectors in `assets/print/vector/`): `mms_red_black.png` (light garments), `mms_red_white.png` (dark), `mms_white.png` (dark / all-white), `mms_icon_red.png` (icon, no text). `branding.py` maps a garment colour → tone (light/dark/red) → the logo options the storefront offers, and provides the print-file URL + embroidery thread palette per logo. The swag store lets the shopper **pick a logo per item** (only ones that suit the colour, with a live on-garment swatch); the choice rides through cart → checkout → `_fulfill_swag()` (Printful/Gelato print file + threads, and the vendor PO line) and onto the receipt. `printful.logo_url_for()` now delegates to `branding`.

## Verified working (July 2026, in DRAFT — nothing charged)
- DTG apparel: Bella 3001 tee → Printful draft order created.
- Embroidery: Richardson 112 cap (white thread) → Printful draft order created.
- Gelato: 11oz ceramic mug → Gelato draft order created.
Draft = orders appear in the Printful/Gelato dashboards for review; not produced or charged until confirmed or until modes are flipped to `live`.

## Gotchas / lessons
- **Manual deploy required** (auto-deploy off) — see above.
- Printful catalog: `GET /products?limit=>100` returns HTTP 400; use a plain `GET /products` (returns all ~511). Variants: `GET /products/{id}`.
- **Embroidery orders: the thread option id is PLACEMENT-SPECIFIC** — `thread_colors_chest_left` (polos), `thread_colors_front_large` (cap), plain `thread_colors` (beanie). Sending the generic id where a namespaced one is required is a hard 400 ("option is missing or incorrect"). Frozen per item as `printful.thread_option` by `gen_products.py printspec` (discovered via `printful_mockups.thread_option_for`).
- **Printful accepts only a fixed 15-colour thread palette** (`branding.PRINTFUL_THREADS`). MMS brand red #C8102E is NOT orderable — `branding.printful_threads()` snaps it to the nearest allowed thread (#CC3333). Sending an unlisted hex is a hard 400.
- **`resolve_variant()` must match colours exact-first.** Printful has two-tone colours ("Heather Grey / Black", "Black / Charcoal"). A loose substring match in the WRONG direction (variant colour inside the request) once made the variant "Black" satisfy "Heather Grey / Black" — i.e. ship the wrong-colour cap. Order: exact → alias → request-substring-of-variant only. Validate with the strict check (resolved variant's colour/size must equal what the catalog asked for).
- ⚠️ **Check US shippability before adding a Printful product.** Some are region-locked: AS Colour 4008 (the obvious women's tee pick) ships to **Australia/New Zealand only** and 400s on a US shipping quote. `gen_products.py costs` surfaces this as `ship $None` — never publish an item whose shipping quote failed.
- **No self-serve API vendor sells custom pens / stress balls / pop-sockets / phone wallets.** Printful, Printify, Gelato and Prodigi are print-on-demand only. Printify has no mockup endpoint (breaks the 1:1 rule), Printfection's API cannot place orders, SwagUp only mocks up AFTER an order request, and Safsira (which does have a real pre-order mockup endpoint, `GET /v1/catalog/mockups/`) gates access behind industry approval. Those items must go through the emailed-PO `vendor` route with supplier-supplied imagery.
- Printful vs Gelato use different recipient shapes — see `printful.create_order()` and `gelato.build_order_payload()`.

- ⚠️ **`gen_products.py variants` only renders PUBLISHED items** — `build_variants()`
  filters on `it.get("published")` before doing any work. If you add an item as
  `published:false` intending to render mockups first and publish after, it renders
  **nothing, prints a success line, and exits 0**. Set `published:true` first, render,
  then unpublish anything whose mockup came out wrong. (`costs` and `printspec` have
  no such filter — they process every Printful item.)

### Gelato as an APPAREL vendor (verified live 2026-08-03)
Gelato is NOT just the mug/tote vendor — its `apparel` catalog is 216 styles / 953
colours / ~465k SKU rows, incl. a `jacket-and-vest` and a `pants` category, and
manufacturers Nike, TravisMathew, Sport-Tek, Team 365, Under Armour, Champion.
**Most of the good stuff is region-locked out of the US.** What actually survives a
US check:
- ✅ **US-available:** Sport-Tek ST650 polo ($37.90, 18 colours, XS–**6XL**), Nike 267020
  polo ($65.80), TravisMathew tm1mw452 quarter-zip ($87.34), Nike nkbq5231 tee ($30.39)
  — **all DTF chest print, NO embroidery** — plus embroidered **headwear**
  (beanies / dad / snapback / trucker: Flexfit, Yupoong, Atlantis, AS Colour).
- ❌ **NOT US-available:** every `jacket-and-vest` style (all 8 are SOL'S), and every
  SOL'S embroidered polo. Of 37 embroiderable styles sampled, only 14 are US-available
  and they are essentially all hats. **Printful remains the only embroidery vendor for
  adult garments.**
- ⚠️ **A USD price does NOT mean it ships to the US.** The SOL'S jackets happily quote
  $44–68 in USD and are `unavailable` in US-CA. Only
  `POST product.gelatoapis.com/v3/stock/region-availability` proves it. Its `products`
  field takes a list of **plain UID strings** — a list of `{"productUid": …}` objects
  is a hard 400. Same class of trap as the AU/NZ-locked AS Colour tee.
- ⚠️ **Gelato's Product API blocks urllib's default User-Agent** with a Cloudflare
  `error code: 1010`. Always send a `User-Agent` (as `gelato._headers()` does).
- **Mockups/proofs DO exist, but only via templates.** There is no standalone mockup
  endpoint (`/v1/mockups`, `/v3/mockups` and `mockup.gelatoapis.com` are all dead).
  The route is: author a template in the Gelato dashboard → `GET
  ecommerce.gelatoapis.com/v1/templates/{id}` → per-variant `productUid` +
  `previewUrl` (signed S3). Those are vendor-rendered with OUR print file, so they
  satisfy the 1:1 rule better than compositing locally. The same `GELATO_API_KEY`
  authenticates the ecommerce API (`/v1/stores` returns 200). Templates cannot be
  created via API — that step is manual, once per product.
- ⚠️ **Gelato apparel needs a PLACEMENT-specific file `type`.** `app.py`'s gelato
  branch currently sends `{"type": "default"}`, which is fine for the mug but wrong for
  a garment with a `chstl` (chest-left) print area — the same auto-fit failure mode as
  Printful's `{"type":"default"}`. Freeze a `gelato.print_placement` per item and send
  it; validate against the product's `contentAreas` geometry.
- `git` operations failed on the Cowork Windows-mounted folder; clone into a native path to work. (Not an issue in Claude Code on your machine.)

## Open / remaining work
Ordered by what matters. Items completed in earlier sessions were removed from this
list once verified — the behaviour they added is documented in the sections above.

### Waiting on Jayce
0. **Fill in hire dates in Microsoft 365** (Entra → user → Properties → Employee hire date) for the
   anniversary credit, then check `/admin/anniversaries?token=…` for anyone missing. Confirm with
   accounting/payroll how the $75 anniversary gifts are treated for tax.
1. **Pick products from the pick-list** (see START HERE) — then add them following the flow in that section.
2. **Deploy the pending commits** — Render → Manual Deploy → Deploy latest commit.

### Config / ops (no code needed)
3. **Rotate `ADMIN_TOKEN`** in Render — still the default `mms-discover`, and the repo is PUBLIC, so anyone could hit `/admin/budget?...&detail=1` and read per-user spend.
4. **Set `VENDOR_EMAIL`** so emailed vendor POs actually send (code reads it; unset = silently no PO). Optionally `ARCHIVE_EMAIL` for a durable receipt BCC.
5. **Reconnect Render ↔ GitHub** so auto-deploy works again (Settings → reconnect repo → Auto-Deploy: On Commit). Removes the manual-deploy step from every change.
6. **Go live when ready:** flip `PRINTFUL_MODE` and `GELATO_MODE` from `draft` to `live`. Nothing is produced or charged until then.
7. **Activate Stripe** (personal-card swag) — set `STRIPE_SECRET_KEY` + `STRIPE_WEBHOOK_SECRET`, create the webhook (`/api/stripe/webhook`, `checkout.session.completed`). Built and tested; dormant until keys exist.
8. **SharePoint audit list** — `graph.log_to_sharepoint()` is built and gated; needs a `Sites.Selected` app permission, the list created (columns in `.env.example`), and `SP_SITE_ID`/`SP_LIST_ID` set.

### Product decisions Jayce may want to revisit
9. **Adidas quarter-zip `ap14` costs $61.20** — one item eats a quarter of an FSE's $250 budget. Consider dropping it, or raising the budget.
10. **Stainless tumbler `ev5` logo is 7.1" tall** (fills the body). Deliberately bold; easy to reduce via `printful.print_fill`.
11. **Apparel front prints sit at 7.7"/9.0"**, not their 12"/14" maximum — a deliberate choice so the tee isn't a full-front print. Say the word to enlarge.
12. **Mug `sw2` is unpublished** — Printful's stand-ins (prod 19/403) are white-bodied mugs, so the wide logo clips on the angled mockup and a "Navy" mug has no coloured print area. Needs real Gelato mug photos before republishing.
13. **Tote `sw4` is unpublished** at Jayce's request (he didn't want it in the store). Real Printful mappings intact if wanted back.

### Known hard limits (don't re-research — already exhausted)
14. **Pens, stress balls, pop-sockets, phone wallets, keychain lights cannot be ordered through ANY self-serve API.** Printful/Printify/Gelato/Prodigi are print-on-demand only; Printify has no mockup endpoint (breaks the 1:1 rule); Printfection's API can't place orders; SwagUp only mocks up after an order request; Safsira has the right API but gates access behind industry approval. These must go through the emailed-PO `vendor` route with supplier-supplied photos. See the Gotchas section.
15. **Budget durability depends on the Render disk.** `DATA_DIR=/var/data` is mounted and verified. A disk binds the service to ONE instance — that's what makes `budget.py`'s file lock sufficient. **Never enable autoscaling / multiple instances without moving the spend store to a database first**, or concurrent orders can overspend. At 65 employees this is nowhere near a concern.
16. **Cards/documents costs are real but per-order**, quoted live from Gelato at checkout; there is no frozen per-item price for them like swag has.

## File map
- `app.py` — routes, per-store checkout, swag storefront + `swag_product` PDP route (`/swag/product/<id>`), per-item `img_variants` map, `_fulfill_swag()` dispatch, `_finalize_paid()` (Stripe), `/admin/*` discovery + `/health`.
- `config.py` — all env-var config + caps.
- `auth.py` — MSAL M365 sign-in; `graph.py` — Graph mail + SharePoint; `printful.py` — Printful client + `resolve_variant()` (logo helpers delegate to `branding`); `gelato.py` — Gelato client; `stripe_pay.py` — Stripe hosted-Checkout client + webhook verify (personal-card swag).
- **Business cards (new brand design, 2026-12-03)** — `card_render.py` draws each person's name / title /
  email / phone + contact QR (navy, vCard) on marketing's design (`assets/cards/front_blank.png`) at 600 dpi,
  INCLUDING the design's 0.125 in bleed; the card-page preview and the print file are both cut from that one
  image. Font = Raleway (`assets/fonts/Raleway-Variable.ttf`, SIL OFL), positions/sizes/weights copied from
  `assets/cards/source/front.pdf` (`card_render.FIELDS`, `QR_BOX`); a long name/email shrinks instead of running
  into the QR. Backs: `assets/cards/back_<kind>.png` (print) + `assets/backs/<kind>.png` (preview).
  `card_engine.py` builds Gelato's 2-page PDF: 3.5 x 2 in + 4 mm bleed, exactly 600 dpi (2289 x 1389 px; the
  last 0.8 mm of bleed extends the art's edge colours). **New design:** replace the 4 PDFs in
  `assets/cards/source/` (3.75 x 2.25 in each, sample person "John Doe" on the front), run `python
  gen_card_art.py` (needs pymupdf; build-time only), compare its printed numbers with `card_render.FIELDS` /
  `QR_BOX`, then `python gen_tiles.py cards` and `python test_cards.py`. ⚠️ The back QR codes come from
  marketing's files; `test_cards.LINE_CARDS` pins where each one goes.
- `branding.py` — the 4 MMS logo variants and a **contrast-driven** logo picker: each logo declares its ink colours and is only offered when EVERY ink clears `MIN_CONTRAST` (2.0) against the garment's REAL hex. ⚠️ Always use `item_logo_options()/item_valid_logo()/item_hex()` (item-aware) — the same display name is a different physical colour per product ("Grey" = #5c5e5d on the UA polo, #cececc on the Bella tee), so deciding from the name alone puts a white logo on a near-white garment. Real hexes are frozen per item as `color_hex` by `gen_products.py printspec`. Also holds print-file URLs and embroidery thread palettes, print-file URLs, embroidery thread palettes, and colour chips (single source of truth for the logo picker + fulfillment).
- `anniversary.py` — work-anniversary credit: window math, locked ledger (`try_spend`/`release`), hire-date cache, the daily email `sweep()`. `test_anniversary.py` covers it.
- `mail_design.py` — the ONE layout every email uses (blocks: tiles, facts, quote, note, items, costs, buttons,
  hero, big_amount, steps; `page()` wraps them). Build an email with `m = Mail()`, add pictures via
  `m.picture(key, make_bytes)`, return `{subject, html, images, to, cc, bcc}` and send with `app._send()`.
  Escape anything a person typed with `md.esc()`. Never use brand red for emphasis (test_rules checks).
  `gen_email_art.py` draws the anniversary banners into `assets/email/`. The email builders live in `app.py`
  (`_approval_message`, `_rejection_message`, `_receipt_message`, `_ops_message`, `_sample_messages`).
- `budget.py` — per-user swag budget: bimonthly calendar periods, per-role amounts, and the spend store. **`try_reserve()` is the only safe way to spend** — it check-and-accrues in ONE file-locked step (gunicorn runs multiple workers, so a plain `spent()` then `add_spend()` would let concurrent orders overspend). `release()` refunds a reservation if fulfillment fails; `add_spend()` (locked) is for manager-approved over-budget orders. Writes are fsync'd + atomically replaced.
- **Print accuracy (preview == printed garment):** each Printful item's `printful.print_placement` + `printful.print_position` in `swag_catalog.json` are **frozen** by `gen_products.py printspec` using `printful_mockups.print_spec()` — the same values the storefront mockups were rendered with — and `_fulfill_swag()` sends exactly those on the order. ⚠️ Never send `{"type":"default"}` with no position: Printful then auto-fits the artwork to the WHOLE print area (a 12" tee print where the preview showed 7.7"). Print size per item is `printful.print_fill` (fraction of the print-area width) and was maximised against Printful's real limits. ⚠️ **Cylinders (tumblers/bottle) cannot grow horizontally** — their `default` print area spans the FULL circumference, so a wide logo curves off the visible face and clips. They instead use a **vertical logo** (`print_style:"vertical"` + `logo_rotate:true`) sized by print-area HEIGHT, printed from the pre-rotated files in `assets/print/rot/` (regenerate with the rotate snippet in gen_products history; `branding.item_logo_url()` returns the rotated path so the ORDER and the mockup use the same file). Non-garment goods also set `printful.print_style` in the catalog (`flat` sticker/magnet/mouse pad, `wrap` tumbler/bottle, `cover` journal/towel, `front` tote) because Printful's `default` placement alone can't distinguish a mug wrap from a flat mouse pad. Re-run `printspec` if placements change, and `python test_print_accuracy.py` to verify.
- `test_print_accuracy.py` — 302 offline assertions that the order payload's placement/position/logo/threads match the previewed spec for every published colour×logo combo.
- `test_budget.py` — **run this before changing anything money-related**: `DATA_DIR=/tmp/bt MAIL_MODE=off python test_budget.py`. 30 assertions covering price tampering, invalid/unpublished items, exact budget boundaries, concurrent orders, per-person isolation, approval attribution + double-approval, personal card, refund-on-failure, and period rollover.
- `catalog.py` + `data_catalog.json` — documents; `swag_catalog.json` — apparel/swag + fulfillment mappings + `image` per item.
- **Document pages (2026-12-03)** — every document has its own page, `/documents/<id>` (`templates/document.html`):
  each page of the PDF shown large (click to zoom, Front/Back switcher on 2-page docs), paper spec, quantity,
  Add to cart. The library cards and the Trending slides link there (the old add-to-cart drawer is gone). Page
  images are pre-rendered by `python gen_doc_pages.py` (needs pymupdf, build-time only) into `assets/docs/<id>_p<N>.jpg`
  + `assets/docs/pages.json`. ⚠️ **Re-run it whenever a PDF in `assets/flyers/` is added or replaced**, or the page
  shows the old artwork. `/flyerpdf/<id>` must stay public: Gelato downloads the print PDF from it.
- **Stale-CSS guard:** `base.html` loads `style.css` / `app.js` as `?v=<file mtime>` (`static_v()`), and tiles
  use `asset_v()`, so a deploy can't leave someone on an old stylesheet. Use these helpers for any new static link.
- **Store layout:** the swag store tabs render in `{% block subnav %}` (directly under the header, above the
  budget / anniversary bars). Tile frames are `aspect-ratio:2/1` to match the 1000x500 tile art; don't change one
  without the other or the tiles crop. Category filters are coloured chips per group (`.fgroup.g-size|color|price|deco`).
- ⚠️ The **tote (`sw4`) is unpublished** at the customer's request (they didn't want it in the store); it stays in the catalog with real Printful mappings if it's ever wanted back.
- `gen_swag_tile.py` — rebuilds the homepage Swag tile from REAL product mockups (higher-res border flood-fill cutout, eroded + feathered so there is no jagged white rim; keeps white logo strokes, clears enclosed holes). Uses the official RED icon-only mark from `mms_icon_red.png` (script, no tagline; only transparent margins trimmed) — never typed text, never cropped — and auto-fits the strapline so it can't run under the products. Re-run after adding/re-rendering products.
- `gen_products.py` — image generator: `fallback` (PIL silhouettes), `printful` (per-item hero mockups), and **`variants`** (pre-render every colour×logo combo → `assets/products/variants/`, batched by logo; `MOCKUP_SRC` covers the Gelato mug/tote via Printful imagery); `printful_mockups.py` — Printful Mockup Generator client (printfiles → placement/position → create-task/`generate_multi` → poll → download; 429 backoff).
- `templates/` (incl. `swag.html` = preview storefront, `product.html` = product detail page, `document.html` = document page), `static/`, `assets/` (`assets/print/` = logos + `vector/`, `assets/products/` = hero images + `variants/` = colour×logo mockups, `assets/tiles/` = homepage banners), `.github/workflows/keepalive.yml`.
