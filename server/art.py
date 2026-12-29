"""Finds pictures and data for games that Steam's search does not know: delisted games, mobile games and games of other stores."""
import io
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from difflib import SequenceMatcher

from PIL import Image, ImageOps

from . import steam

# Words that name a bundle. Without them the name is that of the game or series.
BUNDLE = re.compile(r"[\s:–—-]+(?:(?:the|classic|legacy|ultimate|complete|anniversary|season \w+)\s+)*"
                    r"(?:collection|bundle|complete|trilogy|season \w+)(?:\s*\(\d{4}\))?$", re.I)
OTHER_NAMES = {"the telltale batman shadows edition": "Batman: The Telltale Series", "fortnite battle royale": "Fortnite"}


def prepare(raw):
    """An uploaded picture as a JPEG of cover size. Raises ValueError when it is not a picture."""
    try:
        with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP", "GIF", "BMP")) as image:
            if image.width * image.height > 50_000_000:
                raise ValueError("this picture is too large. Use one below 50 megapixels.")
            image = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError("this is not a picture that can be read. Use JPG, PNG, WEBP or GIF.")
    image.thumbnail((600, 900))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue()


def _get(url, params):
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": "game-library/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if attempt == 2 or (e.code != 429 and e.code < 500):
                raise
        time.sleep(5 * (attempt + 1))


def names(title, core):
    """The names to look for, closest first. The last ones are of the series, which is better than no picture."""
    title, core = (re.sub("[™®©]", "", n).strip() for n in (title, core))
    short = BUNDLE.sub("", core)
    found = [OTHER_NAMES.get(title.casefold()), title, core, short, re.split(r"\s*:\s|\s+[–—-]\s+", short)[0]]
    return list(dict.fromkeys(n for n in found if n))


def _key(name):
    return " ".join(re.sub(r"[^\w]+", " ", re.sub("[™®©'’]", "", name)).casefold().removeprefix("the ").split())


def from_wikipedia(wanted):
    """{name: metadata} for names that have an article about a game. It is what Steam still keeps, or else only a picture."""
    titles = {t: n for n in wanted for t in (n, f"{n} (video game)")}
    pages, asked = {}, list(titles)
    for i in range(0, len(asked), 50):
        found = _get("https://en.wikipedia.org/w/api.php", {
            "action": "query", "format": "json", "formatversion": 2, "redirects": 1, "prop": "pageimages|pageprops|description",
            "piprop": "thumbnail", "pithumbsize": 600, "pilicense": "any", "pilimit": 50, "titles": "|".join(asked[i:i + 50])})["query"]
        moved = {m["from"]: m["to"] for k in ("normalized", "redirects") for m in found.get(k, [])}
        by_title = {p["title"]: p for p in found.get("pages", [])}
        for t in asked[i:i + 50]:
            end = moved.get(t, t)
            page = by_title.get(moved.get(end, end))
            if page and re.search(r"\bgames?\b", page.get("description", "")) and "series" not in page["description"]:
                pages[t] = page
    items = list({p["pageprops"]["wikibase_item"] for p in pages.values() if p.get("pageprops", {}).get("wikibase_item")})
    steam_ids = {}
    for i in range(0, len(items), 50):
        found = _get("https://www.wikidata.org/w/api.php", {
            "action": "wbgetentities", "format": "json", "props": "claims", "ids": "|".join(items[i:i + 50])})["entities"]
        for item, entity in found.items():
            claims = entity.get("claims", {}).get("P1733", [])  # Steam application ID
            steam_ids[item] = next((v for c in claims if (v := c["mainsnak"].get("datavalue", {}).get("value", "")).isdigit()), None)
    known = {m["metadata_id"]: m for m in steam.details([f"steam:{v}" for v in steam_ids.values() if v])}
    out = {}
    for t, page in pages.items():
        meta = dict(known.get(f"steam:{steam_ids.get(page.get('pageprops', {}).get('wikibase_item'))}", {}))
        meta["cover_url"] = meta.get("cover_url") or page.get("thumbnail", {}).get("source")
        if meta["cover_url"]:
            out.setdefault(titles[t], meta)
    return out


def from_app_store(name):
    """Metadata of the game app with this name, or None. Only the icon when the name differs."""
    time.sleep(3)  # Apple allows about 20 searches a minute
    apps = _get("https://itunes.apple.com/search", {"entity": "software", "limit": 8, "term": name})["results"]
    key = _key(name)
    for close in (lambda k: k == key, lambda k: k.startswith(key + " ") and len(key) > 7, lambda k: SequenceMatcher(None, k, key).ratio() > .9):
        for app in apps:
            if "Games" in app.get("genres", []) and close(_key(app["trackName"])) and re.findall(r"\d+", key) == re.findall(r"\d+", _key(app["trackName"])):
                if _key(app["trackName"]) != key:
                    return {"cover_url": app["artworkUrl512"]}
                return {"cover_url": app["artworkUrl512"], "description": app.get("description", "").split("\n")[0][:500],
                        "release_date": app.get("releaseDate", "")[:10] or None, "website": app.get("trackViewUrl"),
                        "developers": [app["artistName"]], "genres": [g for g in app["genres"] if g != "Games"][:5]}
