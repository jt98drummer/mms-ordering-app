"""How every email the app sends looks (Jayce, 2026-12-08: "organized and visually
designed around gathering the information quickly so people don't have to navigate text").

One layout for all of them, read top to bottom in seconds:
    MMS logo -> gold stripe -> navy band: a chip saying what the email IS
    ("Approval needed", "Not approved", ...) and a headline with the number that
    matters -> short label/value facts -> the products WITH pictures -> one button.
Colours are the business card's: navy band, gold stripe. Red appears only in the
logo, and on the one email that really is an alarm (a vendor refused an order).

Email clients are not browsers. Outlook for Windows draws email with Word, so this
is table layout with inline styles: no flex/grid, no background images, buttons
are table cells. Pictures travel INSIDE the email as inline (cid:) attachments,
which Outlook shows without "click here to download pictures" and which survive
forwarding. `Mail` collects them; graph.send_mail(images=...) attaches them.
Every value that came from a person (names, justifications) goes through esc().
"""
import html as _html
import io
import os
import re

from PIL import Image

NAVY = "#1D2D3B"      # the card's navy band
GOLD = "#ECCC1F"      # the card's gold stripe
INK = "#1F2A35"
MUTED = "#5F6B76"
LINE = "#E3E7EB"
SOFT = "#F5F7F9"
PAGE = "#EEF1F4"
GREEN = "#2E7D32"
FONT = "'Segoe UI',Helvetica,Arial,sans-serif"
WIDTH = 600           # the email's width
INNER = 544           # content width inside the 28 px side padding

# chip: (background, text)
CHIPS = {
    "approval": (GOLD, NAVY),
    "placed": ("#D7EFDC", "#1B5E2B"),
    "declined": ("#E2E7EC", "#33404B"),
    "gift": (GOLD, NAVY),
    "receipt": ("#E2E7EC", "#33404B"),
    "alert": ("#C8102E", "#FFFFFF"),
}

HERE = os.path.dirname(os.path.abspath(__file__))
# The logo at the top of every email follows the store's logo edition (branding.EDITION):
# the 75th-anniversary logo during 2027, the standard MMS logo otherwise.
import branding                                                    # noqa: E402
LOGO_FILE = os.path.join(HERE, "assets", "print",
                         {"75th": "mms75_red_black.png"}.get(branding.EDITION, "mms_red_black.png"))


def esc(s):
    return _html.escape("" if s is None else str(s), quote=True)


# ---------------- pictures ----------------
def _flat(img, bg=(255, 255, 255)):
    img = img.convert("RGBA")
    out = Image.new("RGB", img.size, bg)
    out.paste(img, mask=img.split()[3])
    return out


