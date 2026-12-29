"""Google Play: tells apps from games and gives their icon and description. Same metadata as steam.py, plus "kind"."""
# shortcut: Google has no public search, so this reads its web pages. If Google changes them, items go to review.
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

URL = "https://play.google.com/store/"


def _page(path, params):
    query = urllib.parse.urlencode({"hl": "en", "gl": "US"} | params)
    req = urllib.request.Request(f"{URL}{path}?{query}", headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def key(name):
    return " ".join(re.sub(r"[^\w]+", " ", re.sub("[™®©'’]", "", name)).casefold().split())


def details(app_id):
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
    link = re.search(r"play\.google\.com/store/apps/details\?(?:\S*&)?id=([\w.]+)", name)
    if link:
        app = details(link[1])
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
