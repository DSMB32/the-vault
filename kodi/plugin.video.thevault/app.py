"""The Vault's full-screen movie-night window."""
import os
import sys
import random
import threading
import time
import urllib.parse

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon("plugin.video.thevault")
PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
sys.path.insert(0, os.path.join(PATH, "resources", "lib"))
import vault  # noqa: E402

KEEP = 150                           # same numbers as in build_skin.py
ROW_IDS = [KEEP] + list(range(101, 141))
ROW_COUNT = len(ROW_IDS)
PLAY, BACK, DONE, START_OVER, SETTINGS, RETRY, SKIP, PICK = 200, 201, 202, 203, 90, 91, 300, 400
TAG_KEYS = ["4k", "hd", "dv", "hdr", "atmos", "71", "51", "imax", "en", "es", "cc"]   # same as build_skin.py
PAUSE_KEYS = (12, 79, 229)
GO_BACK = (9, 10, 92)                # parent folder, previous menu, back
MENU = 117
PLAY_KEYS = (68, 79, 229)            # play, play, play/pause on the remote
VOTES_EVERY, FILES_EVERY = 8, 45     # seconds
CATALOG_CHECK = 600                   # seconds between checks of the site's movie list
QR = "qr"                            # the "Scan to vote" card
SURPRISE = "surprise"                # the "Surprise Me" card at the front of Tonight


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
        self.files, self.intros, self.share_error, self.files_at = {}, {}, None, 0
        self.extras = {}      # movies in Drive that the website doesn't list
        self.rows = []        # [(heading, [movie ids])], top to bottom; rows[0] is Keep Watching
        self.progress = {}    # where each movie was stopped
        self.info = {u: i for u, i in vault._load(os.path.join(PROFILE, "fileinfo.json"), {}).items()
                     if isinstance(i, dict) and i.get("v") == vault.INFO_VERSION}  # files seen before (read again if older)
        self.info_lock = threading.Lock()
        self.waiting = 0      # pages and Play waiting to read a file: the background reading steps aside
        self.drawn = {}       # what each row control is showing now
        self.here = (0, None)  # the row and movie that are selected
        self.open = None      # the movie whose page is open
        self.previous = None  # what the screen showed before a movie, to come back to it as it was
        self.left_to_play = False
        self.surprised = []   # the last few Surprise Me picks, so pressing it again shows something else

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
            self.progress = vault.load_progress(PROFILE)
            self.rows = [keep_row(self.progress, self.movies)] + self.rows[1:]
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
        keep = ("movies", "art", "state", "files", "intros", "share_error", "files_at", "extras", "rows", "here", "open", "progress")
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
        elif a == MENU:  # holding OK (or the menu button)
            if self.getFocusId() == KEEP and not self.getProperty("mode"):
                self.keep_menu()
            else:
                self.settings()
        elif a in PLAY_KEYS and not xbmc.Player().isPlayingVideo():
            if not self.open and self.here[1] == SURPRISE:  # Play on Surprise Me: skip the page, just play
                self.play(self.pick_surprise())
            else:
                self.play(self.open or self.here[1])
        else:
            self.follow()

    def keep_menu(self):
        """Hold OK on a Keep Watching movie: remove it, or start it over."""
        self.follow()
        mid = self.here[1]
        if mid not in self.progress:
            return
        title = self.movies[mid]["title"]
        pick = choose(title, vault.time_left(self.progress[mid]).capitalize(),
                      [("Remove from Keep Watching", "It stays in its other rows"), ("Start Over", "From the beginning")])
        if pick == 0:
            progress = vault.load_progress(PROFILE)
            progress.pop(mid, None)
            vault.save_progress(PROFILE, progress)
            self.progress = progress
            with self.lock:
                self.rows = [keep_row(progress, self.movies)] + self.rows[1:]
            self.draw()
            self.focus(0 if self.rows[0][1] else self.first_row())
        elif pick == 1:
            self.play(mid, fresh=True)

    def onClick(self, control):
        if control in ROW_IDS:
            self.follow()
            self.open_page(self.here[1])
        elif control == PLAY:
            self.play(self.open)
        elif control == START_OVER:
            self.play(self.open, fresh=True)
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
        n = row_of(self.getFocusId())
        if 0 <= n < len(self.rows):
            spot = self.getControl(ROW_IDS[n]).getSelectedPosition()
            ids = self.rows[n][1]
            if 0 <= spot < len(ids):
                self.here = (n, ids[spot])
                self.headline(ids[spot])

    def headline(self, mid):
        if mid == QR:
            values = {"title": "Vote from your phone", "meta": self.getProperty("status"),
                      "logo": "", "flag": "", "fanart": ""}
        elif mid == SURPRISE:
            values = {"title": "Surprise Me", "meta": "A movie you haven't seen yet, ready to play",
                      "logo": "", "flag": "", "fanart": ""}
        else:
            m, a = self.movies.get(mid, {}), self.art.get(mid) or {}
            hours, mins = divmod(int(a.get("runtime") or 0), 60)
            length = f"{hours}h {mins}m" if hours else (f"{mins}m" if mins else "")
            votes = self.state["tally"].get(mid, 0)
            winner = (self.state["winner"] or {}).get("id")
            flag = "TONIGHT'S MOVIE" if mid == winner else (
                "IN THE LEAD" if votes and not winner and votes == max(self.state["tally"].values()) else
                vault.time_left(self.progress[mid]) if mid in self.progress else
                "SURPRISE PICK" if self.surprised and mid == self.surprised[-1] and mid == self.open else "")
            meta = [str(m.get("year") or ""), length, a.get("genre"), plural(votes, "vote") if votes else ""]
            values = {"title": m.get("title", ""), "meta": "   ·   ".join(x for x in meta if x),
                      "logo": a.get("logo", ""), "flag": flag, "fanart": a.get("fanart", "")}
        self.meta_base = values["meta"]
        for k, v in values.items():
            self.setProperty(k, v)

    def open_page(self, mid):
        if mid == SURPRISE:
            mid = self.pick_surprise()
            if not mid:
                return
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

    def pick_surprise(self):
        """A random movie that can play now; its page opens with Play ready."""
        mid = vault.surprise(self.movies, self.state, self.files, self.progress, self.surprised[-5:])
        if mid:
            self.surprised = (self.surprised + [mid])[-5:]
        return mid

    def page_details(self):
        m, a = self.movies.get(self.open, {}), self.art.get(self.open) or {}
        ready = self.open in self.files
        resume = self.resume_file(self.open)
        more = [f"{m['ratio']}:1" if m.get("ratio") else "", f"★ {a['score']}" if a.get("score") else ""]
        self.setProperty("meta", "   ·   ".join(x for x in [getattr(self, "meta_base", "")] + more if x))
        self.setProperty("plot", shorten(a.get("plot", "")))
        self.show_tags(final=False)
        if ready:
            self.learn(self.open)
            mid = self.open
            # don't keep the badges waiting long if the file is slow to answer
            threading.Timer(2.5, lambda: self.open == mid and not self.closing.is_set()
                            and not self.getProperty("tagsready") and self.show_tags()).start()
        self.setProperty("ready", "1" if ready else "")
        self.setProperty("resume", "1" if resume else "")
        self.setProperty("playlabel", "Resume" if resume else "Play")
        self.setProperty("note", "" if ready else (
            "Open Share Movies on the Mac to play" if self.share_error else "Couldn't find this one in your movies"))

    def first_file(self, mid):
        p = self.progress.get(mid)
        return self.resume_file(mid) if p else (self.files.get(mid) or [None])[0]

    def show_tags(self, final=True):
        """Set the page's badges. They appear together, once the file's own details are known
        (or after a short wait, from the file's name and the website)."""
        mid = self.open
        f = self.first_file(mid) if mid in self.files else None
        known = not f or f["url"] in self.info or not f["name"].lower().endswith(".mkv")
        if not (known or final):
            self.setProperty("tagsready", "")
            for k in TAG_KEYS:  # nothing left over from the last movie
                self.setProperty(f"tag_{k}", "")
            return
        keys = vault.tags(self.movies.get(mid, {}), f, self.info.get(f["url"]) if f else None) if f else []
        for k in TAG_KEYS:
            self.setProperty(f"tag_{k}", "1" if k in keys else "")
        self.setProperty("tagsready", "1")

    def prefetch(self):
        """Read every movie's details in the background (about a second each), so pages open with their badges."""
        if getattr(self, "prefetching", False):
            return
        self.prefetching = True

        def run():
            try:
                order = [i for _, ids in self.rows for i in ids] + list(self.files)
                for mid in dict.fromkeys(order):
                    if self.closing.is_set() or xbmc.Player().isPlayingVideo():
                        return
                    f = self.first_file(mid) if mid in self.files else None
                    if f and f["url"] not in self.info and f["name"].lower().endswith(".mkv"):
                        self.info_for(f, background=True)
            finally:
                self.prefetching = False
        threading.Thread(target=run, daemon=True).start()

    def learn(self, mid):
        """Read what's inside the movie's files (audio tracks, 4K, HDR) in the background, once per file."""
        files = self.files.get(mid) or []
        first = self.first_file(mid)
        todo = [first] + ([] if vault.episode(files[0]) else [f for f in files[:4] if f is not first])
        todo = [f for f in todo if f and f["url"] not in self.info and f["name"].lower().endswith(".mkv")]
        if not todo:
            return

        def read():
            for f in todo:
                if self.closing.is_set():
                    return
                self.info_for(f)
                if f is todo[0] and self.open == mid and not self.closing.is_set():
                    self.show_tags()
        threading.Thread(target=read, daemon=True).start()

    def info_for(self, f, background=False):
        if f["name"].lower().endswith(".mkv"):
            if background:
                while self.waiting and not self.closing.is_set():
                    time.sleep(0.1)
            else:
                self.waiting += 1
            try:
                return self._read_info(f)
            finally:
                if not background:
                    self.waiting -= 1
        return self.info.get(f["url"])

    def _read_info(self, f):
        with self.info_lock:  # waits for a read already under way (at most about a second)
            if f["url"] not in self.info:
                try:
                    self.info[f["url"]] = vault.file_info(f["url"])
                    vault._save(os.path.join(PROFILE, "fileinfo.json"), self.info)
                except Exception as e:
                    xbmc.log(f"The Vault: couldn't read the tracks of {f['name']}: {e}", xbmc.LOGINFO)
            return self.info.get(f["url"])

    def close_page(self):
        self.open = None
        self.setProperty("mode", "")
        xbmc.sleep(60)
        self.focus(*self.here)

    def focus(self, n=0, mid=None):
        if n >= len(self.rows) or not self.rows[n][1]:
            n = self.first_row()
        ids = self.rows[n][1]
        if mid in ids:
            self.getControl(ROW_IDS[n]).selectItem(ids.index(mid))
        self.setFocusId(ROW_IDS[n])
        self.follow()

    def first_row(self):
        return next((n for n, (_, ids) in enumerate(self.rows) if ids), 1)

    def resume_file(self, mid):
        """The file to resume this movie from, or None."""
        p = self.progress.get(mid)
        if not p:
            return None
        name = same_name(p["url"])
        return next((f for f in self.files.get(mid, []) if same_name(f["url"]) == name), None)

    # ---------- keeping it live ----------
    def worker(self, first=True):
        monitor = xbmc.Monitor()
        while not self.closing.is_set() and not monitor.abortRequested():
            if first or not xbmc.Player().isPlayingVideo():
                try:
                    self.refresh(first)
                    if first:
                        self.clearProperty("loading")
                        xbmc.sleep(60)
                        n = self.first_row()
                        top = self.rows[n][1]
                        self.focus(n, top[1] if top[0] == QR and len(top) > 1 else top[0])
                    first = False
                except Exception as e:
                    xbmc.log(f"The Vault: {e!r}", xbmc.LOGWARNING)
                    if first:
                        self.clearProperty("loading")
                        self.setProperty("error", "Couldn't open The Vault. Check the Wi-Fi and try again.")
                        xbmc.sleep(60)
                        self.setFocusId(RETRY)
                        return
            for _ in range(VOTES_EVERY * 2):
                if self.closing.is_set() or monitor.waitForAbort(0.5):
                    return

    def refresh(self, first=False):
        # Opening uses the saved movie list (instant); after that the site's list is checked in the background,
        # at most every 10 minutes, so a movie added to the site shows up without waiting.
        movies, key = vault.load_catalog(PROFILE, setting("site_url", "https://dsmb32.github.io/the-vault/"),
                                         max_age=vault.CATALOG_MAX_AGE if first else CATALOG_CHECK)
        state = vault.load_state()
        if set(movies) | set(self.extras) != set(self.movies or {}):
            self.files_at = 0  # new movies: look for their files now
        if time.time() - self.files_at > FILES_EVERY:
            self.load_files(movies)
        movies = {**movies, **{i: m for i, m in self.extras.items() if i not in movies}}

        winner = state["winner"]["id"] if state["winner"] else None
        ranked = sorted(state["tally"], key=lambda i: (i != winner, -state["tally"][i], i))
        if winner and winner not in ranked:
            ranked.insert(0, winner)
        self.progress = vault.load_progress(PROFILE)
        rows = [keep_row(self.progress, movies)]
        picks = vault.tonight(movies, state, self.files, self.progress)
        if winner:
            rows.append(("Tonight's movie", ranked))
        elif ranked:
            rows.append(("Tonight's votes", [QR] + ranked))
            rows.append(("Tonight", [SURPRISE] + picks))
        else:
            rows.append(("Tonight", [QR, SURPRISE] + picks))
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
            extras = vault.only_in_drive(movies, drive)
            if self.open in self.extras:  # its page is open: keep it until it's closed
                extras.setdefault(self.open, self.extras[self.open])
            self.extras = extras
            movies = {**movies, **extras}
            self.files, self.share_error = vault.match_files(movies, drive), None
            # A copy on the Mac beats streaming the same movie from Drive.
            for mid, found in vault.match_files(movies, local).items():
                names = {f["name"] for f in found}
                self.files[mid] = found + [f for f in self.files.get(mid, []) if f["name"] not in names]
            # Intros: a Dolby Atmos one for Atmos movies, Dolby's Spheres for the rest. Copies on the Mac first.
            self.intros = {}
            if setting("intro", "true") == "true":
                for kind, names in (("atmos", setting("atmos_intros", "Leaf, Unfold")),
                                    ("imax", setting("imax_intros", "IMAX Cinema Reimagined")),
                                    ("other", setting("other_intros", "Spheres v2"))):
                    found = (vault.find_intro(local, n) or vault.find_intro(drive, n) for n in names.split(","))
                    self.intros[kind] = list({f["url"]: f for f in found if f}.values())
            if setting("marvel", "true") == "true":  # Infinity Vision, part of every Marvel movie
                name = setting("marvel_intro", "Infinity Vision")
                found = vault.find_intro(local, name) or vault.find_intro(drive, name)
                self.intros["marvel"] = [found] if found else []
        except Exception as e:
            self.files, self.intros, self.share_error = {}, {}, str(e)
        self.prefetch()
        self.files_at = time.time()

    # ---------- drawing ----------
    def draw(self):
        """Redraw only the rows that changed, keeping the same movie selected."""
        with self.lock:
            focused = row_of(self.getFocusId())
            votes_row = self.rows[1][0] in ("Tonight's movie", "Tonight's votes") if len(self.rows) > 1 else False
            for n in range(ROW_COUNT):
                heading, ids = self.rows[n] if n < len(self.rows) else ("", [])
                badges = [str(self.state["tally"].get(i) or "") if n == 1 and votes_row else "" for i in ids]
                if n == 0:  # Keep Watching: wide stills, a bar and the time left
                    posters = [((self.art.get(i) or {}).get("fanart", ""), self.bar(i), self.left(i)) for i in ids]
                else:
                    posters = [(self.art.get(i) or {}).get("poster", "") for i in ids]
                want = (heading, ids, badges, posters)
                if self.drawn.get(n, ("", [], [], [])) == want:
                    continue
                control = self.getControl(ROW_IDS[n])
                if self.drawn.get(n, ("", []))[1] != ids:
                    keep = self.here[1] if n == focused else None
                    control.reset()
                    control.addItems([self.card(i) for i in ids])
                    if keep in ids:
                        control.selectItem(ids.index(keep))
                for i, badge, poster in zip(range(len(ids)), badges, posters):
                    li = control.getListItem(i)
                    li.setProperty("badge", badge)
                    if n == 0:
                        li.setArt({"thumb": poster[0]})
                        li.setProperty("bar", poster[1])
                        li.setProperty("left", vault.time_left(self.progress[ids[i]]))
                        li.setProperty("sub", poster[2])
                    else:
                        li.setArt({"poster": poster})
                self.setProperty(f"head{ROW_IDS[n]}", heading)
                self.drawn[n] = want
            # With Keep Watching empty, Up from the first poster row goes to the gear.
            self.getControl(ROW_IDS[1]).controlUp(self.getControl(KEEP if self.rows and self.rows[0][1] else SETTINGS))
            if self.open:
                self.headline(self.open)
                self.page_details()
            else:
                self.follow()

    def bar(self, mid):
        p = self.progress[mid]
        return f"bar_{max(1, min(20, round(20 * p['pos'] / max(p['total'], 1)))):02d}.png"

    def left(self, mid):
        """'Continue', or 'Continue · S1, E3' for a series."""
        p = self.progress[mid]
        return " · ".join(x for x in ("Continue", p.get("label")) if x)

    def card(self, mid):
        li = xbmcgui.ListItem("" if mid in (QR, SURPRISE) else self.movies.get(mid, {}).get("title") or mid, offscreen=True)
        if mid == QR:
            li.setProperty("qr", "1")
        elif mid == SURPRISE:
            li.setProperty("surprise", "1")
        return li

    # ---------- playing ----------
    def play(self, mid, fresh=False):
        found = self.files.get(mid)
        if not found:
            return
        title = self.movies[mid]["title"]
        f = None if fresh else self.resume_file(mid)
        tracks = []
        start = 0 if f is None else max(0, self.progress[mid]["pos"] - 5)
        audio = self.progress[mid].get("audio") if f is not None else None
        if f is None:
            pick = 0
            if len(found) > 1:  # a series, or more than one version of the movie
                heading = "Choose an episode" if vault.episode(found[0]) else "Choose a version"
                versions = [vault.choice(x, self.info.get(x["url"])) for x in found]
                pick = choose(heading, title, versions)
                if pick < 0:
                    return
            f = found[pick]
            info = self.info_for(f)
            tracks = vault.mark_atmos([dict(t) for t in (info or {}).get("audio", [])],
                                      "atmos" in vault.tags(self.movies[mid], f, info))
            if len(tracks) > 1:  # choose the audio before it starts, like Apple TV
                liked = setting("audio_language")
                usual = lambda a: not a.get("commentary") and (a["lang"] == "English" or a["lang"].startswith("Spanish"))
                default = next((i for i, a in enumerate(tracks) if a["lang"] == liked and not a.get("commentary")),
                               next((i for i, a in enumerate(tracks) if a.get("default") and usual(a)),
                                    next((i for i, a in enumerate(tracks) if usual(a)), 0)))
                # Within the same language, the best sound: Atmos first, then the most channels.
                best = lambda a: (bool(a.get("atmos")), a["ch"])
                same = [i for i, a in enumerate(tracks) if a["lang"] == tracks[default]["lang"] and not a.get("commentary")]
                default = max(same, key=lambda i: best(tracks[i])) if same else default
                audio = choose("Audio", title, [vault.audio_label(a) for a in tracks], default)
                if audio < 0:
                    return
                ADDON.setSetting("audio_language", tracks[audio]["lang"])
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        playlist.clear()
        # The intro is for starting a movie, not for coming back to one or for episodes:
        # Leaf or Unfold before Dolby Atmos, Spheres before everything else.
        # IMAX movies get IMAX's intro (half the time when they're Dolby Atmos too).
        tags = vault.tags(self.movies[mid], f, self.info.get(f["url"]))
        atmos = tracks[audio]["atmos"] if (tracks and audio is not None and 0 <= audio < len(tracks)) else "atmos" in tags
        imax = "imax" in tags and self.intros.get("imax") and (not atmos or random.random() < 0.5)
        kind = "imax" if imax else "atmos" if atmos else "other"
        pool = [i for i in self.intros.get(kind, []) if i["url"] != f["url"]] or self.intros.get("other", [])
        intro = random.choice(pool) if (pool and start == 0 and not vault.episode(f)) else None
        reachable(f["url"])  # refreshes what Kodi remembers about the movie's folder
        if intro and not reachable(intro["url"]):
            intro = None  # never let an intro stand between you and the movie
        if intro:
            playlist.add(intro["url"], xbmcgui.ListItem("Intro", offscreen=True))
        # Marvel movies open with Infinity Vision, right before the movie, and it can't be skipped.
        marvel = next(iter(self.intros.get("marvel", [])), None)
        if (start or vault.episode(f) or not marvel or not reachable(marvel["url"])
                or not vault.is_marvel(self.movies[mid], setting("marvel_sagas", "Marvel Cinematic Universe"))):
            marvel = None
        if marvel:
            playlist.add(marvel["url"], xbmcgui.ListItem("Infinity Vision", offscreen=True))
        a = self.art.get(mid) or {}
        li = xbmcgui.ListItem(title, offscreen=True)
        li.setArt({"poster": a.get("poster", ""), "thumb": a.get("poster", ""), "fanart": a.get("fanart", "")})
        if start:
            li.setProperty("StartOffset", str(start))
        playlist.add(f["url"], li)
        xbmc.executebuiltin("PlayerControl(RepeatOff)")
        xbmc.Player().play(playlist)
        e = vault.episode(f)
        # Kodi keeps this window on top of the picture, so step aside until the movie ends.
        self.left_to_play = {"mid": mid, "title": title, "url": f["url"], "audio": audio,
                             "intro": intro["url"] if intro else None,
                             "marvel": marvel["url"] if marvel else None, "label": f"S{e[0]}, E{e[1]}" if e else ""}
        self.closing.set()
        self.close()


