"""The Vault's full-screen movie-night window."""
import os
import sys
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon("plugin.video.thevault")
PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
sys.path.insert(0, os.path.join(PATH, "resources", "lib"))
import vault  # noqa: E402

FIRST_ROW, ROW_COUNT = 101, 40       # same numbers as in build_skin.py
PLAY, BACK, DONE, SETTINGS, RETRY = 200, 201, 202, 90, 91
GO_BACK = (9, 10, 92)                # parent folder, previous menu, back
MENU = 117
PLAY_KEYS = (68, 79, 229)            # play, play, play/pause on the remote
VOTES_EVERY, FILES_EVERY = 8, 45     # seconds
QR = "qr"                            # the "Scan to vote" card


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


def setting(key, default=""):
    return ADDON.getSetting(key) or default


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def shorten(text, limit=230):
    """Keep the plot to the lines that fit, ending on a whole word."""
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


class VaultWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs):
        self.started = False
        self.closing = threading.Event()
        self.lock = threading.RLock()
        self.movies, self.art, self.state = {}, {}, None
        self.files, self.intro, self.share_error, self.files_at = {}, None, None, 0
        self.rows = []        # [(heading, [movie ids])], top to bottom
        self.drawn = {}       # what each row control is showing now
        self.here = (0, None)  # the row and movie that are selected
        self.open = None      # the movie whose page is open
        self.previous = None  # what the screen showed before a movie, to come back to it as it was
        self.left_to_play = False

    # ---------- Kodi events ----------
    def onInit(self):
        if self.started:  # a movie ended and this window came back: Kodi may have emptied the rows
            if self.rows:
                self.drawn = {}
                self.draw()
                if self.open:
                    self.setFocusId(PLAY)
                else:
                    self.focus(*self.here)
            return
        self.started = True
        self.start()

    def start(self):
        if self.previous:  # back from a movie: show what was there, no loading screen
            self.__dict__.update(self.previous)
            self.drawn = {}
            self.setProperty("status", self.previous["status"])
            self.draw()
            xbmc.sleep(60)
            if self.open:
                self.page_details()
                self.setProperty("mode", "movie")
                xbmc.sleep(60)
                self.setFocusId(PLAY if self.open in self.files else BACK)
            else:
                self.focus(*self.here)
            threading.Thread(target=self.worker, args=(False,), daemon=True).start()
            return
        self.setProperty("loading", "1")
        threading.Thread(target=self.worker, daemon=True).start()

    def snapshot(self):
        keep = ("movies", "art", "state", "files", "intro", "share_error", "files_at", "rows", "here", "open")
        return {**{k: getattr(self, k) for k in keep}, "status": self.getProperty("status")}

    def onFocus(self, control):
        self.follow()

    def onAction(self, action):
        a = action.getId()
        if a in GO_BACK:
            if self.getProperty("mode"):
                self.close_page()
            else:
                self.closing.set()
                self.close()
        elif a == MENU:
            self.settings()
        elif a in PLAY_KEYS and not xbmc.Player().isPlayingVideo():
            self.play(self.open or self.here[1])
        else:
            self.follow()

    def onClick(self, control):
        if FIRST_ROW <= control < FIRST_ROW + ROW_COUNT:
            self.follow()
            self.open_page(self.here[1])
        elif control == PLAY:
            self.play(self.open)
        elif control in (BACK, DONE):
            self.close_page()
        elif control == SETTINGS:
            self.settings()
        elif control == RETRY:
            self.clearProperty("error")
            self.start()

    def settings(self):
        ADDON.openSettings()
        self.files_at = 0

    # ---------- what's selected ----------
    def follow(self):
        """Show the selected movie's name and artwork behind the rows."""
        if self.open or not self.rows:
            return
        n = self.getFocusId() - FIRST_ROW
        if 0 <= n < len(self.rows):
            spot = self.getControl(FIRST_ROW + n).getSelectedPosition()
            ids = self.rows[n][1]
            if 0 <= spot < len(ids):
                self.here = (n, ids[spot])
                self.headline(ids[spot])

    def headline(self, mid):
        if mid == QR:
            values = {"title": "Vote from your phone", "meta": self.getProperty("status"),
                      "logo": "", "flag": "", "fanart": ""}
        else:
            m, a = self.movies.get(mid, {}), self.art.get(mid) or {}
            hours, mins = divmod(int(a.get("runtime") or 0), 60)
            length = f"{hours}h {mins}m" if hours else (f"{mins}m" if mins else "")
            votes = self.state["tally"].get(mid, 0)
            winner = (self.state["winner"] or {}).get("id")
            flag = "TONIGHT'S MOVIE" if mid == winner else (
                "IN THE LEAD" if votes and not winner and votes == max(self.state["tally"].values()) else "")
            meta = [str(m.get("year") or ""), length, a.get("genre"), plural(votes, "vote") if votes else ""]
            values = {"title": m.get("title", ""), "meta": "   ·   ".join(x for x in meta if x),
                      "logo": a.get("logo", ""), "flag": flag, "fanart": a.get("fanart", "")}
        for k, v in values.items():
            self.setProperty(k, v)

    def open_page(self, mid):
        if mid == QR:
            self.setProperty("mode", "qr")
            xbmc.sleep(60)
            self.setFocusId(DONE)
            return
        if not mid:
            return
        self.open = mid
        self.headline(mid)
        self.page_details()
        self.setProperty("mode", "movie")
        xbmc.sleep(60)  # let the page's buttons appear before moving to one
        self.setFocusId(PLAY if mid in self.files else BACK)

    def page_details(self):
        m, a = self.movies.get(self.open, {}), self.art.get(self.open) or {}
        ready = self.open in self.files
        specs = [m.get("audio"), f"{m['ratio']}:1" if m.get("ratio") else "",
                 f"{a['score']} / 10" if a.get("score") else ""]
        self.setProperty("plot", shorten(a.get("plot", "")))
        self.setProperty("specs", "   ·   ".join(x for x in specs if x))
        self.setProperty("ready", "1" if ready else "")
        self.setProperty("note", "" if ready else (
            "Open Share Movies on the Mac to play" if self.share_error else "Couldn't find this one in your movies"))

    def close_page(self):
        self.open = None
        self.setProperty("mode", "")
        xbmc.sleep(60)
        self.focus(*self.here)

    def focus(self, n=0, mid=None):
        if n >= len(self.rows):
            n = 0
        ids = self.rows[n][1]
        if mid in ids:
            self.getControl(FIRST_ROW + n).selectItem(ids.index(mid))
        self.setFocusId(FIRST_ROW + n)
        self.follow()

    # ---------- keeping it live ----------
    def worker(self, first=True):
        monitor = xbmc.Monitor()
        while not self.closing.is_set() and not monitor.abortRequested():
            if first or not xbmc.Player().isPlayingVideo():
                try:
                    self.refresh()
                    if first:
                        self.clearProperty("loading")
                        xbmc.sleep(60)
                        top = self.rows[0][1]
                        self.focus(0, top[1] if top[0] == QR and len(top) > 1 else top[0])
                    first = False
                except Exception as e:
                    xbmc.log(f"The Vault: {e!r}", xbmc.LOGWARNING)
                    if first:
                        self.clearProperty("loading")
                        self.setProperty("error", "Couldn't reach The Vault. Check the projector's Wi-Fi.")
                        xbmc.sleep(60)
                        self.setFocusId(RETRY)
                        return
            for _ in range(VOTES_EVERY * 2):
                if self.closing.is_set() or monitor.waitForAbort(0.5):
                    return

    def refresh(self):
        movies, key = vault.load_catalog(PROFILE, setting("site_url", "https://dsmb32.github.io/the-vault/"))
        state = vault.load_state()
        if time.time() - self.files_at > FILES_EVERY:
            self.load_files(movies)

        winner = state["winner"]["id"] if state["winner"] else None
        ranked = sorted(state["tally"], key=lambda i: (i != winner, -state["tally"][i], i))
        if winner and winner not in ranked:
            ranked.insert(0, winner)
        if winner:
            rows = [("Tonight's movie", ranked)]
        elif ranked:
            rows = [("Tonight's votes", [QR] + ranked)]
        else:
            rows = [("Ideas for tonight", [QR] + vault.ideas(movies, state))]
        # Once most of the Vault can play there's no need to single those movies out.
        if self.files and len(self.files) < len(movies) / 2:
            rows.append(("Ready to play", sorted(self.files, key=lambda i: movies[i]["title"])))
        rows += vault.collections(movies)
        watched = list(dict.fromkeys(h["id"] for h in state["history"]))
        rows = rows[:ROW_COUNT - 1] + ([("Watched", watched)] if watched else [])

        self.art = vault.load_art(PROFILE, key, list(movies.values()))
        self.movies, self.state, self.rows = movies, state, rows
        self.setProperty("status", "1 person voted" if state["voters"] == 1 else f"{state['voters']} people voted"
                         if state["voters"] else "Nobody has voted yet")
        self.draw()

    def load_files(self, movies):
        """Movies on the Mac, plus the ones the Mac passes along from Google Drive."""
        share = setting("share_url", "http://192.168.1.37:8080/Movies/")
        try:
            local = vault.list_share(share)
            drive = vault.list_drive(share)
            self.files, self.share_error = vault.match_files(movies, drive), None
            # A copy on the Mac beats streaming the same movie from Drive.
            for mid, found in vault.match_files(movies, local).items():
                names = {f["name"] for f in found}
                self.files[mid] = found + [f for f in self.files.get(mid, []) if f["name"] not in names]
            wanted = setting("intro_match", "Leaf") if setting("intro", "true") == "true" else None
            self.intro = vault.find_intro(local, wanted) or vault.find_intro(drive, wanted)
        except Exception as e:
            self.files, self.intro, self.share_error = {}, None, str(e)
        self.files_at = time.time()

    # ---------- drawing ----------
    def draw(self):
        """Redraw only the rows that changed, keeping the same movie selected."""
        with self.lock:
            focused = self.getFocusId() - FIRST_ROW
            for n in range(ROW_COUNT):
                heading, ids = self.rows[n] if n < len(self.rows) else ("", [])
                badges = [str(self.state["tally"].get(i) or "") if n == 0 else "" for i in ids]
                posters = [(self.art.get(i) or {}).get("poster", "") for i in ids]
                want = (heading, ids, badges, posters)
                if self.drawn.get(n, ("", [], [], [])) == want:
                    continue
                control = self.getControl(FIRST_ROW + n)
                if self.drawn.get(n, ("", []))[1] != ids:
                    keep = self.here[1] if n == focused else None
                    control.reset()
                    control.addItems([self.card(i) for i in ids])
                    if keep in ids:
                        control.selectItem(ids.index(keep))
                for i, badge, poster in zip(range(len(ids)), badges, posters):
                    li = control.getListItem(i)
                    li.setProperty("badge", badge)
                    li.setArt({"poster": poster})
                self.setProperty(f"head{FIRST_ROW + n}", heading)
                self.drawn[n] = want
            if self.open:
                self.headline(self.open)
                self.page_details()
            else:
                self.follow()

    def card(self, mid):
        li = xbmcgui.ListItem("" if mid == QR else self.movies.get(mid, {}).get("title") or mid, offscreen=True)
        if mid == QR:
            li.setProperty("qr", "1")
        return li

    # ---------- playing ----------
    def play(self, mid):
        found = self.files.get(mid)
        if not found:
            return
        pick = 0
        if len(found) > 1:  # a series, or more than one version of the movie
            heading = "Choose an episode" if vault.episode(found[0]) else "Choose a version"
            pick = xbmcgui.Dialog().select(heading, [vault.describe(f) for f in found])
            if pick < 0:
                return
        f = found[pick]
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        playlist.clear()
        if self.intro and self.intro["url"] != f["url"] and not vault.episode(f):
            playlist.add(self.intro["url"], xbmcgui.ListItem("Intro", offscreen=True))
        a = self.art.get(mid) or {}
        li = xbmcgui.ListItem(self.movies[mid]["title"], offscreen=True)
        li.setArt({"poster": a.get("poster", ""), "thumb": a.get("poster", ""), "fanart": a.get("fanart", "")})
        playlist.add(f["url"], li)
        xbmc.Player().play(playlist)
        # Kodi keeps this window on top of the picture, so step aside until the movie ends.
        self.left_to_play = li.getLabel()
        self.closing.set()
        self.close()


