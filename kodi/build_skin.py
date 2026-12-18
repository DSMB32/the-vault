"""Writes the add-on's window layout: plugin.video.thevault/resources/skins/Default/1080i/vault-home.xml

All poster rows share one layout, so it's written once here. Run it after changing the design:
    python3 kodi/build_skin.py
"""
import os

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "plugin.video.thevault/resources/skins/Default/1080i/vault-home.xml")
BG, WHITE, DIM, GOLD = "FF090A0F", "FFF8FAFC", "FFB4BECF", "FFF5B83D"
FIRST_ROW, ROW_COUNT = 101, 40       # same numbers as in app.py
PLAY, BACK, DONE, SETTINGS, RETRY = 200, 201, 202, 90, 91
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


def pill(cid, x, y, text, cond):
    return (f'<control type="button" id="{cid}"><left>{x}</left><top>{y}</top><width>300</width><height>72</height>{vis(cond)}'
            f'<texturefocus colordiffuse="{GOLD}">pill.png</texturefocus><texturenofocus colordiffuse="FF2A3145">pill.png</texturenofocus>'
            f"<label>[B]{text}[/B]</label><font>font30_title</font><textcolor>{WHITE}</textcolor><focusedcolor>{BG}</focusedcolor>"
            "<align>center</align><aligny>center</aligny></control>")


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
                 "<wrapmultiline>true</wrapmultiline>" + vis("String.IsEmpty(ListItem.Art(poster)) + String.IsEmpty(ListItem.Property(qr))"))
    out += image(36, 62, 160, 160, "qr.png", vis(is_qr))
    out += label(16, 240, 200, 50, "[B]Scan to vote[/B]", "font25_title", WHITE, "center", vis(is_qr))
    out += image(16, 24, 200, 300, poster, "<fadetime>300</fadetime>", "scale")
    if focused:
        out += image(10, 18, 212, 312, "ring.png", vis(f"Control.HasFocus({rid})"), color=GOLD)
    out += image(164, 14, 60, 60, "badge.png", vis(badge), color=GOLD)
    out += label(164, 14, 60, 58, "[B]$INFO[ListItem.Property(badge)][/B]", "font32_title", BG, "center", vis(badge))
    zoom = ('<animation effect="zoom" start="100" end="110" center="116,174" time="200" tween="sine" easing="out">Focus</animation>'
            '<animation effect="zoom" start="110" end="100" center="116,174" time="200" tween="sine">Unfocus</animation>')
    return group(out, anim=zoom if focused else "")


def row(n):
    rid = FIRST_ROW + n
    last = n == ROW_COUNT - 1
    up, down = (rid - 1 if n else SETTINGS), (rid if last else rid + 1)
    size = f"<width>1920</width><height>{ROW_H}</height>"
    return group(
        label(LEFT, 0, 1200, 40, f"[B]{win(f'head{rid}')}[/B]", "font30_title")
        + f'<control type="list" id="{rid}"><left>{LEFT - 16}</left><top>36</top><width>{1920 - LEFT + 16}</width><height>376</height>'
          f"<onup>{up}</onup><ondown>{down}</ondown><onleft>{rid}</onleft><onright>{rid}</onright>"
          '<orientation>horizontal</orientation><scrolltime tween="sine" easing="out">250</scrolltime><preloaditems>2</preloaditems>'
          f'<itemlayout width="232" height="376">{card(rid, False)}</itemlayout>'
          f'<focusedlayout width="232" height="376">{card(rid, True)}</focusedlayout></control>',
        "!" + empty(f"head{rid}"), pos=size)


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
             f"<label></label><ondown>{FIRST_ROW}</ondown></control>")
    home += (f'<control type="grouplist" id="100"><left>0</left><top>{ROW_TOP}</top><width>1920</width><height>{1080 - ROW_TOP}</height>'
             '<orientation>vertical</orientation><itemgap>0</itemgap><scrolltime tween="sine" easing="out">350</scrolltime>'
             + "".join(row(n) for n in range(ROW_COUNT))
             # blank space so the last row can scroll up to the top like the others
             + image(0, 0, 10, 1080 - ROW_TOP - ROW_H, "white.png", color="00FFFFFF") + "</control>")
    body += group(home, f"{loaded} + {empty('mode')}", fade())

    # One movie: the rest of its details and the Play button
    movie = headline(650)
    movie += label(LEFT, 674, 980, 160, win("plot"), "font30_title", "FFE2E8F0", kind="textbox")
    movie += label(LEFT, 846, 1300, 36, win("specs"), "font27", DIM)
    movie += pill(PLAY, LEFT, 912, "Play", "!" + empty("ready"))
    movie += pill(BACK, LEFT, 912, "Back", empty("ready"))
    movie += label(420, 912, 900, 72, win("note"), "font27", DIM)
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
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<window>\n<defaultcontrol>{FIRST_ROW}</defaultcontrol>\n<controls>\n'
            + body.replace("</control><control", "</control>\n<control") + "\n</controls>\n</window>\n")


if __name__ == "__main__":
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(window())
    print("wrote", OUT)