def keep_row(progress, movies):
    ids = [i for i in progress if i in movies]
    return ("Keep Watching" if ids else "", ids)


class Picker(xbmcgui.WindowXMLDialog):
    """Apple TV-style list: which version, which episode, which audio."""

    def onInit(self):
        self.setProperty("heading", self.heading)
        self.setProperty("sub", self.sub)
        control = self.getControl(PICK)
        control.reset()
        items = []
        for name, detail in self.items:
            li = xbmcgui.ListItem(name, offscreen=True)
            li.setLabel2(detail)
            items.append(li)
        control.addItems(items)
        control.selectItem(self.start)
        self.setFocusId(PICK)

    def onClick(self, control):
        if control == PICK:
            self.choice = self.getControl(PICK).getSelectedPosition()
            self.close()

    def onAction(self, action):
        if action.getId() in GO_BACK:
            self.close()


def choose(heading, sub, items, start=0):
    """Index of the chosen item, or -1 for Back."""
    dialog = Picker("vault-pick.xml", PATH, "Default", "1080i")
    dialog.heading, dialog.sub, dialog.items, dialog.start, dialog.choice = heading, sub, items, start, -1
    dialog.doModal()
    picked = dialog.choice
    del dialog
    return picked


def row_of(control_id):
    return ROW_IDS.index(control_id) if control_id in ROW_IDS else -1


