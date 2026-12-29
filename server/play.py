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


def search(name, limit=4):
    """Apps and games, best first. Stops at one with exactly this name."""
    page = _page("search", {"c": "apps", "q": name})
    out = []
    for app_id in list(dict.fromkeys(re.findall(r"/store/apps/details\?id=([\w.]+)", page)))[:limit]:
        app = details(app_id)
        if app:
            out.append(app)
            if key(app["title"]) == key(name):
                break
    return out
