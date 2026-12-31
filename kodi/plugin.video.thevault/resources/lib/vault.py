"""The Vault for Kodi: everything that doesn't need Kodi itself.

Reads tonight's votes from the Vault's Firebase database (read-only, public paths only),
the movie list from the live website, posters from TMDB (the same way the site does),
and finds each movie's file on the Mac's Share Movies server.
Nothing here ever writes to Firebase.
"""
import concurrent.futures
import html
import json
import os
import random
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

FIREBASE = "https://the-vault-c719f-default-rtdb.firebaseio.com"
TMDB_API = "https://api.themoviedb.org/3"
UA = "TheVault-Kodi/1.0"
VIDEO_EXT = (".mkv", ".mp4", ".m4v", ".mov", ".avi", ".ts", ".m2ts", ".webm")
SKIP_WORDS = (" trailer ", " teaser ", " sample ", " featurette ", " featurettes ",
              " trailers and intros ", " music dolby atmos ")
# File names that don't contain the website's title.
OTHER_NAMES = {"X2: X-Men United": "X2", "The Polar Express": "Polar Express", "The Dog Stars": "The Dog Starts"}
# Marvel Studios movies the website keeps in other collections.
MARVEL_STUDIOS = {"Spider-Man: Homecoming", "Spider-Man: Far From Home", "Spider-Man: No Way Home",
                  "Spider-Man: Brand New Day", "Deadpool & Wolverine"}
EPISODE = re.compile(r"\bS(\d{1,2})\W?E(\d{1,3})\b", re.I)
CATALOG_MAX_AGE = 6 * 3600


# Set by default.py to Kodi's own downloader, used if Python's HTTPS certificates are missing.
FALLBACK_FETCH = None


# ---------- small helpers ----------
def fetch(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.URLError as e:
        import ssl
        if FALLBACK_FETCH and url.startswith("https:") and isinstance(getattr(e, "reason", None), ssl.SSLError):
            return FALLBACK_FETCH(url)
        raise


def fetch_retry(url, timeout=8):
    """One more try: the first request after the projector wakes up sometimes times out."""
    try:
        return fetch(url, timeout)
    except Exception:
        time.sleep(1)
        return fetch(url, timeout)


def get_json(path):
    body = fetch_retry(f"{FIREBASE}/{path}.json").decode("utf-8")
    return json.loads(body) if body else None


def slug(s):
    """Same as the site's slug(): ballots are stored under slug(title_year)."""
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]", "_", s.lower()))


def norm(s):
    """Lowercase, no accents, words separated by single spaces, padded so ' x ' matches whole words."""
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower()).strip() + " "


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)  # Kodi doesn't create it on a first install
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


# ---------- catalog (from the live site) ----------
ENTRY = re.compile(r'^\s*\{\s*(?P<body>(?:id:\s*"[^"]*",\s*)?title:\s*"(?:[^"\\]|\\.)*",.*?\byear:\s*\d{4}.*)$', re.M)


def _field(body, name):
    m = re.search(r'\b' + name + r':\s*"((?:[^"\\]|\\.)*)"', body)
    return json.loads(f'"{m.group(1)}"') if m else None


def parse_catalog(page):
    movies = {}
    for m in ENTRY.finditer(page):
        body = m.group("body")
        title = _field(body, "title")
        year = int(re.search(r'\byear:\s*(\d{4})', body).group(1))
        mid = _field(body, "id") or slug(f"{title}_{year}")
        movies[mid] = {
            "id": mid, "title": title, "year": year,
            "saga": _field(body, "saga"), "audio": _field(body, "audio"),
            "tag": _field(body, "tag"), "poster": _field(body, "poster"),
            "media": _field(body, "media") or "movie",
        }
    es = re.search(r"const TITLES_ES\s*=\s*\{(.*?)\n\s*\};", page, re.S)
    if es:
        for k, v in re.findall(r'"([^"]+)"\s*:\s*"((?:[^"\\]|\\.)*)"', es.group(1)):
            if k in movies:
                movies[k]["title_es"] = json.loads(f'"{v}"')
    ratios = re.search(r"const RATIOS\s*=\s*\{(.*?)\n\s*\};", page, re.S)
    if ratios:
        for k, v in re.findall(r'"([^"]+)"\s*:\s*(\[[^\]]*\]|[\d.]+)', ratios.group(1)):
            if k in movies:
                movies[k]["ratio"] = " / ".join(f"{float(x):.2f}" for x in re.findall(r"[\d.]+", v))
    key = re.search(r'TMDB_KEY\s*=\s*"([0-9a-fA-F]+)"', page)
    return movies, (key.group(1) if key else None)


def load_catalog(profile, site_url, max_age=CATALOG_MAX_AGE):
    """The site's movie list: the saved copy if it's newer than max_age seconds, else fetched again."""
    path = os.path.join(profile, "catalog2.json")
    cached = _load(path, None)
    if cached and time.time() - cached.get("at", 0) < max_age:
        return cached["movies"], cached.get("tmdb")
    try:
        movies, tmdb = parse_catalog(fetch_retry(site_url, timeout=12).decode("utf-8"))
        if movies:
            _save(path, {"at": time.time(), "movies": movies, "tmdb": tmdb})
            return movies, tmdb
    except Exception:
        pass
    if cached:
        return cached["movies"], cached.get("tmdb")
    raise RuntimeError("Couldn't load the movie list from the Vault website.")


