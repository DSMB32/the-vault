"""Apple TV-style badges (white on transparent, tinted grey in Kodi), drawn at their real 1080p size, 4x supersampled."""
import sys
from PIL import Image, ImageDraw, ImageFont
OUT = sys.argv[1] + "/"
SS, H = 4, 34
SF = "/System/Library/Fonts/SFNS.ttf"


def font(px, weight):
    f = ImageFont.truetype(SF, px * SS)
    try:
        axes = f.get_variation_axes()
        f.set_variation_by_axes([weight if a["name"] in (b"Weight", "Weight") else a["default"] for a in axes])
    except Exception as e:
        print("no variation", e)
    return f


def text_w(f, t, spacing=0):
    return sum(f.getlength(c) for c in t) + spacing * SS * (len(t) - 1)


def draw_text(d, x, y, t, f, fill, spacing=0):
    for c in t:
        d.text((x, y), c, font=f, fill=fill, anchor="ls")
        x += f.getlength(c) + spacing * SS


def save(im, name):
    im = im.resize((im.width // SS, im.height // SS), Image.LANCZOS)
    im.save(OUT + name, optimize=True)
    print(name, im.size)


def box(name, t, filled=False):
    f = font(19, 700)
    w = int(text_w(f, t, 0.6) / SS + 22)
    im = Image.new("RGBA", (w * SS, H * SS))
    d = ImageDraw.Draw(im)
    r = 6 * SS
    if filled:
        d.rounded_rectangle([0, 0, w * SS - 1, H * SS - 1], radius=r, fill="white")
        ink = (0, 0, 0, 0)
    else:
        d.rounded_rectangle([SS, SS, w * SS - 1 - SS, H * SS - 1 - SS], radius=r, outline="white", width=int(2.4 * SS))
        ink = "white"
    tw = text_w(f, t, 0.6)
    if filled:  # knock the letters out of the box
        from PIL import ImageChops
        mask = Image.new("L", im.size, 0)
        draw_text(ImageDraw.Draw(mask), (w * SS - tw) / 2, H * SS / 2 + 7 * SS, t, f, 255, 0.6)
        im.putalpha(ImageChops.subtract(im.getchannel("A"), mask))
    else:
        draw_text(d, (w * SS - tw) / 2, H * SS / 2 + 7 * SS, t, f, ink, 0.6)
    save(im, name)


def dolby(name, word):
    top, small = font(20, 650), font(10.5, 700)
    mark_h = 16 * SS
    mark_w = mark_h * 1.15
    dw = text_w(top, "Dolby")
    w = int((mark_w + 5 * SS + dw) / SS + 2)
    im = Image.new("RGBA", (w * SS, H * SS))
    d = ImageDraw.Draw(im)
    y0 = 2 * SS
    gap = 1.2 * SS
    dw_ = (mark_w - gap) / 2          # each D's width
    flat = dw_ * 0.18                 # the straight part before the curve
    rx = dw_ - flat
    # left D: flat side on the left, curve on the right
    d.rectangle([0, y0, flat, y0 + mark_h], fill="white")
    d.pieslice([flat - rx, y0, flat + rx, y0 + mark_h], 270, 90, fill="white")
    # right D: curve on the left, flat side on the right
    x2 = mark_w
    d.rectangle([x2 - flat, y0, x2, y0 + mark_h], fill="white")
    d.pieslice([x2 - flat - rx, y0, x2 - flat + rx, y0 + mark_h], 90, 270, fill="white")
    draw_text(d, mark_w + 5 * SS, y0 + mark_h - 0.5 * SS, "Dolby", top, "white")
    sw = text_w(small, word, 1.6)
    draw_text(d, (w * SS - sw) / 2 + 3 * SS, H * SS - 1.5 * SS, word, small, "white", 1.6)
    save(im, name)


for name, t, filled in [("badge_4k.png", "4K", True), ("badge_hd.png", "HD", True), ("badge_hdr.png", "HDR", False),
                        ("badge_71.png", "7.1", False), ("badge_51.png", "5.1", False), ("badge_imax.png", "IMAX", False),
                        ("badge_cc.png", "CC", False), ("badge_en.png", "EN", False), ("badge_es.png", "ES", False)]:
    box(name, t, filled)
dolby("badge_dv.png", "VISION")
dolby("badge_atmos.png", "ATMOS")
