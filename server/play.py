"""Google Play: tells apps from games and gives their icon and description. Same metadata as steam.py, plus "kind"."""
# shortcut: Google has no public search, so this reads its web pages. If Google changes them, items go to review.
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

URL = "https://play.google.com/store/"
# The sections of Google Play that hold no apps. Their items are known as "movies/ID", apps only by their ID.
MEDIA = {"movies": "movie", "tv": "movie", "books": "book", "audiobooks": "book"}
LINK = r"/store/(apps|movies|tv|books|audiobooks)/details[^?\s]*\?(?:\S*&)?id=([\w.:-]+)"


def ref(link):
    """"com.app" or "movies/ID" from the address of a page on Google Play, or None."""
    m = re.search(LINK, link)
    return m and (m[2] if m[1] == "apps" else f"{m[1]}/{m[2]}")


def page_of(ref):
    section, _, id = ref.rpartition("/")
    return f"{URL}{section or 'apps'}/details?id={id}"


def kind_of(ref):
    return MEDIA.get(ref.rpartition("/")[0])


def _page(path, params):
    query = urllib.parse.urlencode({"hl": "en", "gl": "US"} | params)
    req = urllib.request.Request(f"{URL}{path}?{query}", headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def key(name):
    return " ".join(re.sub(r"[^\w]+", " ", re.sub("[™®©'’]", "", name)).casefold().split())


def _media(ref):
    """Details of a movie or book, or None. Its page describes it in other places than that of an app."""
    section, _, id = ref.rpartition("/")
    try:
        page = _page(f"{section}/details", {"id": id})
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):  # 403 is for what is not sold in the country
            return None
        raise

    def last(pattern):
        return html.unescape((re.findall(pattern, page, re.S) or [""])[-1])
    title = re.sub(r" - [^-]* on Google Play$", "", last(r'<meta property="og:title" content="([^"]*)"'))
    data = re.search(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)
    data = json.loads(data[1]) if data else {}
    title = data.get("name") or title
    if not title:
        return None
    # A note on devices may come before the description, and the author's life after it.
    texts = re.findall(r'<meta itemprop="description" content="([^"]*)"', page)
    text = html.unescape(next((t for t in texts if not t.startswith("You will be able to ")), ""))
    image = last(r'<meta property="og:image" content="([^"]*)"')
    author = data.get("author") or []
    genre = last(r'itemprop="genre".*?aria-hidden="true">([^<]+)</span>')
    return {
        "metadata_id": f"play:{ref}", "title": html.unescape(title), "cover_url": picture(image), "background_url": None,
        "description": text.replace("\\n", "\n"),
        "release_date": (data.get("workExample") or {}).get("datePublished"), "is_free": False, "website": page_of(ref),
        "developers": [html.unescape(a["name"]) for a in (author if isinstance(author, list) else [author])],
        "publishers": [], "genres": [genre] if genre else [], "platforms": [], "kind": MEDIA[section],
    }


def picture(src):
    """The address of a picture on Google Play in a size that suits a cover, or "" when it is none."""
    if re.match(r"https://play\.google\.com/books/", src):
        return src.partition("?")[0] + "?fife=w512-h768"
    m = re.match(r"https://[\w-]+\.googleusercontent\.com/[\w/-]+", src)
    return f"{m[0]}=s512" if m else ""


def details(app_id):
    if kind_of(app_id.removeprefix("play:")):
        return _media(app_id.removeprefix("play:"))
    try:
        page = _page("apps/details", {"id": app_id.removeprefix("play:")})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    found = re.search(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)
    if not found:
        return None
    app = json.loads(found[1])
    category, icon = app.get("applicationCategory", ""), app.get("image") or ""
    game = category.startswith("GAME")
    offer = (app.get("offers") or [{}])[0]
    return {
        "metadata_id": f"play:{app_id.removeprefix('play:')}",
        "title": html.unescape(app["name"]),
        "cover_url": icon if "=" in icon or not icon else f"{icon}=s512",
        "background_url": None,
        "description": html.unescape(app.get("description", "")),
        "release_date": None,
        "is_free": str(offer.get("price", "")) in ("0", "0.0", "0.00"),
        "website": f"{URL}apps/details?id={app_id.removeprefix('play:')}",
        "developers": [html.unescape(app["author"]["name"])] if app.get("author") else [],
        "publishers": [],
        "genres": [category.removeprefix("GAME_").replace("_AND_", " & ").replace("_", " ").title()] if category else [],
        "platforms": ["Android"],
        "kind": "game" if game else "app",
    }


def _results(query):
    """{app id: the texts beside it}, best first."""
    page = _page("search", {"c": "apps", "q": query})
    out = {app_id: set() for app_id in re.findall(r"/store/apps/details\?id=([\w.]+)", page)}
    for app_id, card in re.findall(r'<a [^>]*href="/store/apps/details\?id=([\w.]+)"[^>]*>(.*?)</a>', page, re.S):
        out[app_id] |= {key(html.unescape(text)) for text in re.findall(r"<span[^>]*>([^<]+)</span>", card)}
    return out


def search(name, limit=4):
    """Apps and games, best first. Only the one with exactly this name when there is one. A Google Play link works too."""
    link = ref(name) if "play.google.com/" in name else None
    if link:
        app = details(link)
        return [app] if app else []
    # Without quotes Google hides little-known apps behind popular ones.
    quoted = '"' + name.replace('"', " ") + '"'
    for query in (quoted, name):
        found = _results(query)
        exact = next((app_id for app_id, texts in found.items() if key(name) in texts), None)
        app = details(exact) if exact else None
        if app:
            return [app]
    out = []
    for app_id in list(found)[:limit]:
        app = details(app_id)
        if app:
            out.append(app)
            if key(app["title"]) == key(name):
                break
    return out


def search_media(name, section, limit=6, exact=False):
    """Movies or books ("movies", "books"), best first; only those with exactly this name if exact."""
    page = _page("search", {"c": section, "q": name})
    cards = re.findall(rf'<a [^>]*href="/store/{section}/details[^"?]*\?id=([\w.:-]+)"[^>]*>((?:(?!</a>).)*)</a>', page, re.S)
    ids = {}
    for id, card in cards:
        title = re.search(r'<div title="([^"]*)"', card)
        if title and (not exact or key(html.unescape(title[1])) == key(name)):
            ids[id] = True
    with ThreadPoolExecutor(limit) as pool:
        return [m for m in pool.map(_media, [f"{section}/{id}" for id in list(ids)[:limit]]) if m]