# ---------- tonight's session (Firebase, read-only) ----------
def load_state():
    session_id = get_json("active_session")
    session = (get_json(f"sessions/{session_id}") if session_id else None) or {}
    tally, voters = {}, 0
    for ballot in (session.get("ballots") or {}).values():
        if not isinstance(ballot, dict):
            continue
        picks = [k for k, v in ballot.items() if v is True]
        if picks:
            voters += 1
        for k in picks:
            tally[k] = tally.get(k, 0) + 1
    winner = session.get("winner") if session.get("phase") == "winner_declared" else None
    history = get_json("history") or {}
    settings = get_json("settings") or {}
    return {
        "session": session_id,
        "winner": winner if isinstance(winner, dict) and winner.get("id") else None,
        "tally": tally,
        "voters": voters,
        "max_picks": settings.get("maxPicks", 3),
        "history": sorted((h for h in history.values() if isinstance(h, dict) and h.get("id")),
                          key=lambda h: h.get("at", 0), reverse=True),
    }


# ---------- posters (TMDB, like the site) ----------
def _tmdb_search(key, kind, movie, strict):
    q = re.sub(r"\s*\([^)]*\)", "", movie["title"]).replace("*", "").strip()
    url = f"{TMDB_API}/search/{kind}?api_key={key}&query={urllib.parse.quote(q)}"
    if strict:
        url += f"&{'first_air_date_year' if kind == 'tv' else 'year'}={movie['year']}"
    results = json.loads(fetch(url, timeout=6).decode("utf-8")).get("results") or []
    if strict:
        return results[0] if results else None
    for r in results:
        y = (r.get("release_date") or r.get("first_air_date") or "")[:4]
        if y.isdigit() and abs(int(y) - movie["year"]) <= 1:
            return r
    return None


def _poster_for(key, movie):
    if movie.get("poster"):
        return movie["poster"]
    for kind in (["tv", "movie"] if movie.get("media") == "tv" else ["movie", "tv"]):
        for strict in (True, False):
            try:
                hit = _tmdb_search(key, kind, movie, strict)
            except Exception:
                return None  # network trouble: try again next time
            if hit and hit.get("poster_path"):
                return "https://image.tmdb.org/t/p/w500" + hit["poster_path"]
    return ""  # looked, nothing found


def load_posters(profile, key, movies):
    path = os.path.join(profile, "posters.json")
    cache = _load(path, {})
    todo = [m for m in movies if m["id"] not in cache]
    if todo and key:
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            for m, url in zip(todo, pool.map(lambda m: _poster_for(key, m), todo)):
                if url is not None:
                    cache[m["id"]] = url
        _save(path, cache)
    return cache


# ---------- artwork and details for the full-screen window (TMDB) ----------
IMG = "https://image.tmdb.org/t/p/"


def _art_for(key, movie):
    hit = kind = None
    for kind in (["tv", "movie"] if movie.get("media") == "tv" else ["movie", "tv"]):
        for strict in (True, False):
            hit = _tmdb_search(key, kind, movie, strict)
            if hit:
                break
        if hit:
            break
    if not hit:
        return {"poster": movie.get("poster") or ""}
    d = json.loads(fetch(f"{TMDB_API}/{kind}/{hit['id']}?api_key={key}&append_to_response=images"
                         "&include_image_language=en,null", timeout=8).decode("utf-8"))
    logos = [x for x in d.get("images", {}).get("logos", [])
             if x["file_path"].endswith(".png") and x.get("iso_639_1") == "en"]
    poster = d.get("poster_path") or hit.get("poster_path")
    return {
        "poster": movie.get("poster") or (f"{IMG}w500{poster}" if poster else ""),
        "fanart": f"{IMG}w1280{d['backdrop_path']}" if d.get("backdrop_path") else "",
        "logo": f"{IMG}w500{logos[0]['file_path']}" if logos else "",
        "plot": d.get("overview") or "",
        "runtime": d.get("runtime") or 0,
        "genre": (d.get("genres") or [{}])[0].get("name", ""),
        "score": round(d.get("vote_average") or 0, 1),
    }


SHIPPED_ART = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "art.json")


def load_art(profile, key, movies):
    """{movie_id: artwork and details}. Most come with the add-on; newer movies are looked up once and kept."""
    path = os.path.join(profile, "art.json")
    cache = {**_load(SHIPPED_ART, {}), **_load(path, {})}
    todo = [m for m in movies if m["id"] not in cache]
    if todo and key:
        def one(m):
            try:
                return _art_for(key, m)
            except Exception:
                return None  # network trouble: try again next time
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for m, art in zip(todo, pool.map(one, todo)):
                if art is not None:
                    cache[m["id"]] = art
        _save(path, cache)
    return cache


def christmas_season(now=None):
    """Dec 1 through Jan 6 (Dia de Reyes), the same season as the website's Holiday row."""
    t = time.localtime(now or time.time())
    return t.tm_mon == 12 or (t.tm_mon == 1 and t.tm_mday <= 6)


