"""Writes the add-on's layouts: vault-home.xml (the main window), vault-skip.xml (Skip Intro), vault-lock.xml (no skipping)
and vault-pick.xml (the version and audio picker), in plugin.video.thevault/resources/skins/Default/1080i/
The badge pictures come from draw_badges.py.

All poster rows share one layout, so it's written once here. Run it after changing the design:
    python3 kodi/build_skin.py
"""
import os
import struct

MEDIA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.video.thevault/resources/skins/Default/media")
DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugin.video.thevault/resources/skins/Default/1080i")
BG, WHITE, DIM, GOLD = "FF090A0F", "FFF8FAFC", "FFB4BECF", "FFF5B83D"
KEEP = 150                           # same numbers as in app.py
ROW_IDS = [KEEP] + list(range(101, 141))
PLAY, BACK, DONE, START_OVER, SETTINGS, RETRY, SKIP, PICK = 200, 201, 202, 203, 90, 91, 300, 400
# Badges on a movie's page, in Apple TV's order; app.py sets Window.Property(tag_<key>) for the ones that apply.
TAGS = ["4k", "hd", "dv", "hdr", "atmos", "71", "51", "imax", "en", "es", "cc"]
INK = "FF0B0C10"          # text on a white (focused) button
ROW_TOP, ROW_H = 596, 428            # the next row's heading peeks in at the bottom
LEFT = 90


def fade(show=350, hide=250):
    return (f'<animation effect="fade" start="0" end="100" time="{show}">Visible</animation>'
            f'<animation effect="fade" start="100" end="0" time="{hide}">Hidden</animation>')


def image(x, y, w, h, tex, extra="", aspect="stretch", color=None, align=""):
    c = f"<colordiffuse>{color}</colordiffuse>" if color else ""
    return (f'<control type="image"><left>{x}</left><top>{y}</top><width>{w}</width><height>{h}</height>'
            f'{tex if tex.startswith("<") else f"<texture>{tex}</texture>"}<aspectratio{align}>{aspect}</aspectratio>{c}{extra}</control>')


def label(x, y, w, h, text, font, color=WHITE, align="left", extra="", kind="label"):
    valign = "" if kind == "textbox" else "<aligny>center</aligny>"
    return (f'<control type="{kind}"><left>{x}</left><top>{y}</top><width>{w}</width><height>{h}</height>'
            f'<label>{text}</label><font>{font}</font><textcolor>{color}</textcolor><align>{align}</align>{valign}{extra}</control>')


def group(body, cond=None, anim="", pos=""):
    return f'<control type="group">{pos}{vis(cond) if cond else ""}{anim}{body}</control>'


def pill(cid, x, y, text, cond, nav="", w=300):
    """Apple TV's buttons: white with dark text when focused, see-through when not."""
    return (f'<control type="button" id="{cid}"><left>{x}</left><top>{y}</top><width>{w}</width><height>72</height>{vis(cond)}{nav}'
            '<texturefocus border="36" colordiffuse="FFFFFFFF">pill.png</texturefocus>'
            '<texturenofocus border="36" colordiffuse="38FFFFFF">pill.png</texturenofocus>'
            f"<label>[B]{text}[/B]</label><font>font30_title</font><textcolor>{WHITE}</textcolor><focusedcolor>{INK}</focusedcolor>"
            "<align>center</align><aligny>center</aligny></control>")


def play_icon(cid, x, y, cond):
    """The ▶ in front of Play / Resume: dark on the white button, white on the see-through one."""
    return (image(x, y + 24, 22, 24, "play.png", vis(f"{cond} + Control.HasFocus({cid})"), "keep", color=INK)
            + image(x, y + 24, 22, 24, "play.png", vis(f"{cond} + !Control.HasFocus({cid})"), "keep"))


def png_size(name):
    with open(os.path.join(MEDIA, name), "rb") as f:
        return struct.unpack(">II", f.read(24)[16:24])


def vis(cond):
    return f"<visible>{cond}</visible>"


def win(name):
    return f"$INFO[Window.Property({name})]"


def empty(name):
    return f"String.IsEmpty(Window.Property({name}))"


def mode(name):
    return f"String.IsEqual(Window.Property(mode),{name})"