def jpeg_box(img, w, h, q=86):
    """img fitted inside w x h (never cropped, never stretched) on white, as JPEG."""
    img = _flat(img)
    img.thumbnail((w, h), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    canvas.paste(img, ((w - img.width) // 2, (h - img.height) // 2))
    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=q, optimize=True)
    return buf.getvalue(), "image/jpeg"


def jpeg_width(img, w, q=86):
    """img scaled to width w, as JPEG."""
    img = _flat(img)
    img = img.resize((w, round(w * img.height / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=q, optimize=True)
    return buf.getvalue(), "image/jpeg"


def box_from_file(path, w, h):
    """The picture file at `path` fitted in w x h (JPEG), or None if there's no such file."""
    if not path or not os.path.isfile(path):
        return None
    with Image.open(path) as im:
        return jpeg_box(im, w, h)


def png_file(path):
    with open(path, "rb") as f:
        return f.read(), "image/png"


_logo = {}


def logo_png():
    """The official MMS logo (red script, black name), cropped to its ink, on white."""
    if "png" not in _logo:
        im = Image.open(LOGO_FILE).convert("RGBA")
        im = im.crop(im.split()[3].getbbox())
        im = _flat(im)
        im = im.resize((400, round(400 * im.height / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        _logo["png"] = (buf.getvalue(), "image/png", im.height * 200 // 400)
    return _logo["png"][:2]


def logo_height(width=200):
    logo_png()
    return _logo["png"][2] * width // 200


class Mail:
    """One email being built: hands out cid: URLs for its pictures, making each once."""
    MAX_PICTURES = 30                 # keeps any email far below Graph's 4 MB message limit

    def __init__(self):
        self.images = []              # [{"cid", "name", "type", "bytes"}] -> graph.send_mail(images=)
        self._keys = {}

    def picture(self, key, make):
        """cid: URL for the picture make() returns as (bytes, mime), or None if it can't be made."""
        if key in self._keys:
            return self._keys[key]
        url = None
        if len(self.images) < self.MAX_PICTURES:
            try:
                res = make()
            except Exception:
                res = None
            if res:
                data, mime = res
                cid = "img%d@mms" % (len(self.images) + 1)
                name = (re.sub(r"[^a-z0-9]+", "-", str(key).lower()).strip("-")[:40] or "image")
                self.images.append({"cid": cid, "type": mime, "bytes": data,
                                    "name": name + (".png" if mime == "image/png" else ".jpg")})
                url = "cid:" + cid
        self._keys[key] = url
        return url


# ---------------- building blocks (each is one row of the email's white card) ----------------
def _row(inner, pad="0 28px"):
    # class "r": the phone media query in page() trims the 28px side padding
    return '<tr><td class="r" style="padding:%s">%s</td></tr>' % (pad, inner)


def spacer(h=20):
    return '<tr><td height="%d" style="height:%dpx;font-size:0;line-height:0">&nbsp;</td></tr>' % (h, h)


def text(s, size=15, colour=INK, weight=400, align="left", pad="0 28px 14px"):
    """A paragraph. `s` is HTML: escape anything a person typed before passing it."""
    return _row('<div style="font-family:%s;font-size:%dpx;line-height:1.55;color:%s;font-weight:%d;'
                'text-align:%s">%s</div>' % (FONT, size, colour, weight, align, s), pad)


def heading(title, right=""):
    """A section title with an optional muted note on the right (e.g. the order number)."""
    r = ('<td align="right" style="font-family:%s;font-size:12px;color:%s;padding:0 0 8px">%s</td>'
         % (FONT, MUTED, right)) if right else ""
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0" '
                'style="border-bottom:2px solid %s"><tr><td style="font-family:%s;font-size:12px;font-weight:700;'
                'letter-spacing:1px;text-transform:uppercase;color:%s;padding:0 0 8px">%s</td>%s</tr></table>'
                % (NAVY, FONT, NAVY, title, r), "8px 28px 4px")


def tiles(cells):
    """Up to 3 boxes side by side: [(label, value, small note)]. The quick-read numbers."""
    tds = []
    for n, c in enumerate(cells):
        label, value = c[0], c[1]
        note = c[2] if len(c) > 2 else ""
        if n:
            tds.append('<td width="10" style="width:10px;font-size:0">&nbsp;</td>')
        tds.append('<td valign="top" bgcolor="%s" style="background:%s;padding:12px 14px;border-radius:8px">'
                   '<div style="font-family:%s;font-size:11px;letter-spacing:.8px;text-transform:uppercase;'
                   'color:%s;font-weight:700">%s</div>'
                   '<div style="font-family:%s;font-size:18px;line-height:1.3;color:%s;font-weight:700;'
                   'padding-top:4px">%s</div>%s</td>'
                   % (SOFT, SOFT, FONT, MUTED, label, FONT, INK, value,
                      ('<div style="font-family:%s;font-size:12px;color:%s;padding-top:2px">%s</div>'
                       % (FONT, MUTED, note)) if note else ""))
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0">'
                '<tr>%s</tr></table>' % "".join(tds), "22px 28px 6px")


def facts(rows):
    """Label / value rows: [(label, value_html)]. Rows with no value are left out."""
    trs = "".join(
        '<tr><td valign="top" width="128" style="width:128px;padding:9px 12px 9px 0;border-bottom:1px solid %s;'
        'font-family:%s;font-size:13px;color:%s">%s</td><td valign="top" style="padding:9px 0;'
        'border-bottom:1px solid %s;font-family:%s;font-size:14px;line-height:1.45;color:%s;'
        # a long email address may wrap instead of pushing the email wider than a phone
        'word-break:break-word;overflow-wrap:anywhere">%s</td></tr>'
        % (LINE, FONT, MUTED, label, LINE, FONT, INK, value)
        for label, value in rows if value not in (None, ""))
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0">%s</table>'
                % trs, "14px 28px 6px")


def quote(label, s):
    """What a person wrote (e.g. their justification), set apart so it reads as their words."""
    return _row('<div style="font-family:%s;font-size:12px;color:%s;padding-bottom:6px">%s</div>'
                '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0"><tr>'
                '<td width="4" bgcolor="%s" style="width:4px;background:%s;font-size:0">&nbsp;</td>'
                '<td bgcolor="%s" style="background:%s;padding:12px 14px;font-family:%s;font-size:15px;'
                'line-height:1.5;color:%s">%s</td></tr></table>'
                % (FONT, MUTED, label, GOLD, GOLD, SOFT, SOFT, FONT, INK, s), "12px 28px 8px")


TONES = {"info": (SOFT, NAVY, INK), "gift": ("#FFF8D9", GOLD, INK), "warn": ("#FFF3DF", "#D08A1C", INK),
         "alert": ("#FDECEE", "#C8102E", "#7A0F1E")}


def note(s, tone="info"):
    """A boxed note. `s` is HTML."""
    bg, bar, ink = TONES[tone]
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0"><tr>'
                '<td width="4" bgcolor="%s" style="width:4px;background:%s;font-size:0">&nbsp;</td>'
                '<td bgcolor="%s" style="background:%s;padding:12px 14px;font-family:%s;font-size:14px;'
                'line-height:1.5;color:%s">%s</td></tr></table>' % (bar, bar, bg, bg, FONT, ink, s), "10px 28px 8px")


def items(rows, box=72):
    """Products with pictures: [{img, name, detail, qty, amount, amount_note}] (name/detail
    are HTML). The picture box is `box` px; pictures are made at 2x for sharp screens."""
    trs = []
    for r in rows:
        pic = ('<img src="%s" width="%d" height="%d" alt="" style="display:block;width:%dpx;height:%dpx;'
               'border:1px solid %s;border-radius:6px">' % (r["img"], box, box, box, box, LINE)) if r.get("img") \
            else ('<div style="width:%dpx;height:%dpx;background:%s;border-radius:6px">&nbsp;</div>' % (box, box, SOFT))
        amount = ('<div style="font-family:%s;font-size:15px;font-weight:700;color:%s">%s</div>'
                  % (FONT, INK, r["amount"])) if r.get("amount") else ""
        if r.get("amount_note"):
            amount += ('<div style="font-family:%s;font-size:12px;color:%s">%s</div>'
                       % (FONT, MUTED, r["amount_note"]))
        trs.append(
            '<tr><td valign="top" width="%d" style="width:%dpx;padding:12px 0;border-bottom:1px solid %s">%s</td>'
            '<td valign="top" style="padding:12px 12px 12px 14px;border-bottom:1px solid %s">'
            '<div style="font-family:%s;font-size:15px;line-height:1.35;font-weight:700;color:%s">%s</div>'
            '<div style="font-family:%s;font-size:13px;line-height:1.45;color:%s;padding-top:3px">%s</div>'
            '<div style="font-family:%s;font-size:13px;color:%s;padding-top:3px;font-weight:700">%s</div></td>'
            '<td valign="top" align="right" style="padding:12px 0;border-bottom:1px solid %s;white-space:nowrap">'
            '%s</td></tr>'
            % (box, box, LINE, pic, LINE, FONT, INK, r.get("name", ""), FONT, MUTED, r.get("detail", ""),
               FONT, NAVY, r.get("qty", ""), LINE, amount))
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0">%s</table>'
                % "".join(trs), "0 28px")


def costs(rows, total_label, total, total_note=""):
    """Right-aligned money rows under the items: [(label, amount)] then the bold total."""
    trs = "".join('<tr><td align="right" style="padding:3px 16px 3px 0;font-family:%s;font-size:14px;color:%s">%s</td>'
                  '<td align="right" width="110" style="width:110px;padding:3px 0;font-family:%s;font-size:14px;'
                  'color:%s">%s</td></tr>' % (FONT, MUTED, l, FONT, INK, a) for l, a in rows)
    trs += ('<tr><td align="right" style="padding:8px 16px 0 0;font-family:%s;font-size:15px;font-weight:700;color:%s">'
            '%s%s</td><td align="right" width="110" style="width:110px;padding:8px 0 0;font-family:%s;font-size:18px;'
            'font-weight:700;color:%s">%s</td></tr>'
            % (FONT, INK, total_label,
               ('<div style="font-size:12px;font-weight:400;color:%s">%s</div>' % (MUTED, total_note)) if total_note else "",
               FONT, INK, total))
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0">%s</table>'
                % trs, "10px 28px 16px")


def pictures(pics, width=262):
    """Pictures side by side with captions: [(cid, alt, caption)] (e.g. a card's front and back)."""
    tds = []
    for n, (cid, alt, cap) in enumerate(p for p in pics if p[0]):
        if n:
            tds.append('<td width="20" style="width:20px;font-size:0">&nbsp;</td>')
        tds.append('<td valign="top" width="%d" style="width:%dpx"><img src="%s" width="%d" alt="%s" '
                   'style="display:block;width:100%%;max-width:%dpx;height:auto;border:1px solid %s">'
                   '<div style="font-family:%s;font-size:12px;color:%s;padding-top:6px">%s</div></td>'
                   % (width, width, cid, width, esc(alt), width, LINE, FONT, MUTED, cap))
    if not tds:
        return ""
    return _row('<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>%s</tr></table>'
                % "".join(tds), "6px 28px 16px")


BUTTONS = {"approve": (GREEN, "#FFFFFF", GREEN), "primary": (NAVY, "#FFFFFF", NAVY),
           "gold": (GOLD, NAVY, GOLD), "outline": ("#FFFFFF", INK, "#9AA5AF")}


def buttons(btns, align="left"):
    """[(label, href, style)] as real, finger-sized buttons."""
    tds = []
    for n, (label, href, style) in enumerate(btns):
        bg, fg, border = BUTTONS[style]
        if n:
            tds.append('<td width="12" style="width:12px;font-size:0">&nbsp;</td>')
        tds.append('<td bgcolor="%s" style="background:%s;border:2px solid %s;border-radius:8px;padding:12px 24px">'
                   '<a href="%s" style="font-family:%s;font-size:16px;font-weight:700;color:%s;text-decoration:none;'
                   'display:inline-block">%s</a></td>' % (bg, bg, border, esc(href), FONT, fg, label))
    return _row('<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="%s"><tr>%s</tr></table>'
                % (align, "".join(tds)), "8px 28px 22px")


def hero(cid, alt, h):
    """A full-width picture (the anniversary banners), WIDTH px wide and h px tall."""
    if not cid:
        return ""
    return ('<tr><td style="padding:0;font-size:0;line-height:0"><img src="%s" width="%d" height="%d" alt="%s" '
            'style="display:block;width:100%%;max-width:%dpx;height:auto;border:0"></td></tr>'
            % (cid, WIDTH, h, esc(alt), WIDTH))


def big_amount(amount, line1, line2=""):
    """The one number that matters, large and centred (e.g. the anniversary credit)."""
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0"><tr>'
                '<td align="center" bgcolor="#FFF8D9" style="background:#FFF8D9;border:2px solid %s;border-radius:12px;'
                'padding:18px 12px">'
                '<div style="font-family:%s;font-size:46px;line-height:1.1;font-weight:800;color:%s">%s</div>'
                '<div style="font-family:%s;font-size:16px;font-weight:700;color:%s;padding-top:4px">%s</div>%s</td>'
                '</tr></table>'
                % (GOLD, FONT, NAVY, amount, FONT, INK, line1,
                   ('<div style="font-family:%s;font-size:14px;color:%s;padding-top:4px">%s</div>'
                    % (FONT, MUTED, line2)) if line2 else ""), "6px 28px 14px")


def steps(cells):
    """'How it works': [(title, text)] in numbered columns."""
    tds = []
    for n, (title, body) in enumerate(cells, 1):
        if n > 1:
            tds.append('<td width="14" style="width:14px;font-size:0">&nbsp;</td>')
        tds.append('<td valign="top" width="%d%%" style="padding:0">'
                   '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
                   '<td width="28" height="28" align="center" bgcolor="%s" style="width:28px;height:28px;background:%s;'
                   'border-radius:14px;font-family:%s;font-size:14px;font-weight:800;color:%s">%d</td></tr></table>'
                   '<div style="font-family:%s;font-size:14px;font-weight:700;color:%s;padding-top:8px">%s</div>'
                   '<div style="font-family:%s;font-size:13px;line-height:1.45;color:%s;padding-top:2px">%s</div></td>'
                   % (100 // len(cells), GOLD, GOLD, FONT, NAVY, n, FONT, INK, title, FONT, MUTED, body))
    return _row('<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0"><tr>%s</tr>'
                '</table>' % "".join(tds), "8px 28px 18px")


# ---------------- the whole email ----------------
def page(m, chip, chip_text, title, sub, blocks, foot="", preheader="", band=True):
    """The finished email (HTML). chip: a CHIPS key. title/sub/foot are HTML.
    band=False leaves out the navy band (the anniversary emails open on a banner picture)."""
    logo = m.picture("mms-logo", logo_png)
    cbg, cfg = CHIPS[chip]
    head = ('<tr><td class="r" style="padding:20px 28px 16px" bgcolor="#FFFFFF">'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0"><tr>'
            '<td valign="middle">%s</td>'
            '<td valign="middle" align="right" style="font-family:%s;font-size:12px;color:%s">Material Ordering Hub</td>'
            '</tr></table></td></tr>'
            '<tr><td height="5" bgcolor="%s" style="height:5px;background:%s;font-size:0;line-height:0">&nbsp;</td></tr>'
            % (('<img src="%s" width="200" height="%d" alt="Miller Mechanical Specialties" '
                'style="display:block;border:0;width:200px;height:auto">' % (logo, logo_height(200))) if logo
               else '<div style="font-family:%s;font-size:18px;font-weight:800;color:%s">Miller Mechanical '
                    'Specialties</div>' % (FONT, NAVY),
               FONT, MUTED, GOLD, GOLD))
    chip_html = ('<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr><td bgcolor="%s" '
                 'style="background:%s;border-radius:4px;padding:4px 10px;font-family:%s;font-size:11px;font-weight:800;'
                 'letter-spacing:1.2px;text-transform:uppercase;color:%s">%s</td></tr></table>'
                 % (cbg, cbg, FONT, cfg, chip_text))
    if band:
        head += ('<tr><td class="r" bgcolor="%s" style="background:%s;padding:22px 28px 24px">%s'
                 '<div style="font-family:%s;font-size:23px;line-height:1.3;font-weight:700;color:#FFFFFF;'
                 'padding-top:12px">%s</div>%s</td></tr>'
                 % (NAVY, NAVY, chip_html, FONT, title,
                    ('<div style="font-family:%s;font-size:15px;line-height:1.5;color:#C9D2DA;padding-top:6px">%s</div>'
                     % (FONT, sub)) if sub else ""))
    body = "".join(b for b in blocks if b)
    foot_row = ('<tr><td class="r" style="padding:16px 28px 20px;border-top:1px solid %s;font-family:%s;font-size:12px;'
                'line-height:1.5;color:%s">%s</td></tr>' % (LINE, FONT, MUTED, foot)) if foot else ""
    pre = ('<div style="display:none;max-height:0;max-width:0;overflow:hidden;opacity:0;font-size:1px;'
           'line-height:1px;color:%s;mso-hide:all">%s</div>' % (PAGE, preheader)) if preheader else ""
    # Phones: less side padding so nothing is squeezed. Mail apps that drop <style>
    # (Outlook on Windows) keep the inline desktop layout, which is the fallback.
    css = ('<style>@media only screen and (max-width:480px){'
           '.mms-outer{padding:12px 0 !important}'
           '.r{padding-left:16px !important;padding-right:16px !important}}</style>')
    return ('%s<div style="margin:0;padding:0;background:%s">%s'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0" bgcolor="%s" '
            'style="background:%s"><tr><td class="mms-outer" align="center" style="padding:24px 10px">'
            '<!--[if mso]><table role="presentation" width="%d" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->'
            '<table role="presentation" width="100%%" cellpadding="0" cellspacing="0" border="0" bgcolor="#FFFFFF" '
            'style="width:100%%;max-width:%dpx;background:#FFFFFF;border:1px solid %s">%s%s%s</table>'
            '<!--[if mso]></td></tr></table><![endif]-->'
            '<div style="font-family:%s;font-size:11px;color:%s;padding-top:12px">Miller Mechanical Specialties '
            '&middot; MMS Material Ordering Hub</div>'
            '</td></tr></table></div>'
            % (css, PAGE, pre, PAGE, PAGE, WIDTH, WIDTH, LINE, head, body, foot_row, FONT, MUTED))