def _fresh(movies, state, playable, progress):
    """Movies that can play now, nobody has watched on movie night, and aren't half-watched; no series."""
    seen = {h["id"] for h in state["history"]}
    return sorted(i for i in playable if i in movies and i not in seen and i not in progress
                  and movies[i].get("media") != "tv")


def tonight(movies, state, playable, progress, count=6, now=None):
    """Tonight's picks: one for the season, one Dolby Atmos showpiece, the rest anything not seen yet.
    The same picks all day (a movie night past midnight still counts), new ones the next day."""
    now = now or time.time()
    rnd = random.Random(time.strftime("%Y-%m-%d", time.localtime(now - 6 * 3600)))
    pool = _fresh(movies, state, playable, progress)
    picks = []

    def take(candidates):
        candidates = [i for i in candidates if i not in picks]
        if candidates and len(picks) < count:
            picks.append(rnd.choice(candidates))

    if christmas_season(now):
        take([i for i in pool if movies[i].get("saga") == "Christmas"])
    take([i for i in pool if "Atmos" in (movies[i].get("audio") or "")])
    rest = [i for i in pool if i not in picks]
    rnd.shuffle(rest)
    return picks + rest[:count - len(picks)]


def surprise(movies, state, playable, progress, avoid=()):
    """Any movie that can play and hasn't been seen, different from the last few surprises."""
    pool = _fresh(movies, state, playable, progress)
    return random.choice([i for i in pool if i not in avoid] or pool) if pool else None


def collections(movies):
    """[(collection name, [movie ids])] in the same order as the website's list."""
    rows = {}
    for i, m in movies.items():
        rows.setdefault(m.get("saga") or "More movies", []).append(i)
    return list(rows.items())


# ---------- where you stopped (Keep Watching) ----------
def load_progress(profile):
    """{movie_id: {url, pos, total, at, label}}: newest first."""
    data = _load(os.path.join(profile, "progress.json"), {})
    # Anything under 10 minutes long was an intro's clock saved by mistake, not a movie.
    data = {k: v for k, v in data.items() if isinstance(v, dict) and v.get("total", 0) >= 600}
    return dict(sorted(data.items(), key=lambda kv: -kv[1].get("at", 0)))