def same_name(url):
    """A file's name from its address, however Kodi spells it."""
    return urllib.parse.unquote((url or "").split("|")[0]).rstrip("/").rsplit("/", 1)[-1]


class SkipIntro(xbmcgui.WindowXMLDialog):
    """The Skip Intro button shown over the intro."""

    def __init__(self, *args, **kwargs):
        self.done = False

    def onInit(self):
        self.setFocusId(SKIP)

    def onClick(self, control):
        if control == SKIP:
            self.done = True
            xbmc.Player().playnext()
            self.close()

    def onAction(self, action):
        a = action.getId()
        if a in GO_BACK:
            self.done = True
            self.close()
        elif a in PAUSE_KEYS:
            xbmc.Player().pause()
        elif a == 13:  # Stop
            self.done = True
            xbmc.Player().stop()
            self.close()


class PartOfMovie(xbmcgui.WindowXMLDialog):
    """An invisible window over Infinity Vision: no Skip Intro button, and the arrows and OK do nothing.
    Pause works, and Back or Stop leaves for The Vault, the same as during the movie."""

    def __init__(self, *args, **kwargs):
        self.left = False

    def onInit(self):
        self.setFocusId(SKIP)

    def onAction(self, action):
        a = action.getId()
        if a in PAUSE_KEYS:
            xbmc.Player().pause()
        elif a in GO_BACK or a == 13:  # Back, Stop
            self.left = True
            xbmc.Player().stop()
            self.close()


