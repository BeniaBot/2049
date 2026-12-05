# -*- coding: utf-8 -*-
"""The pilot's icon, drawn once large and smooth (not point by point at the
screen's size, which came out jagged): a paper plane with a small gold spark
on a rounded square in the game's warm brown.

    python tools/make_pilot_icon.py [pilot_dir]

Writes pilot_icon.png (512, the game's button and settings row) and, when
the pilot's folder is given, its icon.png and icon.ico (the window and the
file) there too."""
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 2048                                  # drawn at this size, then shrunk smoothly
TOP, BOT = (168, 143, 117), (122, 99, 79)  # the square: light brown into the button's dark brown
GOLD = (240, 196, 52)


def square(size):
    """The rounded square, a soft vertical gradient and a faint light on top."""
    grad = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        grad.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOT)))
    grad = grad.resize((size, size), Image.BICUBIC)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.23), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    # a thin light along the top edge: the square looks lifted, not flat
    glow = Image.new("L", (size, size), 0)
    ImageDraw.Draw(glow).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.23),
                                           outline=60, width=max(2, size // 90))
    glow = Image.composite(glow, Image.new("L", (size, size), 0),
                           Image.linear_gradient("L").rotate(180).resize((size, size)))
    out.paste(Image.new("RGBA", (size, size), (255, 255, 255, 255)), (0, 0), glow)
    return out


def plane(size, inset):
    """The paper plane flying up to the right, its fold, and the spark by its tail."""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    x0, w = size * inset, size * (1 - 2 * inset)

    def P(u, v):
        return (x0 + w * u, x0 + w * v)
    nose, wing, fold, tail = P(.92, .10), P(.04, .46), P(.40, .60), P(.60, .94)
    keel = [fold, P(.43, .83), P(.53, .72)]
    # its shadow first: soft, down and to the left
    sh = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(sh)
    off = size * 0.025
    for poly in ([nose, wing, fold], [nose, fold, tail], keel):
        d.polygon([(x - off, y + off * 1.4) for x, y in poly], fill=90)
    sh = sh.filter(ImageFilter.GaussianBlur(size * 0.025))
    layer.paste(Image.new("RGBA", (size, size), (60, 40, 25, 255)), (0, 0), sh)
    d = ImageDraw.Draw(layer)
    d.polygon([nose, wing, fold], fill=(255, 255, 255, 255))
    d.polygon([nose, fold, tail], fill=(228, 219, 208, 255))
    d.polygon(keel, fill=(186, 170, 152, 255))
    # the spark: four long points, a thin waist
    cx, cy = P(.15, .13)
    R = w * 0.15
    pts = []
    for i in range(8):
        ang = math.pi / 4 * i - math.pi / 2
        r = R if i % 2 == 0 else R * 0.28
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    d.polygon(pts, fill=GOLD + (255,))
    return layer


def icon(size=S):
    out = square(size)
    out.alpha_composite(plane(size, 0.17))
    return out


def main():
    big = icon()
    small = big.resize((512, 512), Image.LANCZOS)
    small.save(os.path.join(ROOT, "pilot_icon.png"), optimize=True)
    if len(sys.argv) > 1:
        pd = sys.argv[1]
        big.resize((256, 256), Image.LANCZOS).save(os.path.join(pd, "icon.png"), optimize=True)
        sizes = [(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
        big.resize((256, 256), Image.LANCZOS).save(os.path.join(pd, "icon.ico"), sizes=sizes)
    print("ok")


if __name__ == "__main__":
    main()
