"""The Vault for Kodi: tonight's votes and winner, and one click to play it from the Mac."""
import os
import sys
import time
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
sys.path.insert(0, os.path.join(ADDON_PATH, "resources", "lib"))
import vault  # noqa: E402


def kodi_fetch(url):
    """Download with Kodi itself (its own certificates), for when Python's HTTPS fails."""
    f = xbmcvfs.File(url)
    try:
        data = f.readBytes()
    finally:
        f.close()
    if not data:
        raise IOError(f"Kodi couldn't download {url}")
    return bytes(data)


vault.FALLBACK_FETCH = kodi_fetch

BASE = sys.argv[0]
HANDLE = int(sys.argv[1])
ARGS = dict(urllib.parse.parse_qsl(sys.argv[2][1:] if len(sys.argv) > 2 else ""))
ICON = os.path.join(ADDON_PATH, "resources", "icon.png")
FANART = os.path.join(ADDON_PATH, "resources", "fanart.jpg")
GOLD = "FFF5C518"


def setting(key, default=""):
    return ADDON.getSetting(key) or default


def url_for(**kw):
    return BASE + "?" + urllib.parse.urlencode(kw)


def label_title(m):
    return f"{m['title']} ({m['year']})" if m.get("year") else m["title"]


def load():
    return vault.load_all(
        PROFILE,
        setting("site_url", "https://dsmb32.github.io/the-vault/"),
        setting("share_url", "http://192.168.1.37:8080/Movies/"),
        setting("intro_match", "Leaf") if setting("intro", "true") == "true" else None,
    )


def make_item(label, plot="", poster=None, movie=None):
    li = xbmcgui.ListItem(label)
    li.setArt({"icon": poster or ICON, "thumb": poster or ICON, "poster": poster or ICON, "fanart": FANART})
    try:  # Kodi 20+
        tag = li.getVideoInfoTag()
        tag.setPlot(plot)
        if movie:
            tag.setTitle(movie["title"])
            tag.setYear(int(movie["year"]))
            tag.setMediaType("movie")
    except AttributeError:
        info = {"plot": plot}
        if movie:
            info.update(title=movie["title"], year=int(movie["year"]), mediatype="movie")
        li.setInfo("video", info)
    return li


def add(li, url, folder=False):
    xbmcplugin.addDirectoryItem(HANDLE, url, li, isFolder=folder)


def movie_item(data, mid, extra=""):
    m = data["movies"].get(mid) or {"id": mid, "title": mid.replace("_", " ").title(), "year": 0}
    f = data["files"].get(mid)
    lines = []
    if m.get("audio"):
        lines.append(f"Audio: {m['audio']}")
    if m.get("saga"):
        lines.append(f"Collection: {m['saga']}")
    lines.append(f"File: {f['name']}" if f else "Not found in Share Movies on the Mac.")
    label = f"{label_title(m)}{extra}"
    if not f:
        label += "  [COLOR FFFF6B6B]· not on Mac[/COLOR]"
    li = make_item(label, "\n".join(lines), data["posters"].get(mid) or None, m)
    return li, url_for(action="play", id=mid)