def remember(job, pos, total):
    """Save where the movie was stopped, or forget it once it's (nearly) over."""
    if total < 600:
        return
    progress = vault.load_progress(PROFILE)
    if pos / total >= 0.93:            # the credits: it's finished
        progress.pop(job["mid"], None)
    elif pos >= 10:                    # it really started
        progress[job["mid"]] = {"url": job["url"], "pos": int(pos), "total": int(total),
                                "at": int(time.time()), "label": job["label"], "audio": job.get("audio")}
    else:
        return
    vault.save_progress(PROFILE, progress)


def report(job, trace):
    """When a movie ends in its first half minute, send what happened (and the end of Kodi's log) to the Mac,
    so it can be looked into. Only to the Mac that runs Share Movies; nothing happens if it isn't listening."""
    try:
        import urllib.request
        host = urllib.parse.urlparse(setting("share_url", "http://192.168.1.37:8080/Movies/")).hostname
        try:
            with open(xbmcvfs.translatePath("special://logpath/kodi.log"), encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-400:]
        except Exception as e:
            tail = [f"(couldn't read kodi.log: {e})"]
        body = ("\n".join([f"The Vault {ADDON.getAddonInfo('version')}: {job['title']}", *trace, "", "---- kodi.log ----"])
                + "\n" + "".join(tail)).encode("utf-8")
        urllib.request.urlopen(urllib.request.Request(f"http://{host}:8081/vault-report", data=body), timeout=5)
    except Exception:
        pass


