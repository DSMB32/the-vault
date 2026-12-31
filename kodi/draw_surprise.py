"""The Surprise Me card's die: white on transparent, 160x160 like qr.png, 4x supersampled.
    python3 kodi/draw_surprise.py"""
import os
from PIL import Image, ImageDraw
SS, S = 4, 160
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.video.thevault/resources/skins/Default/media/surprise.png")
im = Image.new("RGBA", (S * SS, S * SS), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
pad, w = 22 * SS, 7 * SS
d.rounded_rectangle((pad, pad, S * SS - pad, S * SS - pad), radius=26 * SS, outline=(255, 255, 255, 255), width=w)
c, off, r = S * SS / 2, 30 * SS, 9 * SS
for dx, dy in ((-1, -1), (1, -1), (0, 0), (-1, 1), (1, 1)):
    x, y = c + dx * off, c + dy * off
    d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 255))
im.resize((S, S), Image.LANCZOS).save(OUT)
print("wrote", OUT)
