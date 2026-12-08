"""Draws the banner pictures at the top of the work-anniversary emails, in the business
card's colours (navy, gold) and font (Raleway). Build tool, run once:

    python gen_email_art.py

Writes assets/email/anniversary.png (the "happy anniversary" email) and
assets/email/anniversary_reminder.png (the "use your credit" reminder), each
1200 x 440: shown 600 x 220 in the email, drawn at 2x so they're sharp on phones.
The words in each picture are also in the email as real text (and as the picture's
alt text), so nothing is lost when pictures are off.
"""
import math
import os
import random

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "assets", "email")
FONT = os.path.join(HERE, "assets", "fonts", "Raleway-Variable.ttf")
W, H = 1200, 440
NAVY = (29, 45, 59)
NAVY_LIGHT = (38, 58, 76)
GOLD = (236, 204, 31)
GOLD_DARK = (196, 166, 14)
WHITE = (255, 255, 255)
SKY = (143, 179, 217)
RED = (200, 16, 46)
CONFETTI = [GOLD] * 8 + [WHITE] * 6 + [SKY] * 3 + [RED] * 2


def font(size, weight):
    f = ImageFont.truetype(FONT, size, layout_engine=ImageFont.Layout.BASIC)
    f.set_variation_by_axes([weight])
    return f


def base():
    """Navy, with a few soft lighter circles for depth."""
    im = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(im)
    for cx, cy, r in ((150, 60, 260), (1080, 400, 300), (640, -120, 260)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=NAVY_LIGHT)
    return im


def confetti(im, n, keep_out, seed):
    """n pieces of confetti, none touching the keep_out boxes (the words)."""
    rnd = random.Random(seed)
    placed = 0
    tries = 0
    while placed < n and tries < n * 60:
        tries += 1
        x, y = rnd.uniform(10, W - 10), rnd.uniform(10, H - 10)
        size = rnd.uniform(9, 20)
        box = (x - size, y - size, x + size, y + size)
        if any(box[0] < k[2] and box[2] > k[0] and box[1] < k[3] and box[3] > k[1] for k in keep_out):
            continue
        colour = rnd.choice(CONFETTI)
        piece = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        p = ImageDraw.Draw(piece)
        kind = rnd.random()
        if kind < 0.55:                               # a paper rectangle
            w, h = size * 1.3, size * 0.55
            p.rectangle((32 - w / 2, 32 - h / 2, 32 + w / 2, 32 + h / 2), fill=colour)
        elif kind < 0.8:                              # a dot
            r = size * 0.38
            p.ellipse((32 - r, 32 - r, 32 + r, 32 + r), fill=colour)
        else:                                         # a curly streamer
            pts = [(12 + t * 4, 32 + 7 * math.sin(t * 1.3)) for t in range(11)]
            p.line(pts, fill=colour, width=4)
        piece = piece.rotate(rnd.uniform(0, 360), resample=Image.BICUBIC)
        im.paste(piece, (int(x) - 32, int(y) - 32), piece)
        placed += 1


def centred(d, y, text, f, fill, tracking=0):
    """Draw text centred across the width; returns its box."""
    if tracking:
        widths = [f.getlength(ch) for ch in text]
        total = sum(widths) + tracking * (len(text) - 1)
        x = (W - total) / 2
        for ch, w in zip(text, widths):
            d.text((x, y), ch, font=f, fill=fill)
            x += w + tracking
        return ((W - total) / 2, y, (W + total) / 2, y + f.size)
    box = d.textbbox((0, 0), text, font=f)
    x = (W - (box[2] - box[0])) / 2 - box[0]
    d.text((x, y), text, font=f, fill=fill)
    return (x + box[0], y + box[1], x + box[2], y + box[3])


def anniversary():
    im = base()
    d = ImageDraw.Draw(im)
    boxes = [centred(d, 92, "HAPPY WORK", font(46, 700), GOLD, tracking=12),
             centred(d, 158, "Anniversary!", font(118, 800), WHITE)]
    keep = [(b[0] - 40, b[1] - 30, b[2] + 40, b[3] + 34) for b in boxes]
    confetti(im, 110, keep, seed=1952)
    d = ImageDraw.Draw(im)
    d.rectangle((0, H - 10, W, H), fill=GOLD)
    return im


def gift(d, x, y, s):
    """A wrapped gift box with a bow, top-left at (x, y), s px wide."""
    body = (x, y + s * 0.42, x + s, y + s * 1.08)
    lid = (x - s * 0.06, y + s * 0.26, x + s * 1.06, y + s * 0.46)
    d.rectangle(body, fill=GOLD)
    d.rectangle((x + s * 0.72, body[1], x + s, body[3]), fill=GOLD_DARK)          # shaded side
    d.rectangle(lid, fill=GOLD)
    d.rectangle((lid[0], lid[3] - s * 0.04, lid[2], lid[3]), fill=GOLD_DARK)       # lid shadow
    band = s * 0.16
    d.rectangle((x + s / 2 - band / 2, lid[1], x + s / 2 + band / 2, body[3]), fill=WHITE)
    d.rectangle((lid[0], lid[1] + (lid[3] - lid[1]) / 2 - band / 4, lid[2],
                 lid[1] + (lid[3] - lid[1]) / 2 + band / 4), fill=WHITE)
    cx, cy = x + s / 2, lid[1]
    d.ellipse((cx - s * 0.36, cy - s * 0.26, cx - s * 0.02, cy + s * 0.02), outline=WHITE, width=int(s * 0.07))
    d.ellipse((cx + s * 0.02, cy - s * 0.26, cx + s * 0.36, cy + s * 0.02), outline=WHITE, width=int(s * 0.07))
    d.ellipse((cx - s * 0.07, cy - s * 0.09, cx + s * 0.07, cy + s * 0.05), fill=WHITE)


def reminder():
    im = base()
    d = ImageDraw.Draw(im)
    gx, gy, gs = 150, 92, 230
    gift(d, gx, gy, gs)
    f1, f2 = font(64, 800), font(64, 800)
    tx = 470
    d.text((tx, 136), "Your anniversary gift", font=f1, fill=WHITE)
    d.text((tx, 218), "is still waiting", font=f2, fill=GOLD)
    b1 = d.textbbox((tx, 136), "Your anniversary gift", font=f1)
    b2 = d.textbbox((tx, 218), "is still waiting", font=f2)
    keep = [(gx - 70, gy - 40, gx + gs + 50, gy + gs * 1.08 + 30),
            (b1[0] - 30, b1[1] - 30, max(b1[2], b2[2]) + 30, b2[3] + 30)]
    confetti(im, 44, keep, seed=75)
    d = ImageDraw.Draw(im)
    d.rectangle((0, H - 10, W, H), fill=GOLD)
    return im


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for name, make in (("anniversary.png", anniversary), ("anniversary_reminder.png", reminder)):
        path = os.path.join(OUT, name)
        make().save(path, optimize=True)
        print("wrote", os.path.relpath(path, HERE), os.path.getsize(path) // 1024, "KB")