def reachable(url):
    """Can Kodi open this file? Kodi remembers folder listings, so a file added since it last looked
    seems missing until the folder is read again."""
    try:
        if xbmcvfs.exists(url):
            return True
        xbmcvfs.listdir(url.rsplit("/", 1)[0] + "/")
        return xbmcvfs.exists(url)
    except Exception:
        return False


def watch(job):
    """Look after the movie while it plays: Skip Intro, Back, and remembering where it got to."""
    monitor, player = xbmc.Monitor(), xbmc.Player()
    began, trace, state = time.time(), [], None

    def note(text):
        trace.append(f"{time.time() - began:6.1f}s  {text}")
        xbmc.log(f"The Vault: {text}", xbmc.LOGINFO)
    for _ in range(240):  # a movie from Drive can take a few seconds to open
        if player.isPlayingVideo():
            xbmc.executebuiltin("ActivateWindow(fullscreenvideo)")
            xbmc.executebuiltin("PlayerControl(RepeatOff)")  # now it applies to what's playing
            break
        if monitor.waitForAbort(0.25):
            return
    else:
        xbmc.log(f"The Vault: {job['title']} didn't start", xbmc.LOGWARNING)
        xbmcgui.Dialog().notification("The Vault", f"Couldn't start {job['title']}. Check that Share Movies is open.",
                                      xbmcgui.NOTIFICATION_WARNING, 6000)
        report(job, ["never started playing within 60 seconds"])
        return
    skip, skipped, last, saved, away, quiet, tuned = None, False, None, 0, 0, 0, False
    seen, nudged, clock = None, time.time(), None  # which file has been full screen; where its clock was
    current, since = None, time.time()             # the file playing now, and since when
    stuck = 0                                      # seconds the intro has gone without a picture
    marvel, cover = vault.PartOfTheMovie(), None   # Infinity Vision: part of the movie, so no skipping it
    while not monitor.abortRequested():
        playing = player.isPlayingVideo()
        try:
            now = same_name(player.getPlayingFile()) if playing else ""
        except RuntimeError:  # it stopped in between
            now, playing = "", False
        in_intro = bool(job["intro"]) and now == same_name(job["intro"])
        if in_intro and skip is None and not skipped:
            skip = SkipIntro("vault-skip.xml", PATH, "Default", "1080i")
            skip.show()
        if skip and (skip.done or not in_intro):
            skipped = True
            skip.close()
            skip = None
        in_marvel = bool(job.get("marvel")) and now == same_name(job["marvel"])
        if in_marvel and cover is None:
            cover = PartOfMovie("vault-lock.xml", PATH, "Default", "1080i")
            cover.show()
        if cover and cover.left:
            note("left during Infinity Vision: back to The Vault")
            cover.close()
            return
        if cover and not in_marvel and playing:
            cover.close()
            cover = None
        if job.get("marvel") and playing and now == same_name(job["url"]) and marvel.go_back():
            note("Infinity Vision was skipped: playing it first")
            player.play(xbmc.PlayList(xbmc.PLAYLIST_VIDEO), startpos=1 if job["intro"] else 0)
            tuned, last, stuck = False, None, 0
            monitor.waitForAbort(0.5)
            continue
        if playing and now == same_name(job["url"]):
            if job.get("audio") is not None and not tuned:  # the audio chosen before it started
                try:
                    if len(player.getAvailableAudioStreams()) > job["audio"]:
                        player.setAudioStream(job["audio"])
                        tuned = True
                except RuntimeError:
                    pass
            try:
                pos, total = player.getTime(), player.getTotalTime()
                # While Kodi hands over (or fails to open the movie) it can report the movie's name with the
                # intro's clock: never save a position from something shorter than 10 minutes.
                if total >= 600:
                    last = (pos, total)
            except RuntimeError:
                pass
            if last and time.time() - saved > 15:
                remember(job, *last)
                saved = time.time()
        # Back during the movie leaves the picture while Kodi keeps playing it: stop and go back to The Vault.
        # That only counts once the picture has been full screen; before that it's still loading.
        # It must be this same file, already seen full screen, with its clock running: while a file opens,
        # or Kodi hands over from the intro to the movie, it isn't full screen but nothing is moving yet.
        full = xbmc.getCondVisibility("Window.IsActive(fullscreenvideo) | Window.IsVisible(fullscreenvideo)")
        try:
            at = player.getTime() if playing else None
        except RuntimeError:
            at = None
        running = at is not None and clock is not None and clock[0] == now and at > clock[1] + 0.2
        clock = (now, at) if at is not None else None
        if now != current:
            current, since = now, time.time()
        paused = xbmc.getCondVisibility("Player.Paused")
        if in_marvel and at is not None:
            try:
                back = marvel.tick(at, player.getTotalTime(), paused, time.time(), since)
                if back is not None:
                    note(f"Infinity Vision was fast-forwarded: back to {back:.1f}s")
                    if xbmc.getCondVisibility("Player.Forwarding"):
                        xbmc.executebuiltin("PlayerControl(Play)")  # back to normal speed
                    player.seekTime(back)
            except RuntimeError:
                pass
        # The first 10 seconds of each video never count as Back: Kodi switches screens while it opens a file
        # (and between the intro and the movie). If the picture isn't full screen then, put it back.
        settling = time.time() - since < 10
        if full and playing:
            seen = now
        elif playing and (seen != now or settling or in_intro or in_marvel) and time.time() - nudged > 2:
            xbmc.executebuiltin("ActivateWindow(fullscreenvideo)")
            nudged = time.time()
            note("not full screen yet: asked for full screen")
        # An intro the projector can't show (no picture, or frozen) is skipped after a few seconds.
        if (in_intro and not skipped) or (in_marvel and not marvel.over):
            stuck = 0 if ((full and running) or paused) else stuck + 0.5
            if stuck >= 12:
                note("the intro isn't showing: skipping it")
                threading.Thread(target=report, args=(job, list(trace)), daemon=True).start()
                stuck, skipped = 0, True
                marvel.over = marvel.over or in_marvel
                if skip:
                    skip.close()
                    skip = None
                player.playnext()
        loading = xbmc.getCondVisibility("Player.Caching")
        away = away + 0.5 if (playing and seen == now and not settling and running and not (skip or cover or full)
                              and not loading) else 0
        has_media = xbmc.getCondVisibility("Player.HasMedia")
        now_state = (playing, now[:40], bool(full), running, bool(loading), player.isPlaying(), bool(has_media))
        if now_state != state:
            state = now_state
            note("video %s | file %s | full screen %s | clock running %s | loading %s | playing %s | has media %s"
                 % now_state)
        if away >= 1.5:
            note("Back pressed during the movie: stopping")
            player.stop()
            break
        # Nothing playing: the movie's over. Before the movie starts, allow a few seconds between it and the intro.
        quiet = 0 if (player.isPlaying() or has_media) else quiet + 0.5
        if quiet >= (1.5 if (last and last[0] > 5) else 8):
            note("nothing playing any more: back to The Vault")
            break
        monitor.waitForAbort(0.5)
    if skip:
        skip.close()
    if cover:
        cover.close()
    if last:
        remember(job, *last)
    if not (last and last[0] > 30):
        report(job, trace)