def headline(bottom):
    """The movie's logo (or its name), sitting on one line of details."""
    logo = f'<texture background="true">{win("logo")}</texture>'
    return (label(LEFT, bottom - 262, 900, 36, f"[B]{win('flag')}[/B]", "font27", GOLD)
            + image(LEFT, bottom - 216, 680, 160, logo, vis("!" + empty("logo")) + "<fadetime>250</fadetime>", "keep",
                    align=' align="left" aligny="bottom"')
            + label(LEFT, bottom - 150, 1300, 94, f"[B]{win('title')}[/B]", "font60", extra=vis(empty("logo")))
            + label(LEFT, bottom - 40, 1300, 40, win("meta"), "font30_title", DIM))


def card(rid, focused):
    """One poster: 200x300 inside a 232x376 cell, leaving room for the zoom."""
    poster = '<texture background="true" diffuse="mask_poster.png">$INFO[ListItem.Art(poster)]</texture>'
    is_qr = "!String.IsEmpty(ListItem.Property(qr))"
    badge = "!String.IsEmpty(ListItem.Property(badge))"
    out = image(16, 24, 200, 300, "card.png")
    out += label(30, 106, 172, 130, "$INFO[ListItem.Label]", "font25_title", DIM, "center",
                 "<wrapmultiline>true</wrapmultiline>" + vis("String.IsEmpty(ListItem.Art(poster)) + String.IsEmpty(ListItem.Property(qr)) + String.IsEmpty(ListItem.Property(surprise))"))
    out += image(36, 62, 160, 160, "qr.png", vis(is_qr))
    out += label(16, 240, 200, 50, "[B]Scan to vote[/B]", "font25_title", WHITE, "center", vis(is_qr))
    is_surprise = "!String.IsEmpty(ListItem.Property(surprise))"
    out += image(36, 62, 160, 160, "surprise.png", vis(is_surprise))
    out += label(16, 240, 200, 50, "[B]Surprise Me[/B]", "font25_title", WHITE, "center", vis(is_surprise))
    out += image(16, 24, 200, 300, poster, "<fadetime>300</fadetime>", "scale")
    if focused:
        out += image(10, 18, 212, 312, "ring.png", vis(f"Control.HasFocus({rid})"), color=GOLD)
    out += image(164, 14, 60, 60, "badge.png", vis(badge), color=GOLD)
    out += label(164, 14, 60, 58, "[B]$INFO[ListItem.Property(badge)][/B]", "font32_title", BG, "center", vis(badge))
    zoom = ('<animation effect="zoom" start="100" end="110" center="116,174" time="200" tween="sine" easing="out">Focus</animation>'
            '<animation effect="zoom" start="110" end="100" center="116,174" time="200" tween="sine">Unfocus</animation>')
    return group(out, anim=zoom if focused else "")


def wide_card(rid, focused):
    """Keep Watching, like Apple TV's Continue Watching: a 16:9 still with the time left and a progress bar on it,
    the title and 'Continue' under it, in a 452x376 cell."""
    still = '<texture background="true" diffuse="mask_wide.png">$INFO[ListItem.Art(thumb)]</texture>'
    out = image(16, 24, 420, 236, "card.png")
    out += image(16, 24, 420, 236, still, "<fadetime>300</fadetime>", "scale")
    out += image(16, 160, 420, 100, "fade_bottom.png")  # darkness under the words and the bar
    out += label(34, 200, 380, 30, "[B]$INFO[ListItem.Property(left)][/B]", "font25_title")
    out += image(34, 238, 384, 6, "$INFO[ListItem.Property(bar)]")
    if focused:
        out += image(10, 18, 432, 248, "ring_wide.png", vis(f"Control.HasFocus({rid})"), color=GOLD)
    out += label(16, 274, 420, 40, "[B]$INFO[ListItem.Label][/B]", "font30_title")
    out += label(16, 312, 420, 36, "$INFO[ListItem.Property(sub)]", "font25_title", DIM)
    zoom = ('<animation effect="zoom" start="100" end="106" center="226,142" time="200" tween="sine" easing="out">Focus</animation>'
            '<animation effect="zoom" start="106" end="100" center="226,142" time="200" tween="sine">Unfocus</animation>')
    return group(out, anim=zoom if focused else "")


def row(n):
    rid = ROW_IDS[n]
    up = ROW_IDS[n - 1] if n else SETTINGS  # app.py points the first poster row at the gear when Keep Watching is empty
    down = ROW_IDS[min(n + 1, len(ROW_IDS) - 1)]
    size = f"<width>1920</width><height>{ROW_H}</height>"
    w, layout = (452, wide_card) if rid == KEEP else (232, card)
    return group(
        label(LEFT, 0, 1200, 40, f"[B]{win(f'head{rid}')}[/B]", "font30_title")
        + f'<control type="list" id="{rid}"><left>{LEFT - 16}</left><top>36</top><width>{1920 - LEFT + 16}</width><height>376</height>'
          f"<onup>{up}</onup><ondown>{down}</ondown><onleft>{rid}</onleft><onright>{rid}</onright>"
          '<orientation>horizontal</orientation><scrolltime tween="sine" easing="out">250</scrolltime><preloaditems>2</preloaditems>'
          f'<itemlayout width="{w}" height="376">{layout(rid, False)}</itemlayout>'
          f'<focusedlayout width="{w}" height="376">{layout(rid, True)}</focusedlayout></control>',
        "!" + empty(f"head{rid}"), pos=size)


