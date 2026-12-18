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


def load_catalog(profile, site_url):
    path = os.path.join(profile, "catalog2.json")
    cached = _load(path, None)
    if cached and time.time() - cached.get("at", 0) < CATALOG_MAX_AGE:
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


def ideas(movies, state, count=14):
    """Unwatched movies to show while nobody has voted; the same ones all night."""
    seen = {h["id"] for h in state["history"]}
    pool = sorted(i for i in movies if i not in seen)
    return random.Random(str(state["session"])).sample(pool, min(count, len(pool)))


def collections(movies):
    """[(collection name, [movie ids])] in the same order as the website's list."""
    rows = {}
    for i, m in movies.items():
        rows.setdefault(m.get("saga") or "More movies", []).append(i)
    return list(rows.items())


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


def find_intro(files, text):
    n = norm(text or "")
    if not n.strip():
        return None
    hits = [f for f in files if n in f["haystack"]]
    return min(hits, key=lambda f: len(f["name"])) if hits else None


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