HOME = xbmcgui.Window(10000)
TOKEN = f"{time.time():.6f}"


def current():
    """Only one The Vault runs at a time: opening it again retires the older one."""
    return HOME.getProperty("thevault.instance") == TOKEN


def guard(window):
    """Close this window if a newer The Vault has started (an old one stuck behind a Kodi message, say)."""
    while not window.closing.wait(1):
        if not current():
            window.left_to_play = None
            window.close()
            return


def wait_for_messages(monitor):
    """Let Kodi's own messages (like "Playback failed") close first: Kodi won't open a window over them."""
    for _ in range(240):
        if not xbmc.getCondVisibility("System.HasActiveModalDialog") or monitor.waitForAbort(0.5):
            return


def run():
    HOME.setProperty("thevault.instance", TOKEN)
    monitor = xbmc.Monitor()
    previous = None
    while not monitor.abortRequested() and current():
        wait_for_messages(monitor)
        if not current():
            return
        window = VaultWindow("vault-home.xml", PATH, "Default", "1080i")
        window.previous = previous
        threading.Thread(target=guard, args=(window,), daemon=True).start()
        window.doModal()
        window.closing.set()
        job, previous = window.left_to_play, window.snapshot()
        del window
        if not job or not current():
            return
        watch(job)
        previous["open"] = job["mid"]  # come back to the movie's page


if __name__ == "__main__":
    run()