def tags(x, y):
    """Apple TV-style badges (4K, Dolby Vision, Dolby Atmos, 7.1, IMAX, CC) in soft grey, only the ones that apply."""
    out = ""
    for key in TAGS:
        w, h = png_size(f"badge_{key}.png")
        out += image(0, 0, w, h, f"badge_{key}.png", vis("!" + empty(f"tag_{key}")), "keep",
                     color="C8FFFFFF")
    # all at once, when the file's details are in
    return (f'<control type="grouplist"><left>{x}</left><top>{y}</top><width>1300</width><height>34</height>'
            f'{vis("!" + empty("tagsready"))}<animation effect="fade" start="0" end="100" time="300">Visible</animation>'
            f"<orientation>horizontal</orientation><itemgap>14</itemgap>{out}</control>")


def window():
    loaded = f"{empty('loading')} + {empty('error')}"
    art = f'<texture background="true">{win("fanart")}</texture>'
    body = image(0, 0, 1920, 1080, "white.png", color=BG)
    body += image(0, 0, 1920, 1080, art, "<fadetime>500</fadetime>" + vis(loaded), "scale")
    body += image(0, 0, 1920, 1080, "shade_home.png", vis(f"{loaded} + {empty('mode')}") + fade())
    body += image(0, 0, 1920, 1080, "shade_movie.png", vis(f"{loaded} + !{empty('mode')}") + fade())

    # Home: one movie's name over rows of posters
    home = headline(566)
    home += image(LEFT, 54, 240, 36, "wordmark.png", "", "keep", align=' align="left"')
    home += label(1530, 50, 300, 44, "$INFO[System.Time]", "font27", WHITE, "right")
    home += (f'<control type="button" id="{SETTINGS}"><left>1846</left><top>50</top><width>44</width><height>44</height>'
             f'<texturefocus colordiffuse="{GOLD}">gear.png</texturefocus><texturenofocus colordiffuse="00FFFFFF">gear.png</texturenofocus>'
             f"<label></label><ondown>{ROW_IDS[0]}</ondown></control>")
    home += (f'<control type="grouplist" id="100"><left>0</left><top>{ROW_TOP}</top><width>1920</width><height>{1080 - ROW_TOP}</height>'
             '<orientation>vertical</orientation><itemgap>0</itemgap><scrolltime tween="sine" easing="out">350</scrolltime>'
             + "".join(row(n) for n in range(len(ROW_IDS)))
             # blank space so the last row can scroll up to the top like the others
             + image(0, 0, 10, 1080 - ROW_TOP - ROW_H, "white.png", color="00FFFFFF") + "</control>")
    body += group(home, f"{loaded} + {empty('mode')}", fade())

    # One movie: the rest of its details and the Play button
    movie = headline(650)
    movie += label(LEFT, 674, 980, 160, win("plot"), "font30_title", "FFE2E8F0", kind="textbox")
    movie += tags(LEFT, 852)
    ready = "!" + empty("ready")
    movie += pill(PLAY, LEFT, 922, win("playlabel"), ready, f"<onright>{START_OVER}</onright>")
    movie += play_icon(PLAY, LEFT + 85, 922, f"{ready} + {empty('resume')}")
    movie += play_icon(PLAY, LEFT + 57, 922, f"{ready} + !{empty('resume')}")
    movie += pill(START_OVER, LEFT + 324, 922, "Start Over", "!" + empty("resume"), f"<onleft>{PLAY}</onleft>")
    movie += pill(BACK, LEFT, 922, "Back", empty("ready"))
    movie += label(420, 922, 900, 72, win("note"), "font27", DIM)
    body += group(movie, f"{loaded} + {mode('movie')}", fade())

    # A QR code big enough to scan from the couch
    scan = image(710, 190, 500, 500, "qr.png")
    scan += label(460, 730, 1000, 60, "[B]Scan to vote[/B]", "font45_title", WHITE, "center")
    scan += label(460, 796, 1000, 44, win("status"), "font30_title", DIM, "center")
    scan += pill(DONE, 810, 880, "Done", "true")
    body += group(scan, f"{loaded} + {mode('qr')}", fade())

    # Opening and error screens
    logo = image(635, 440, 650, 94, "wordmark.png", "", "keep")
    body += group(logo, "!" + empty("loading"), fade())
    body += group(logo + label(260, 570, 1400, 40, win("error"), "font30_title", WHITE, "center")
                  + pill(RETRY, 810, 650, "Try again", "true"), "!" + empty("error"))
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<window>\n<defaultcontrol>{ROW_IDS[1]}</defaultcontrol>\n<controls>\n'
            + body.replace("</control><control", "</control>\n<control") + "\n</controls>\n</window>\n")