def watch(title):
    """Wait for the movie to start and end. False if it never started."""
    monitor, player = xbmc.Monitor(), xbmc.Player()
    busy = lambda: player.isPlaying() or xbmc.getCondVisibility("Player.HasMedia")
    for _ in range(240):  # a movie from Drive can take a few seconds to open
        if player.isPlayingVideo():
            xbmc.executebuiltin("ActivateWindow(fullscreenvideo)")
            break
        if monitor.waitForAbort(0.25):
            return True
    else:
        xbmc.log(f"The Vault: {title} didn't start", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification("The Vault", f"Couldn't start {title}. Check that Share Movies is open.",
                                      xbmcgui.NOTIFICATION_WARNING, 6000)
        return False
    quiet = 0
    while quiet < 8 and not monitor.abortRequested():  # 8 s of nothing: between the intro and the movie isn't the end
        quiet = 0 if busy() else quiet + 0.5
        monitor.waitForAbort(0.5)
    return True


def run():
    previous = None
    while not xbmc.Monitor().abortRequested():
        window = VaultWindow("vault-home.xml", PATH, "Default", "1080i")
        window.previous = previous
        window.doModal()
        window.closing.set()
        title, previous = window.left_to_play, window.snapshot()
        del window
        if not title:
            return
        watch(title)


if __name__ == "__main__":
    run()