# ---------- screens ----------
def root():
    xbmcplugin.setPluginCategory(HANDLE, "The Vault")
    xbmcplugin.setContent(HANDLE, "movies")
    try:
        data = load()
    except Exception as e:
        add(make_item("[COLOR FFFF6B6B]Couldn't reach The Vault[/COLOR]", f"{e}\n\nCheck the internet, then Refresh."),
            url_for(action="refresh"))
        add(make_item("Refresh"), url_for(action="refresh"))
        xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)
        return

    st = data["state"]
    if data["share_error"]:
        add(make_item("[COLOR FFFF6B6B]Can't reach the Mac[/COLOR] · open Share Movies, then Refresh",
                      f"Tried {setting('share_url', 'http://192.168.1.37:8080/Movies/')}\n{data['share_error']}\n\n"
                      "Double-click Share Movies on the Mac. If the Mac's address changed, fix it in the add-on settings."),
            url_for(action="refresh"))

    w = st["winner"]
    if w:
        li, u = movie_item(data, w["id"])
        n = w.get("votes", 0)
        li.setLabel(f"[B][COLOR {GOLD}]TONIGHT'S MOVIE[/COLOR][/B]  {li.getLabel()}")
        try:
            li.getVideoInfoTag().setPlot(f"Picked with {n} vote{'s' if n != 1 else ''}. Select to play"
                                         f"{' with your intro' if data['intro'] else ''}.")
        except AttributeError:
            pass
        add(li, u)
    else:
        picks = st["max_picks"]
        add(make_item(f"[B]Voting open[/B] · {st['voters']} voted · "
                      f"{'unlimited' if not picks else picks} pick{'s' if picks != 1 else ''} each",
                      "Vote on your phone at dsmb32.github.io/the-vault.\n"
                      "The admin picks the winner on the website; then Refresh here and it shows up on top."),
            url_for(action="refresh"))

    ranked = sorted(st["tally"].items(), key=lambda kv: (-kv[1], data["movies"].get(kv[0], {}).get("title", kv[0])))
    top = ranked[0][1] if ranked else 0
    for mid, votes in ranked:
        if w and mid == w["id"]:
            continue
        star = f"[COLOR {GOLD}]★[/COLOR] " if votes == top and not w else ""
        li, u = movie_item(data, mid, f"  [COLOR FFAAAAAA]· {votes} vote{'s' if votes != 1 else ''}[/COLOR]")
        li.setLabel(star + li.getLabel())
        add(li, u)
    if not ranked and not w:
        add(make_item("[COLOR FFAAAAAA]No votes yet[/COLOR]", "Votes show up here as people pick on their phones."),
            url_for(action="refresh"))

    add(make_item(f"Watched ({len(st['history'])})", "Movie nights already picked in The Vault."),
        url_for(action="history"), folder=True)
    add(make_item("Refresh", "Get the latest votes."), url_for(action="refresh"))
    add(make_item("Settings", "Mac address, intro video."), url_for(action="settings"))
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def history():
    xbmcplugin.setPluginCategory(HANDLE, "Watched")
    xbmcplugin.setContent(HANDLE, "movies")
    data = load()
    for h in data["state"]["history"]:
        when = time.strftime("%b %d, %Y", time.localtime(h.get("at", 0) / 1000)) if h.get("at") else ""
        li, u = movie_item(data, h["id"], f"  [COLOR FFAAAAAA]· {when}[/COLOR]" if when else "")
        add(li, u)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


def play(mid):
    data = load()
    f = data["files"].get(mid)
    m = data["movies"].get(mid, {"title": mid, "year": ""})
    if not f:
        xbmcgui.Dialog().ok("The Vault", f"{m['title']} isn't in Share Movies on the Mac.\n"
                                         "Put the file in the Movies folder (or a folder inside it) and try again.")
        return
    playlist = xbmc.PlayList(getattr(xbmc, "PLAYLIST_VIDEO", 1))
    playlist.clear()
    intro = data["intro"]
    if intro and intro["url"] != f["url"]:
        playlist.add(intro["url"], make_item("Intro"))
    poster = data["posters"].get(mid) or None
    playlist.add(f["url"], make_item(label_title(m), poster=poster, movie=m if m.get("year") else None))
    xbmc.Player().play(playlist)


action = ARGS.get("action")
if action == "play":
    play(ARGS.get("id", ""))
elif action == "history":
    history()
elif action == "refresh":
    xbmc.executebuiltin("Container.Refresh")
elif action == "settings":
    ADDON.openSettings()
    xbmc.executebuiltin("Container.Refresh")
elif action == "list":  # the plain list, handy for testing
    root()
else:
    # The real screen is a full-screen window, so tell Kodi there is no list to show and open it.
    xbmcplugin.endOfDirectory(HANDLE, succeeded=False, cacheToDisc=False)
    xbmc.executebuiltin(f"RunScript({os.path.join(ADDON_PATH, 'app.py')})")