def skip_dialog():
    """A Skip Intro button in the corner while the intro plays, like Apple TV's."""
    button = (f'<control type="button" id="{SKIP}"><left>1490</left><top>918</top><width>340</width><height>76</height>'
              f'<texturefocus colordiffuse="F2F8FAFC">pill.png</texturefocus><texturenofocus colordiffuse="B3090A0F">pill.png</texturenofocus>'
              f"<label>[B]Skip Intro[/B]</label><font>font30_title</font><textcolor>{WHITE}</textcolor><focusedcolor>{BG}</focusedcolor>"
              "<align>center</align><aligny>center</aligny></control>")
    anim = ('<animation effect="fade" start="0" end="100" time="400">WindowOpen</animation>'
            '<animation effect="fade" start="100" end="0" time="250">WindowClose</animation>')
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<window type="dialog">\n<defaultcontrol always="true">{SKIP}</defaultcontrol>\n'
            f"<controls>\n{group(button, anim=anim)}\n</controls>\n</window>\n")


def lock_dialog():
    """Nothing to see: it holds the remote while Infinity Vision plays, so there is nothing to skip with."""
    button = (f'<control type="button" id="{SKIP}"><left>0</left><top>0</top><width>1</width><height>1</height>'
              '<texturefocus colordiffuse="00FFFFFF">white.png</texturefocus><texturenofocus colordiffuse="00FFFFFF">white.png</texturenofocus></control>')
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<window type="dialog">\n<defaultcontrol always="true">{SKIP}</defaultcontrol>\n'
            f"<controls>\n{button}\n</controls>\n</window>\n")


def pick_dialog():
    """A list to choose from, over a darkened page: which version, which episode, which audio."""
    def item(focused):
        out = ""
        if focused:
            out += image(0, 4, 820, 88, '<texture border="36">pill.png</texture>', vis(f"Control.HasFocus({PICK})"), color="FFFFFFFF")
        fg, sub = (INK, "FF4A4F5C") if focused else (WHITE, DIM)
        out += label(40, 10, 740, 40, "[B]$INFO[ListItem.Label][/B]", "font30_title", fg)
        out += label(40, 48, 740, 34, "$INFO[ListItem.Label2]", "font25_title", sub)
        return out
    body = image(0, 0, 1920, 1080, "white.png", color="D0050608")
    body += label(360, 150, 1200, 64, f"[B]{win('heading')}[/B]", "font45_title", WHITE, "center")
    body += label(360, 216, 1200, 40, win("sub"), "font27", DIM, "center")
    body += (f'<control type="list" id="{PICK}"><left>550</left><top>290</top><width>820</width><height>760</height>'
             '<orientation>vertical</orientation><scrolltime tween="sine" easing="out">200</scrolltime>'
             f"<onleft>{PICK}</onleft><onright>{PICK}</onright>"
             f'<itemlayout width="820" height="96">{item(False)}</itemlayout>'
             f'<focusedlayout width="820" height="96">{item(True)}</focusedlayout></control>')
    anim = ('<animation effect="fade" start="0" end="100" time="250">WindowOpen</animation>'
            '<animation effect="fade" start="100" end="0" time="200">WindowClose</animation>')
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<window type="dialog">\n<defaultcontrol always="true">{PICK}</defaultcontrol>\n'
            f"<controls>\n{group(body, anim=anim)}\n</controls>\n</window>\n")


if __name__ == "__main__":
    os.makedirs(DIR, exist_ok=True)
    for name, xml in (("vault-home.xml", window()), ("vault-skip.xml", skip_dialog()), ("vault-lock.xml", lock_dialog()),
                      ("vault-pick.xml", pick_dialog())):
        with open(os.path.join(DIR, name), "w", encoding="utf-8") as f:
            f.write(xml)
        print("wrote", name)