def save_progress(profile, data):
    os.makedirs(profile, exist_ok=True)
    tmp = os.path.join(profile, "progress.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, os.path.join(profile, "progress.json"))


def time_left(p):
    """'1 HR 20 MIN LEFT', like Apple TV."""
    mins = max(1, int((p["total"] - p["pos"]) / 60))
    hours, mins = divmod(mins, 60)
    return (f"{hours} HR {mins} MIN" if hours and mins else f"{hours} HR" if hours else f"{mins} MIN") + " LEFT"


# ---------- what's inside a file: audio tracks, subtitles, 4K, HDR ----------
LANGUAGES = {"eng": "English", "en": "English", "spa": "Spanish", "es": "Spanish", "fre": "French", "fra": "French",
             "fr": "French", "ger": "German", "deu": "German", "de": "German", "ita": "Italian", "it": "Italian",
             "por": "Portuguese", "pt": "Portuguese", "jpn": "Japanese", "ja": "Japanese", "kor": "Korean",
             "ko": "Korean", "chi": "Chinese", "zho": "Chinese", "zh": "Chinese", "rus": "Russian", "ru": "Russian",
             "hin": "Hindi", "tha": "Thai", "pol": "Polish", "tur": "Turkish", "dut": "Dutch", "nld": "Dutch",
             "swe": "Swedish", "dan": "Danish", "nor": "Norwegian", "fin": "Finnish", "cze": "Czech", "ces": "Czech",
             "hun": "Hungarian", "gre": "Greek", "ell": "Greek", "heb": "Hebrew", "ara": "Arabic", "ukr": "Ukrainian",
             "ind": "Indonesian", "may": "Malay", "vie": "Vietnamese", "rum": "Romanian", "ron": "Romanian",
             "hi": "Hindi", "th": "Thai", "pl": "Polish", "tr": "Turkish", "nl": "Dutch", "sv": "Swedish", "da": "Danish",
             "no": "Norwegian", "nb": "Norwegian", "fi": "Finnish", "cs": "Czech", "hu": "Hungarian", "el": "Greek",
             "he": "Hebrew", "ar": "Arabic", "uk": "Ukrainian", "id": "Indonesian", "ms": "Malay", "vi": "Vietnamese",
             "ro": "Romanian", "tam": "Tamil", "ta": "Tamil", "tel": "Telugu", "te": "Telugu", "cat": "Catalan",
             "ca": "Catalan", "baq": "Basque", "eu": "Basque", "glg": "Galician", "gl": "Galician"}
CODECS = {"A_EAC3": "Dolby Digital Plus", "A_AC3": "Dolby Digital", "A_TRUEHD": "Dolby TrueHD", "A_DTS": "DTS",
          "A_FLAC": "FLAC", "A_OPUS": "Opus", "A_VORBIS": "Vorbis", "A_MPEG/L3": "MP3"}
INFO_VERSION = 2  # 2: Atmos read from the sound itself


def _vint(b, i, keep_marker=False):
    first, mask, n = b[i], 0x80, 1
    while n <= 8 and not first & mask:
        mask >>= 1
        n += 1
    if n > 8:
        raise ValueError("bad EBML number")
    v = first if keep_marker else first & (mask - 1)
    for k in range(1, n):
        v = (v << 8) | b[i + k]
    return v, n, v == (1 << (7 * n)) - 1 and not keep_marker  # value, length, unknown size


def _children(b, start, end):
    i = start
    while i < end - 1:
        eid, n1, _ = _vint(b, i, True)
        size, n2, unknown = _vint(b, i + n1)
        data = i + n1 + n2
        if unknown:
            size = end - data
        yield eid, data, size
        i = data + size


def _uint(b, s, n):
    return int.from_bytes(b[s:s + n], "big")


def _text(b, s, n):
    return b[s:s + n].split(b"\0")[0].decode("utf-8", "replace").strip()


def _range(url, start, length, timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": f"bytes={start}-{start + length - 1}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(length)


def _track(b, s, n):
    t = {"type": 0, "codec": "", "name": "", "lang": "eng", "default": True, "forced": False, "ch": 0}
    for eid, d, size in _children(b, s, s + n):
        if eid == 0x83:
            t["type"] = _uint(b, d, size)
        elif eid == 0xD7:
            t["num"] = _uint(b, d, size)
        elif eid == 0x86:
            t["codec"] = _text(b, d, size)
        elif eid == 0x536E:
            t["name"] = _text(b, d, size)
        elif eid == 0x22B59C:
            t["lang"] = _text(b, d, size)
        elif eid == 0x22B59D:
            t["bcp47"] = _text(b, d, size)
        elif eid == 0x88:
            t["default"] = bool(_uint(b, d, size))
        elif eid == 0x55AA:
            t["forced"] = bool(_uint(b, d, size))
        elif eid == 0xE1:  # Audio
            for e2, d2, s2 in _children(b, d, d + size):
                if e2 == 0x9F:
                    t["ch"] = _uint(b, d2, s2)
        elif eid == 0xE0:  # Video
            for e2, d2, s2 in _children(b, d, d + size):
                if e2 == 0xB0:
                    t["w"] = _uint(b, d2, s2)
                elif e2 == 0xBA:
                    t["h"] = _uint(b, d2, s2)
                elif e2 == 0x55B0:  # Colour
                    for e3, d3, s3 in _children(b, d2, d2 + s2):
                        if e3 == 0x55BA:
                            t["transfer"] = _uint(b, d3, s3)
        elif eid == 0x41E4:  # BlockAdditionMapping: Dolby Vision
            for e2, d2, s2 in _children(b, d, d + size):
                if e2 == 0x41E7 and b[d2:d2 + s2] in (b"dvcC", b"dvvC", b"dvwC"):
                    t["dv"] = True
    return t


def read_tracks(url):
    """The tracks of an MKV file, read from its first few hundred KB. Raises if it can't.
    Dolby tracks not named Atmos get "joc": True/False, from their first frames."""
    head = _range(url, 0, 256 * 1024)
    b = head
    eid, n1, _ = _vint(b, 0, True)
    if eid != 0x1A45DFA3:
        raise ValueError("not an MKV file")
    size, n2, _ = _vint(b, n1)
    i = n1 + n2 + size
    eid, n1, _ = _vint(b, i, True)
    size, n2, _ = _vint(b, i + n1)
    seg = i + n1 + n2
    where = None
    for eid, d, size in _children(b, seg, len(b)):
        if eid == 0x1654AE6B and d + size <= len(b):
            return _with_atmos(url, head, seg, [_track(b, d2, s2) for e2, d2, s2 in _children(b, d, d + size) if e2 == 0xAE])
        if eid == 0x114D9B74:  # SeekHead: where Tracks is
            for e2, d2, s2 in _children(b, d, min(d + size, len(b))):
                sid = pos = None
                for e3, d3, s3 in _children(b, d2, d2 + s2):
                    if e3 == 0x53AB:
                        sid = b[d3:d3 + s3]
                    elif e3 == 0x53AC:
                        pos = _uint(b, d3, s3)
                if sid == b"\x16\x54\xae\x6b":
                    where = seg + pos
        if eid == 0x1F43B675 or d + size > len(b):  # a Cluster (the picture itself), or past what was read
            break
    if where is None:
        raise ValueError("no track list found")
    b = _range(url, where, 256 * 1024)
    eid, n1, _ = _vint(b, 0, True)
    size, n2, _ = _vint(b, n1)
    return _with_atmos(url, head, seg, [_track(b, d2, s2) for e2, d2, s2 in _children(b, n1 + n2, n1 + n2 + size) if e2 == 0xAE])


# ---- Atmos inside the sound itself --------------------------------------------------------------------------
# A Dolby Digital Plus track carries Atmos as a flag in each frame's header (JOC, "extension type A");
# a TrueHD track carries it as a fourth layer (a 16-channel presentation). Neither shows in the track's name
# unless whoever made the file wrote it there, so read a few of the first frames.

class _Bits:
    def __init__(self, b, i):
        self.b, self.p = b, i * 8

    def get(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | ((self.b[self.p >> 3] >> (7 - (self.p & 7))) & 1)
            self.p += 1
        return v

    def skip(self, n):
        self.p += n


def _eac3_atmos(b, i):
    """The Atmos flag of the E-AC-3 frame whose sync word is at b[i], or None if it isn't one."""
    r = _Bits(b, i + 2)
    strmtyp = r.get(2)
    r.skip(14)                                   # substream id, frame size
    fscod = r.get(2)
    if fscod == 3:
        r.skip(2)
        numblkscod = 3
    else:
        numblkscod = r.get(2)
    acmod, lfeon, bsid = r.get(3), r.get(1), r.get(5)
    if not 11 <= bsid <= 16 or strmtyp == 3:
        return None
    for _ in range(1 if acmod else 2):
        r.skip(5)                                # dialogue level
        if r.get(1):
            r.skip(8)                            # compression
    if strmtyp == 1 and r.get(1):
        r.skip(16)                               # channel map
    if r.get(1):                                 # mixing metadata
        if acmod > 2:
            r.skip(2)
            if acmod & 1:
                r.skip(6)
            if acmod & 4:
                r.skip(6)
        if lfeon and r.get(1):
            r.skip(5)
        if strmtyp == 0:
            for _ in range(1 if acmod else 2):
                if r.get(1):
                    r.skip(6)
            if r.get(1):
                r.skip(6)
            mixdef = r.get(2)
            if mixdef == 1:
                r.skip(5)
            elif mixdef == 2:
                r.skip(12)
            elif mixdef == 3:
                r.skip((r.get(5) + 2) * 8)
            if acmod < 2:
                for _ in range(1 if acmod else 2):
                    if r.get(1):
                        r.skip(14)
            if r.get(1):
                blocks = (1, 2, 3, 6)[numblkscod]
                for _ in range(blocks):
                    if blocks == 1 or r.get(1):
                        r.skip(5)
    if r.get(1):                                 # informational metadata
        r.skip(5)
        if acmod == 2:
            r.skip(4)
        if acmod >= 6:
            r.skip(2)
        for _ in range(1 if acmod else 2):
            if r.get(1):
                r.skip(8)
        if fscod < 3:
            r.skip(1)
    if strmtyp == 0 and numblkscod != 3:
        r.skip(1)
    if strmtyp == 2 and (numblkscod == 3 or r.get(1)):
        r.skip(6)
    if r.get(1):                                 # additional info: its first byte's last bit is the Atmos flag
        r.skip(6)
        return bool(r.get(8) & 1)
    return False


def _truehd_atmos(b, i):
    """Atmos for the TrueHD major sync at b[i] (0xF8726FBA): four layers, the last a 16-channel presentation."""
    if i + 18 > len(b):
        return None
    return (b[i + 16] >> 4) == 4 and bool(b[i + 17] & 0x80)


def _cluster_at(url, b, seg):
    """Where the first Cluster (the movie's own data) starts, hopping over everything before it."""
    i = seg
    for _ in range(40):
        h, base = (b, 0) if i + 16 <= len(b) else (_range(url, i, 16), i)
        eid, n1, _ = _vint(h, i - base, True)
        size, n2, unknown = _vint(h, i - base + n1)
        if eid == 0x1F43B675:
            return i
        if unknown:
            return None
        i += n1 + n2 + size
    return None


def _blocks(b, start, end):
    """(track number, data) for each block in b[start:end] (clusters, block groups), until the data runs out."""
    i = start
    while i < end - 1:
        eid, n1, _ = _vint(b, i, True)
        size, n2, unknown = _vint(b, i + n1)
        d = i + n1 + n2
        if eid in (0x1F43B675, 0xA0):            # Cluster, BlockGroup: look inside
            yield from _blocks(b, d, min(end, len(b) if unknown else d + size))
        elif eid in (0xA3, 0xA1):                # SimpleBlock, Block
            if d + size > len(b):
                return
            num, n, _ = _vint(b, d)
            yield num, b[d + n + 3:d + size]
        if unknown:
            return
        i = d + size


def _with_atmos(url, head, seg, tracks):
    want = {t["num"]: t["codec"] for t in tracks if t.get("num") and t["type"] == 2
            and t["codec"] in ("A_EAC3", "A_TRUEHD") and "atmos" not in t["name"].lower()}
    if not want:
        return tracks
    found, seen = {}, {}
    try:
        pos = _cluster_at(url, head, seg)
        # 2 MB usually holds every track's first frames; some files put one track's sound further in.
        for size in ((2, 8) if pos is not None else ()):
            if all(n in seen for n in want):
                break
            b = _range(url, pos, size * 1024 * 1024, timeout=30)
            for num, data in _blocks(b, 0, len(b)):
                if num not in want or found.get(num):
                    continue
                sync = b"\x0b\x77" if want[num] == "A_EAC3" else b"\xf8\x72\x6f\xba"
                j = data.find(sync)
                while j >= 0:
                    flag = (_eac3_atmos if want[num] == "A_EAC3" else _truehd_atmos)(data, j)
                    if flag is not None:
                        found[num] = found.get(num, False) or flag
                        seen[num] = seen.get(num, 0) + 1
                        break
                    j = data.find(sync, j + 1)
                if all(found.get(n) or seen.get(n, 0) >= 8 for n in want):
                    break
    except (OSError, ValueError, IndexError):
        pass
    for t in tracks:
        if t.get("num") in found:
            t["joc"] = found[t["num"]]
    return tracks


def language(t):
    """'English', 'Spanish (Latin America)'..."""
    code = (t.get("bcp47") or t.get("lang") or "und").lower()
    name = LANGUAGES.get(code.split("-")[0]) or LANGUAGES.get((t.get("lang") or "").lower(), "")
    extra = (t.get("name") or "").lower()
    if name == "Spanish":
        if "419" in code or any(w in extra for w in ("latin", "latino", "lat ", "méxico", "mexico", "(lat)")):
            name = "Spanish (Latin America)"
        elif code in ("es-es",) or any(w in extra for w in ("castil", "españa", "spain", "european")):
            name = "Spanish (Spain)"
    if name == "Portuguese" and ("br" in code or "brazil" in extra):
        name = "Portuguese (Brazil)"
    return name or "Other language"  # never a track's own name: those often carry a release group's tag


def channels(n):
    return {1: "Mono", 2: "Stereo", 6: "5.1", 7: "6.1", 8: "7.1"}.get(n, f"{n} channels" if n else "")


def file_info(url):
    """Badges and audio choices for one file: {'audio': [...], 'subs': bool, 'res': '4K'|'HD', 'hdr': 'dv'|'hdr'|''}"""
    tracks = read_tracks(url)
    video = next((t for t in tracks if t["type"] == 1), {})
    audio = []
    for t in (t for t in tracks if t["type"] == 2):
        name = t["name"]
        low = name.lower()
        fmt = CODECS.get(t["codec"].split("/")[0] if t["codec"].startswith("A_AAC") else t["codec"],
                         "AAC" if t["codec"].startswith("A_AAC") else t["codec"].replace("A_", ""))
        if t["codec"] == "A_DTS" and ("hd ma" in low or "dts-hd" in low or "master" in low):
            fmt = "DTS-HD Master Audio"
        elif t["codec"] == "A_DTS" and "dts:x" in low.replace(" ", ""):
            fmt = "DTS:X"
        audio.append({"lang": language(t), "format": fmt, "ch": t["ch"], "atmos": "atmos" in low or bool(t.get("joc")), "checked": "joc" in t,
                      "commentary": "comment" in low, "default": t["default"], "title": name})
    transfer = video.get("transfer")
    return {"v": INFO_VERSION, "audio": audio,
            "subs": any(t["type"] == 17 for t in tracks),
            "res": "4K" if (video.get("w") or 0) >= 3200 or (video.get("h") or 0) >= 2000 else "HD",
            "hdr": "dv" if video.get("dv") else "hdr" if transfer in (16, 18) else ""}


ATMOS_FORMATS = ("Dolby Digital Plus", "Dolby TrueHD")


def mark_atmos(tracks, atmos):
    """When the file or the website says Atmos but no track is named that way, it's the biggest Dolby track."""
    if atmos and not any(a.get("atmos") or a.get("checked") for a in tracks):
        dolby = [a for a in tracks if a["format"] in ATMOS_FORMATS and not a.get("commentary")]
        if dolby:
            best = max(dolby, key=lambda a: (a["ch"], a["lang"] == "English"))
            best["atmos"] = True
    return tracks


def audio_label(a):
    """('English', 'Dolby Atmos · Dolby Digital Plus') for one audio track."""
    bits = ["Dolby Atmos" if a.get("atmos") else "", a["format"], "" if a.get("atmos") else channels(a["ch"])]
    if a.get("commentary"):
        bits.append("Commentary")
    return a["lang"], "  ·  ".join(b for b in bits if b)


def tags(movie, f=None, info=None):
    """Which badges a movie's page shows: 4k/hd, dv/hdr, atmos, 71/51, imax, cc."""
    name = " ".join([(f or {}).get("haystack", "")]).lower()
    site = (movie.get("audio") or "").lower()
    main = [a for a in (info or {}).get("audio", []) if not a.get("commentary")]
    best = max(main, key=lambda a: a["ch"]) if main else None
    if any(a.get("checked") for a in main):   # the sound itself was read: that's the truth
        atmos = any(a.get("atmos") for a in main)
    else:
        atmos = any(a.get("atmos") for a in main) or "atmos" in name or (
            "atmos" in site and (best is None or any(a["format"] in ATMOS_FORMATS for a in main)))
    if best:
        ch = best["ch"]
    else:
        ch = 8 if (" 7 1 " in name or "7.1" in site) else 6 if (" 5 1 " in name or "5.1" in site) else 0
    res = (info or {}).get("res") or ("4K" if any(w in name for w in (" 2160p ", " 4k ", " uhd ")) else "HD")
    hdr = (info or {}).get("hdr")
    if hdr is None or (not info):
        hdr = "dv" if any(w in name for w in (" dv ", " dovi ", " dolby vision ")) else "hdr" if " hdr" in name else ""
    keys = ["4k" if res == "4K" else "hd", hdr, "atmos" if atmos else "", "" if atmos else ("71" if ch == 8 else "51" if ch == 6 else ""),
            "imax" if ("imax" in name or "imax" in site) else "",
            "en" if any(a["lang"] == "English" for a in main) else "",
            "es" if any(a["lang"].startswith("Spanish") for a in main) else "",
            "cc" if (info or {}).get("subs") else ""]
    return [k for k in keys if k]


# ---------- files on the Mac (Share Movies) ----------
ROW = re.compile(r'<a href="([^"]+)">.*?</a>(?:</td><td[^>]*>[^<]*</td><td[^>]*>(\d+|-)</td>)?', re.S)


def list_share(share_url, depth=3):
    """Every video file under the share, as [{url, name, haystack, size}]."""
    files, seen = [], set()

    def walk(url, folders, level):
        if url in seen or level > depth:
            return
        seen.add(url)
        page = fetch(url, timeout=6).decode("utf-8", "replace")
        for href, size in ROW.findall(page):
            if href.startswith(("?", "/", "../", "http:", "https:")) or href.startswith("."):
                continue
            name = urllib.parse.unquote(html.unescape(href))
            full = urllib.parse.urljoin(url, href)
            if name.endswith("/"):
                walk(full, folders + [name.rstrip("/")], level + 1)
            elif name.lower().endswith(VIDEO_EXT):
                stem = os.path.splitext(name)[0]
                files.append({
                    "url": full, "name": name,
                    "haystack": norm(" ".join(folders + [stem])),
                    "size": int(size) if size and size.isdigit() else 0,
                })

    walk(share_url if share_url.endswith("/") else share_url + "/", [], 0)
    return files


def list_drive(share_url):
    """The Google Drive movies that Share Movies is passing along: same shape as list_share."""
    try:
        data = json.loads(fetch(urllib.parse.urljoin(share_url, "/drive.json"), timeout=6))
    except Exception:  # an older Share Movies, without Drive: the movies on the Mac still work
        return []
    files = []
    for path, size in data["files"]:
        *folders, name = path.split("/")
        stem, ext = os.path.splitext(name)
        if ext.lower() in VIDEO_EXT:
            files.append({"url": data["base"] + urllib.parse.quote(path), "name": name, "size": size, "drive": True,
                          "haystack": norm(" ".join(folders + [stem]))})
    return files


def _loose(s):
    """norm(), also treating '&' and 'and', and 'III' and '3', as the same."""
    return norm(s).replace(" and ", " ").replace(" iii ", " 3 ")


def match_files(movies, files):
    """{movie_id: [its files, best first]}. For a series, its episodes in order."""
    titles = []
    for m in movies.values():
        for t in {m["title"], m.get("title_es") or m["title"], OTHER_NAMES.get(m["title"], m["title"])}:
            n = _loose(t)
            if len(n.strip()) >= 2:
                titles.append((n, m))
    found = {}
    for f in files:
        hay = f["haystack"]
        if any(w in hay for w in SKIP_WORDS):
            continue
        hay = _loose(hay)
        years = {int(y) for y in re.findall(r" ((?:19|20)\d\d)(?= )", hay)}
        best = None
        for n, m in titles:
            if n not in hay:
                continue
            if years and m["year"] not in years and not episode(f):  # later seasons have later years
                continue
            # Longer titles are more specific ("spider man no way home" beats "spider man"),
            # and a matching year in the name breaks ties.
            score = (len(n), m["year"] in years)
            if best is None or score > best[0]:
                best = (score, m)
        if best:
            found.setdefault(best[1]["id"], []).append(f)
    for fs in found.values():
        if all(episode(f) for f in fs):
            fs.sort(key=episode)
        else:
            fs.sort(key=lambda f: -f["size"])
    return found


def only_in_drive(movies, files):
    """Movies in Drive that the website doesn't list: they show up in Kodi and nowhere else.
    Title and year come from the file's name, or its folder's; without a year, it's left out."""
    listed = {f["url"] for fs in match_files(movies, files).values() for f in fs}
    extras = {}
    for f in files:
        if f["url"] in listed or episode(f) or any(w in f["haystack"] for w in SKIP_WORDS):
            continue
        folder = urllib.parse.unquote(f["url"]).split("/")[-2]
        for name in (os.path.splitext(f["name"])[0], folder):
            clean = " ".join(re.sub(r"[._]+", " ", re.sub(r"^\s*(?:\[[^\]]*\]\s*)+", "", name)).split())
            m = re.match(r"(.*\S)\W+((?:19|20)\d\d)(?!\d)", clean)
            title = m[1].strip(" -([") if m else ""
            if title:
                break
        else:
            continue
        year, saga = int(m[2]), None
        for other in movies.values():  # "Avengers Something" belongs with "Avengers: Infinity War"
            series, colon, _ = other["title"].partition(":")
            if colon and _loose(title).startswith(_loose(series)) and len(title) > len(series) + 1:
                title, saga = f"{series}: {title[len(series):].strip(' :-')}", other.get("saga")
                break
        tag = re.match(r"\s*\[(HAR|Scope)\]", folder)
        mid = slug(f"{title}_{year}")  # the same id the site would give it, if it's ever added there
        if mid not in movies:
            extras[mid] = {"id": mid, "title": title, "year": year, "saga": saga, "audio": None,
                           "tag": tag[1] if tag else None, "poster": None, "media": "movie"}
    return extras


def episode(f):
    """(season, episode) from a file name, or None for a movie."""
    e = EPISODE.search(f["name"])
    return (int(e[1]), int(e[2])) if e else None


def describe(f):
    """One line that tells this file apart from the movie's other versions or episodes."""
    e, stem = episode(f), os.path.splitext(f["name"])[0]
    if e:
        name = re.sub(r"[\[(].*", "", EPISODE.split(stem)[-1])          # drop "(1080p ...)"
        name = re.split(r"\b(?:1080p|2160p|720p)\b", name.replace(".", " "))[0].replace("_", " ")
        name = " ".join(name.split()).strip(" -")
        return f"Season {e[0]}, Episode {e[1]}" + (f"  ·  {name}" if name else "")
    return f"{stem}  ·  {f['size'] / 1e9:.1f} GB" + ("" if f.get("drive") else "  ·  On the Mac")


def choice(f, info=None):
    """(name, detail) for the version or episode picker, e.g. ('HAR  ·  IMAX  ·  Dolby Atmos', 'English, Hindi  ·  6.8 GB')."""
    e, stem = episode(f), os.path.splitext(f["name"])[0]
    if e:
        line = describe(f).split("  ·  ", 1)
        return (line[1] if len(line) > 1 else line[0]), f"Season {e[0]}, Episode {e[1]}"
    folder = urllib.parse.unquote(f["url"]).rstrip("/").rsplit("/", 2)[-2] if "/" in f["url"] else ""
    tag = re.match(r"\s*\[([^\]]{1,12})\]", f["name"]) or re.match(r"\s*\[([^\]]{1,12})\]", folder)
    own = " " + norm(stem) + " "  # this file's own name, not its folder's
    audio = (info or {}).get("audio", [])
    words = ([tag[1]] if tag else []) + [w for k, w in (
        (" imax ", "IMAX"), (" open matte ", "Open Matte"), (" extended ", "Extended"), (" directors cut ", "Director's Cut"),
        (" theatrical ", "Theatrical"), (" remastered ", "Remastered"), (" 2160p ", "4K"), (" remux ", "Remux"),
        (" bluray ", "Blu-ray"), (" web dl ", "WEB"), (" webrip ", "WEB")) if k in own]
    if any(a.get("atmos") for a in audio) or " atmos " in own:
        words.append("Dolby Atmos")
    langs = []
    for a in audio:
        if not a.get("commentary") and a["lang"] not in langs:
            langs.append(a["lang"])
    detail = "  ·  ".join(x for x in (", ".join(langs), f"{f['size'] / 1e9:.1f} GB", "" if f.get("drive") else "On the Mac") if x)
    return ("  ·  ".join(dict.fromkeys(words)) if words else stem[:60]), detail


def find_intro(files, text):
    n = norm(text or "")
    if not n.strip():
        return None
    hits = [f for f in files if n in f["haystack"]]
    return min(hits, key=lambda f: len(f["name"])) if hits else None


def is_marvel(movie, sagas="Marvel Cinematic Universe"):
    """Does this movie open with Infinity Vision? sagas: the collections that do, separated by commas."""
    wanted = {norm(s) for s in sagas.split(",") if s.strip()}
    return norm(movie.get("saga") or "") in wanted or movie["title"] in MARVEL_STUDIOS


class PartOfTheMovie:
    """Keeps an eye on an intro that can't be skipped (Infinity Vision).

    Kodi obeys the remote's Next and fast-forward whatever is on the screen, so they can't be blocked;
    instead, this notices the jump and says where to go back to. It gives up after a few tries, and
    when the intro never played at all, so that it can never stand between you and the movie."""
    SLACK = 1.5   # seconds the clock may run ahead of real time
    END = 2.0     # this close to the end counts as watched
    TRIES = 5

    def __init__(self):
        self.pos, self.at, self.total = None, None, 0
        self.played, self.tries, self.over = False, 0, False

    def tick(self, pos, total, paused, now, since):
        """Its clock says pos (of total) at time now; it opened at since. Returns where to seek back to, or None."""
        if self.over:
            return None
        if self.pos is None:
            if pos > now - since + self.SLACK:
                # Right after it opens, Kodi can still be reporting the clock of the video before it.
                return 0 if now - since > 3 else None
        elif pos > self.pos + (0 if paused else now - self.at) + self.SLACK:
            self.at = now
            return self.pos
        self.pos, self.at, self.total, self.played = pos, now, total, True
        return None

    def watched(self):
        return bool(self.total) and self.pos is not None and self.pos >= self.total - self.END

    def go_back(self):
        """The movie has started. True if the intro was skipped and has to play first."""
        if self.over or self.watched():
            self.over = True
            return False
        self.tries += 1
        if self.tries > (self.TRIES if self.played else 1):
            self.over = True
            return False
        self.pos, self.at, self.total = None, None, 0
        return True


# ---------- everything for one screen ----------
def load_all(profile, site_url, share_url, intro_text=None):
    os.makedirs(profile, exist_ok=True)
    movies, tmdb = load_catalog(profile, site_url)
    state = load_state()
    files, share_error = [], None
    try:
        files = list_share(share_url)
    except Exception as e:
        share_error = str(getattr(e, "reason", e))
    on_mac = {i: fs[0] for i, fs in match_files(movies, files).items()}

    wanted = set(state["tally"]) | {h["id"] for h in state["history"]}
    if state["winner"]:
        wanted.add(state["winner"]["id"])
    shown = [movies[i] for i in wanted if i in movies]
    posters = load_posters(profile, tmdb, shown)
    return {
        "movies": movies, "state": state, "files": on_mac, "posters": posters,
        "intro": find_intro(files, intro_text), "share_error": share_error,
        "file_count": len(files),
    }
