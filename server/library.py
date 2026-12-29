"""Matching names to games, spotting duplicates, adding to the library."""
import base64
import json
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from threading import Lock, Thread
from uuid import uuid4

from . import art, epic, play
from . import steam as provider
from .db import backup, db, insert, now, update
from .parse import GAME_FIELDS, LIST_FIELDS, STORE_HEADINGS, _key, _parse_date

COPY_FIELDS = ("store", "account", "edition", "platform", "purchase_date", "purchase_price", "currency")
EDITION = re.compile(
    r"(?:[\s:,–—-]*\(?\b(?=(?:the\s+)?(?:digital|super|game of the year|goty|deluxe|ultimate|complete|definitive|gold|premium|"
    r"standard|collector'?s|legendary|enhanced|special|anniversary|platinum|challenger|year \d)\b)|\s*[:–—-]\s+)"
    r"((?:[\w’']+\s+){1,5}edition|goty|game of the year)\b\)?\s*$", re.I)
# Other endings that name a version of the same game.
VERSION = re.compile(r"\s*\((?:19|20)\d\d\)$|[\s:–—-]+(?:mobile|full game|director['’]?s cut|redux|complete pack)$", re.I)
ADDON = re.compile(r"\b(?:(?<!complete )pack|(?:mod)?kit(?: \(ue\d\))?|soundtrack|open beta|(?:sale|unlock|mage) bundle|demo|and \d+ more)$|"
                   r"\bstarter pack\b|^(?:discord nitro|unreal engine)\b", re.I)
# Free for everyone, but not on Steam, which tells it for the others.
FREE_TO_PLAY = {
    "valorant", "fortnite", "fortnite battle royale", "genshin impact", "rocket league", "rocket league sideswipe",
    "fall guys", "multiversus", "aniimo", "league of legends", "teamfight tactics", "legends of runeterra", "roblox",
    "honkai star rail", "honkai impact 3rd", "zenless zone zero", "wuthering waves", "apex legends", "where winds meet",
    "spellbreak", "rogue company", "auto chess", "phantasy star online 2 new genesis",
}


def norm(title):
    s = re.sub("[™®©'’]", "", title).replace("&", " and ")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).casefold()
    return " ".join("".join(c if c.isalnum() else " " for c in s).split()) or title.strip().casefold()


def split_edition(title):
    """('Cyberpunk 2077 Ultimate Edition') -> ('Cyberpunk 2077', 'Ultimate Edition')"""
    m = EDITION.search(title)
    return (title[:m.start()].strip(), m[1]) if m and m.start() else (title, "")


def without_edition(title):
    return VERSION.sub("", split_edition(VERSION.sub("", title.strip()))[0])


def core(title):
    """The normalized name without edition, year and version."""
    return norm(without_edition(title))


def is_free_to_play(meta, *titles):
    return bool(meta and meta.get("is_free")) or any(norm(t) in FREE_TO_PLAY for t in titles)


def _remember(metas):
    with db(write=True) as c:
        c.executemany("INSERT OR REPLACE INTO metadata VALUES (?,?)", [(k, json.dumps(v)) for k, v in metas.items()])


def _search(title):
    """Results for the full name, and for the name without edition and year when it has them."""
    title = re.sub("[™®©]", "", title)
    base = without_edition(title)
    return provider.search(title), (provider.search(base) if base != title else [])


def search_play(title, kind="app"):
    section = None if "://" in title else SECTIONS.get(kind)
    metas = {m["metadata_id"]: m for m in (play.search_media(title, section) if section else play.search(title, 6))}
    _remember(metas)
    return list(metas.values())


def from_link(url):
    """The item of a Google Play or Steam link. Nothing for other links, and for items the store no longer lists."""
    steam_id = re.search(r"store\.steampowered\.com/app/(\d{1,10})", url)
    if steam_id:
        found = provider.details([f"steam:{steam_id[1]}"])
        _remember({m["metadata_id"]: m for m in found})
        return found
    return search_play(url) if "play.google.com/" in url else []


def search(title):
    full, base = _search(title)
    metas = {m["metadata_id"]: m for m in full + base}
    _remember(metas)
    return list(metas.values())


def pictures(title, kind="game"):
    """[{title, cover_url}] to choose from. A source that is down is left out, unless all are."""
    def wikipedia(title):
        return [m | {"title": name} for name, m in art.from_wikipedia(art.names(title, without_edition(title))).items()]

    def google_play(title):
        # Google fills its results with popular apps that have nothing to do with the name.
        words = set(norm(title).split()) - {"the", "of", "and", "a", "in", "for"}
        return [m for m in search_play(title, kind) if words & set(norm(m["title"]).split())]

    def ask(source):
        try:
            return source(title)
        except (OSError, ValueError, KeyError):
            return None

    with ThreadPoolExecutor(3) as pool:
        # Steam and the articles read here are only about games.
        found = list(pool.map(ask, (google_play,) if kind in SECTIONS else (search, wikipedia, google_play)))
    if all(f is None for f in found):
        raise OSError("no source answered")
    by_url = {m["cover_url"]: m["title"] for f in found for m in f or [] if (m.get("cover_url") or "").startswith("https://")}
    return [{"title": t, "cover_url": url} for url, t in by_url.items()]


def _classify(title, full, base):
    """(state, candidates best first). Only a single exact name match is confirmed."""
    exact = [m for m in full if norm(m["title"]) == norm(title)]
    # The plain game comes before other products when the name only adds an edition.
    ordered = list(dict.fromkeys(m["metadata_id"] for m in exact + base + full))[:8]
    return ("confirmed" if len(exact) == 1 else "review"), ordered


def _most_known(games):
    """Of games that share a name, the one that is clearly the best known."""
    first, *rest = sorted(games, key=lambda m: -(m.get("reviews") or 0))
    return first if not rest or (first.get("reviews") or 0) >= 4 * max(rest[0].get("reviews") or 0, 1) else None


def _classify_receipt(title, full, base, addon):
    """(state, candidates best first, note) for a name written by the store, which needs no proof that it is a game's name."""
    games = list({m["metadata_id"]: m for m in full + base}.values())
    name, short = norm(title), core(title)

    def found(hits):
        best = _most_known(hits)
        ordered = list(dict.fromkeys(m["metadata_id"] for m in ([best] if best else []) + hits + games))[:8]
        return "confirmed" if best else "review", ordered, "" if best else "Several games have this name."

    ids = [m["metadata_id"] for m in games][:8]
    exact = [m for m in games if norm(m["title"]) == name]
    extra = "skipped", ids, "An add-on or extra, not a game."
    if addon == "sure" and not exact:
        return extra
    subtitled = re.compile(re.escape(short) + r"\s*[:/–—-]\s*\D", re.I)
    for hits in (exact, [m for m in games if core(m["title"]) == short],
                 # A little-known game is too likely to be another one that starts with the same word.
                 [m for m in games if norm(m["title"]).startswith(short + " ") and (m.get("reviews") or 0) >= 50
                  and subtitled.match(re.sub("[™®©'’]", "", m["title"]))]):
        if hits:
            return found(hits)
    words = set(short.split())
    close = [m for m in games if SequenceMatcher(None, short, core(m["title"])).ratio() > .85
             or min(len(words), len(core(m["title"]).split())) > 1
             and (words <= set(norm(m["title"]).split()) or set(core(m["title"]).split()) <= words)]
    if close:
        return "review", list(dict.fromkeys([m["metadata_id"] for m in close] + ids))[:8], "Similar names were found."
    if addon:
        return extra
    return "confirmed", ids, "Not found on Steam, so it keeps the name from the store."


IN_APP = re.compile(r"\bpack of \d+|^[\d,.]+ |\b(?:coins|gems|diamonds|credits|tokens)\b|\bapp unlock$|"
                    r"^pre-registration\b.*\breward$|\(permanent\)$", re.I)
# Names that can only be an app's, for apps that Google Play no longer lists.
APP_NAME = re.compile(r"\bwatch ?faces?\b|\bwear ?os|\bicon ?pack\b|\blive wallpapers?\b|\bkwgt\b|\bwidgets?\b|\blauncher\b", re.I)


# How the HTML of Google Play's order history numbers what was bought.
APP, SUBSCRIPTION = "7", "21"


# Where Google Play keeps the items of a section. The other sections hold apps.
SECTIONS = {"movie": "movies", "book": "books"}


def _look_up_play(title, data):
    """What Google Play has for an order: by its link, or else by its name."""
    if data.get("play_id"):
        item = play.details(data["play_id"])
        return [item] if item else []
    if data["kind"] in SECTIONS:
        return play.search_media(title.removeprefix("(Sample)").strip(), SECTIONS[data["kind"]], exact=True)
    found = play.search(title)
    if (any(play.key(m["title"]) == play.key(title) for m in found) or data.get("play_type") in (APP, SUBSCRIPTION)
            or data.get("refunded") or data.get("cancelled") or IN_APP.search(title) or APP_NAME.search(title)):
        return found
    return play.search_media(title, "movies", exact=True) or found


def is_play(data):
    return STORE_HEADINGS.get(_key(data["store"])) == "Google Play"


def _classify_play(title, data, found):
    """(state, candidates, note) for a Google Play order. Sets the section: Google says what is a game and what an app."""
    ids = [m["metadata_id"] for m in found]
    exact = next((m for m in found if play.key(m["title"]) == play.key(title)), None)
    named = [m for m in found if m["kind"] in SECTIONS]
    # Only the page's HTML has these. The second is Google's own number for what was bought.
    linked, bought = data.get("play_id"), data.get("play_type")
    if data.get("refunded"):
        return "skipped", ids, "This order was refunded or declined."
    media = play.kind_of(linked or "") or (named[0]["kind"] if named else data["kind"] if data["kind"] in SECTIONS else None)
    if media:
        sure = linked or data["kind"] == media or " " in play.key(title)
        data["kind"], data["platform"] = media, ""
        if title.startswith("(Sample)"):
            data["edition"] = data["edition"] or "Sample"
        if data.get("cancelled"):
            return "skipped", ids, "This order was cancelled."
        if named:
            # Several can share a name, and one word may also be the name of an app that is gone.
            return ("confirmed", ids, "") if sure and len(named) == 1 else ("review", ids, f"Found by its name as a {media}. Check it, then confirm.")
        return "confirmed", ids, "Not found on Google Play now, so it keeps what your order history says."
    if bought == SUBSCRIPTION:
        data["kind"] = "subscription"
        return "confirmed", [], ""  # its link is that of the app, which has another name
    if linked and bought == APP and found:
        exact = found[0]  # it may have a new name
    if exact:
        data["kind"] = exact["kind"]
        first = [exact["metadata_id"], *(i for i in ids if i != exact["metadata_id"])]
        return ("skipped", first, "This order was cancelled.") if data.get("cancelled") else ("confirmed", first, "")
    if bought == APP and data.get("cancelled"):
        return "skipped", ids, "This order was cancelled."
    if not data.get("cancelled") and bought != APP and IN_APP.search(title):
        return "skipped", ids, "Bought inside an app, not an app itself."
    if linked and found:
        return "review", ids, f"Its link opens {found[0]['title']}, so it may be something bought inside that app."
    if not data.get("cancelled") and (linked or bought == APP):
        return "confirmed", ids, "Not found on Google Play now, so it keeps what your order history says. Check if it is an app or a game."
    if not data.get("cancelled") and APP_NAME.search(title):
        data["kind"] = "app"
        return "confirmed", ids, "Not found on Google Play now, so it keeps the name from the store."
    if data.get("cancelled") or data["purchase_price"]:
        data["kind"] = "subscription"
        return "review", ids, "Google Play has no app with this name, so it looks like a subscription. Check the section, then confirm."
    return "review", ids, "Google Play has no app with this name now. Choose the section, then confirm."


def _addon(title):
    """"sure", "maybe" or "". Asks the provider only when the title alone does not tell."""
    if ADDON.search(title.strip()):
        return "sure"
    words = set(norm(title).split())
    names = [norm(a) for a in provider.addons(re.sub("[™®©]", "", title))]
    # "ARK Fjordur" is "Fjordur - ARK Expansion Map", but "Football Manager 2024" is not "Football Manager 2024 In-game Editor".
    if norm(title) in names:
        return "sure"
    return "maybe" if len(words) > 1 and any(words <= set(a.split()) and not a.startswith(norm(title)) for a in names) else ""


_running, _running_lock = set(), Lock()


def start_matching(import_id):
    with _running_lock:
        if import_id in _running:
            return
        _running.add(import_id)
    Thread(target=_match, args=(import_id,), daemon=True).start()


def _match(import_id):
    try:
        while True:
            with db() as c:
                rows = c.execute("SELECT id, title, data, note FROM import_rows WHERE import_id=? AND state='pending' "
                                 "ORDER BY pos LIMIT 40", (import_id,)).fetchall()
            if not rows:
                break
            _match_batch(rows)
        with db(write=True) as c:
            mark_duplicates(c, import_id)
    finally:
        with _running_lock:
            _running.discard(import_id)


def look_again(c, import_id):
    """Queues the rows whose lookup failed, and those that Google Play did not know."""
    c.execute("UPDATE import_rows SET state='pending' WHERE import_id=? AND state='failed'", (import_id,))
    for r in c.execute("SELECT id, note, data FROM import_rows WHERE import_id=? AND state='review' AND metadata_id IS NULL", (import_id,)).fetchall():
        if is_play(json.loads(r["data"])):
            note = re.sub(r"\s*Google Play has no app .*?then confirm\.", "", r["note"]).strip()
            update(c, "import_rows", r["id"], {"state": "pending", "note": note})


def _match_batch(rows):
    def look_up(row):
        data = json.loads(row["data"])
        known = data["metadata_id"]
        try:
            if known and re.fullmatch(r"steam:\d{1,10}", known):
                game = provider.details([known])
                if game:
                    return game, [], ""
            if is_play(data):
                return _look_up_play(row["title"], data), [], "play"
            full, base = _search(row["title"])
            named = any(norm(m["title"]) == norm(row["title"]) for m in full)
            if named or not data.get("receipt"):
                return full, base, ""
            return full, base, "sure" if data.get("addon") else _addon(row["title"])
        except (OSError, ValueError, KeyError):
            return None

    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(look_up, rows))
    metas = {m["metadata_id"]: m for f in found if f for ms in f[:2] for m in ms}
    _remember(metas)
    with db(write=True) as c:
        for row, f in zip(rows, found):
            data = json.loads(row["data"])
            # The user may have edited or skipped this row while the lookup ran.
            if c.execute("SELECT state FROM import_rows WHERE id=?", (row["id"],)).fetchone()["state"] != "pending":
                continue
            if f is None:
                update(c, "import_rows", row["id"], {"state": "failed"})
                continue
            note = ""
            if f[2] == "play":
                state, ids, note = _classify_play(row["title"], data, f[0])
                best = ids[0] if ids and (state == "confirmed" or "cancelled" in note or data["kind"] in SECTIONS) and not note.startswith("Not found") else None
            elif data.get("receipt"):
                state, ids, note = _classify_receipt(row["title"], *f)
                best = ids[0] if ids and not note.startswith("Not found") else None
            else:
                state, ids = _classify(row["title"], *f[:2])
                best = ids[0] if ids else None
            if best and best == data["metadata_id"]:
                state = "confirmed"
            if data.get("incomplete") and state == "confirmed":
                state = "review"
            if data.get("ocr"):
                # Screens are full of short words that are also game names, and of text that is no game at all.
                if not ids:
                    state = "skipped"
                elif len(norm(row["title"])) < 5:
                    state = "review"
            if best and f[2] != "play" and not data["edition"] and norm(metas[best]["title"]) != norm(row["title"]):
                data["edition"] = split_edition(row["title"])[1]
            if data.get("ask_platform") and not data["platform"] and state != "skipped":
                note = f"{note} Epic has this game for PC and for mobile. Choose the platform.".strip()
                # Choosing it settles the row when the platform was all that was missing.
                data["ask_platform"] = "only" if state == "confirmed" else True
                state = "review"
            update(c, "import_rows", row["id"], {"state": state, "metadata_id": best, "candidates": ids, "data": data,
                                                 "note": f"{row['note']} {note}".strip()})


def _loose(metadata_id):
    """Whether a match may be the same item as another match with its name: Google Play and Steam both have some games."""
    return not metadata_id or metadata_id.startswith("play:") and "/" not in metadata_id  # two movies can share a name


def find_game(c, metadata_id, title, kind="game"):
    if metadata_id:
        found = c.execute("SELECT id FROM games WHERE metadata_id=?", (metadata_id,)).fetchone()
        if found:
            return found["id"]
    # A game typed in by hand is the same game once it is matched; two different matches never are.
    where = "" if _loose(metadata_id) else "AND (metadata_id IS NULL OR metadata_id LIKE 'play:%' AND metadata_id NOT LIKE '%/%')"
    return next((g["id"] for g in c.execute(f"SELECT id, title FROM games WHERE kind=? {where}", (kind,)) if norm(g["title"]) == norm(title)), None)


def _own_key(own):
    return tuple(norm(own[k]) if own[k] else "" for k in ("store", "edition", "platform", "account"))


def _same(a, b, field):
    return (norm(a[field]) if a[field] else "") == (norm(b[field]) if b[field] else "")


def _same_platform(a, b):
    return not a["platform"] or not b["platform"] or _same(a, b, "platform")


def _same_account(a, b):
    """An account may be written as "ID / email"; either part identifies it."""
    a, b = ({part.strip().casefold() for part in own["account"].split(" / ")} for own in (a, b))
    return bool(a & b)


def _is_duplicate(own, existing):
    """The same copy again, or one that names no store or account for a game that is already there."""
    if own.get("game"):  # a backup lists every copy in full, so only an equal one repeats
        def same_day(o):
            # Bought again on another day is another copy. A date that is missing tells nothing, except for payments.
            return o["purchase_date"] == own["purchase_date"] or own.get("kind") != "subscription" and not (o["purchase_date"] and own["purchase_date"])
        return any(_own_key(o) == _own_key(own) and same_day(o) and o["account"].casefold() == own["account"].casefold() for o in existing)
    if own.get("kind") == "subscription":  # every payment counts
        return any(_same(o, own, "store") and _same_account(o, own) and o["purchase_date"] == own["purchase_date"] for o in existing)
    return bool(existing) and (not own["store"] or any(
        _same(o, own, "store") and _same(o, own, "edition") and _same_platform(o, own)
        and (not own["account"] or _same_account(o, own)) for o in existing))


def _incomplete_copy(own, existing):
    """The saved copy that this one adds a store, account, date or price to, and otherwise agrees with."""
    if own.get("game"):
        return None

    def agrees(o):
        # Free and paid may be corrected later; a disc or a borrowed game is another copy.
        kinds = {o["ownership_type"], own["ownership_type"] or "purchased"}
        return ((len(kinds) == 1 or kinds == {"free", "purchased"}) and _same_platform(o, own)
                and all(not o[k] or _same(o, own, k) for k in ("store", "edition"))
                and (not o["account"] or _same_account(o, own))
                and all(o[k] is None or o[k] == own[k] for k in ("purchase_date", "purchase_price"))
                and any(o[k] in ("", None) and own[k] not in ("", None)
                        for k in ("store", "account", "purchase_date", "purchase_price")))
    # A copy already known to be on this account comes before one whose account is unknown.
    return max(filter(agrees, existing), key=lambda o: (bool(o["account"]), bool(o["store"])), default=None)


def _completed(copy, own, source):
    """The fields that own adds to a saved copy."""
    new = {k: own[k] for k in COPY_FIELDS if copy[k] in ("", None) and own[k] not in ("", None)}
    if "purchase_price" in new:
        new["ownership_type"] = own["ownership_type"] or "purchased"
    if "purchase_price" in new or "purchase_date" in new:
        new["source"] = source
    return new


def copies_of(c, game_id):
    return [dict(o) for o in c.execute("SELECT * FROM ownerships WHERE game_id=?", (game_id,))]


def is_owned(c, game_id, own):
    copies = copies_of(c, game_id)
    return not _incomplete_copy(own, copies) and _is_duplicate(own, copies)


def mark_duplicates(c, import_id):
    """Recomputes which accepted rows repeat the library or an earlier row."""
    by_meta, by_title, copies = {}, {}, {}
    for g in c.execute("SELECT id, title, metadata_id, kind FROM games"):
        if g["metadata_id"]:
            by_meta[g["metadata_id"]] = g["id"]
        by_title.setdefault(((g["kind"], norm(g["title"])), not _loose(g["metadata_id"])), g["id"])
        copies[g["id"]] = []
    for o in c.execute("SELECT * FROM ownerships"):
        copies[o["game_id"]].append(dict(o))
    rows = c.execute(
        "SELECT r.*, json_extract(m.json,'$.title') AS meta_title FROM import_rows r LEFT JOIN metadata m "
        "ON m.id=r.metadata_id WHERE import_id=? AND state IN ('confirmed','duplicate') ORDER BY pos", (import_id,)).fetchall()
    for r in rows:
        own = json.loads(r["data"])
        name = own.get("kind", "game"), norm(r["meta_title"] or r["title"])
        game = by_meta.get(r["metadata_id"]) or by_title.get((name, False))
        if not game and _loose(r["metadata_id"]):
            game = by_title.get((name, True))
        known = game is not None
        if not known:
            game = r["id"]
            by_title.setdefault((name, not _loose(r["metadata_id"])), game)
        if r["metadata_id"]:
            by_meta.setdefault(r["metadata_id"], game)
        existing = copies.setdefault(game, [])
        # A wishlist row repeats any game that is already there.
        partial = _incomplete_copy(own, existing) if own["owned"] else None
        repeat = not partial and _is_duplicate(own, existing) if own["owned"] else known
        state = "duplicate" if repeat and not r["keep_duplicate"] else "confirmed"
        if state != r["state"]:
            update(c, "import_rows", r["id"], {"state": state})
        if state == "confirmed" and own["owned"]:
            if partial:
                partial |= _completed(partial, own, own["source"])
            else:
                existing.append(own | {"ownership_type": own["ownership_type"] or "purchased"})


def add(c, title, metadata_id, own, personal, source, game=None):
    """Adds an ownership (own may be None), creating the game when it is new. Returns the game id."""
    meta = game
    if not meta and metadata_id:
        cached = c.execute("SELECT json FROM metadata WHERE id=?", (metadata_id,)).fetchone()
        meta = json.loads(cached["json"]) if cached else None
        if not meta:
            metadata_id = None
    fields = {k: meta[k] for k in GAME_FIELDS if k in meta} if meta else {"title": title}
    picture = None
    if game and not str(fields.get("cover_url") or "").startswith("https://"):
        # A backup holds uploaded pictures themselves.
        picture = str(fields.pop("cover_url", None) or "").partition("data:image/jpeg;base64,")[2]
    game_id = find_game(c, metadata_id, fields["title"], personal.get("kind", "game"))
    if not game_id:
        game_id = str(uuid4())
        insert(c, "games", {"id": game_id, **fields, **personal})
        if picture:
            try:
                save_cover(c, game_id, art.prepare(base64.b64decode(picture)))
            except ValueError:
                pass  # the game matters more than a damaged picture
    else:
        row = c.execute("SELECT metadata_id, status, cover_url FROM games WHERE id=?", (game_id,)).fetchone()
        if metadata_id and not row["metadata_id"]:
            if row["cover_url"]:  # it may have been chosen by hand
                fields.pop("cover_url", None)
            update(c, "games", game_id, fields)
        if own and row["status"] == "wishlist":
            update(c, "games", game_id, {"status": "owned"})
    if own:
        added = own.get("added_at")
        kind = own["ownership_type"] or "purchased"
        if kind == "purchased" and not own["purchase_price"] and is_free_to_play(meta, title):
            kind = "free"
        own = {k: own[k] for k in COPY_FIELDS} | {"ownership_type": kind}
        known = None if game else _incomplete_copy(own, copies_of(c, game_id))
        if known:
            update(c, "ownerships", known["id"], _completed(known, own, source))
        else:
            insert(c, "ownerships", {"id": str(uuid4()), "game_id": game_id, **own, "source": source, "added_at": added or now()})
    return game_id


def link(c, game_id, meta, keep_picture):
    """Matches a saved item to its store page. Its name stays."""
    game = c.execute("SELECT metadata_id FROM games WHERE id=?", (game_id,)).fetchone()
    # What an earlier match left behind belongs to that match; otherwise nothing is emptied.
    fields = {f: meta[f] for f in GAME_FIELDS if f != "title" and f in meta and (meta[f] or game["metadata_id"])}
    if keep_picture or not fields.get("cover_url"):
        fields.pop("cover_url", None)
    else:
        c.execute("DELETE FROM covers WHERE game_id=?", (game_id,))
    update(c, "games", game_id, fields)


def save_cover(c, game_id, jpeg):
    c.execute("INSERT OR REPLACE INTO covers VALUES (?,?)", (game_id, jpeg))
    # The time in the address makes browsers load a replaced picture.
    update(c, "games", game_id, {"cover_url": f"/api/covers/{game_id}?v={time.time_ns() // 1_000_000}"})


INCOMPLETE = ("(coalesce(cover_url,'')='' OR kind<>'subscription' AND coalesce(description,'')='' "
              "OR kind='game' AND (release_date IS NULL OR genres='[]'))")


def sync(again=False):
    """Looks for missing pictures and data in the background. Games looked up before are left alone unless again."""
    if again:
        with db(write=True) as c:
            c.execute(f"UPDATE games SET art_checked=0 WHERE {INCOMPLETE}")
    with _running_lock:
        if "sync" in _running:
            return
        _running.add("sync")
    Thread(target=_sync, daemon=True).start()


def sync_left(c):
    return c.execute(f"SELECT count(*) FROM games WHERE {INCOMPLETE} AND art_checked=0").fetchone()[0]


def _fill(id, meta, same_game):
    """Fills what is empty, never what is there. Data of another game in the series is not used, only its picture."""
    with db(write=True) as c:
        game = c.execute("SELECT * FROM games WHERE id=?", (id,)).fetchone()
        fields = [f for f in GAME_FIELDS if f not in ("title", "metadata_id")] if same_game else ["cover_url"]
        if game:
            update(c, "games", id, {f: meta[f] for f in fields if meta.get(f) and game[f] in (None, "", "[]")} | {"art_checked": 1})


def _sync():
    try:
        while True:
            with db() as c:
                games = c.execute(f"SELECT id, title, metadata_id, cover_url, kind FROM games WHERE {INCOMPLETE} AND art_checked=0 LIMIT 100").fetchall()
            if not games:
                return
            _sync_batch(games)
    except (OSError, ValueError, KeyError):
        pass  # offline or asked too often: the rest is tried at the next start or on request
    finally:
        with _running_lock:
            _running.discard("sync")


def _sync_batch(games):
    matched = {m["metadata_id"]: m for m in provider.details([g["metadata_id"] for g in games if (g["metadata_id"] or "").startswith("steam:")])}
    rest = []
    for g in games:
        if g["kind"] != "game":
            if g["kind"] in SECTIONS:
                item = play.details(g["metadata_id"]) if (g["metadata_id"] or "").startswith("play:") else None
                same = [item] if item else play.search_media(g["title"], SECTIONS[g["kind"]], exact=True)
                _fill(g["id"], same[0] if len(same) == 1 else {}, True)
                continue
            found = play.search(g["title"])
            # A subscription is named after its app: "ChatGPT Go" belongs to ChatGPT.
            meta = next((m for m in found if play.key(m["title"]) == play.key(g["title"])), None) or next(
                (m for m in found if g["kind"] == "subscription" and f"{play.key(g['title'])} ".startswith(f"{play.key(m['title'])} ")), {})
            _fill(g["id"], meta, g["kind"] == "app")
            continue
        meta = matched.get(g["metadata_id"])
        if meta and meta.get("cover_url"):
            _fill(g["id"], meta, True)
        else:
            rest.append(g)
    if not rest:
        return
    wanted = {g["id"]: art.names(g["title"], without_edition(g["title"])) for g in rest}
    found = art.from_wikipedia(list(dict.fromkeys(n for names in wanted.values() for n in names)))
    waiting = []
    for g in rest:
        name = next((n for n in wanted[g["id"]] if n in found), None)
        # A drawing is only the game's logo, so an app's picture is better.
        if name and ".svg" not in found[name]["cover_url"]:
            _fill(g["id"], found[name], core(name) == core(g["title"]))
        else:
            waiting.append((g, name))
    for g, logo in waiting:
        # Other games of the series only help when there is no picture.
        for name in [n for n in wanted[g["id"]] if not g["cover_url"] or core(n) == core(g["title"])]:
            meta = art.from_app_store(name)
            if meta:
                break
        else:
            name, meta = (logo, found[logo]) if logo else (g["title"], {})
        _fill(g["id"], meta, core(name) == core(g["title"]))


def refresh_duplicates(c):
    """Rows waiting in imports may no longer repeat anything once games are removed."""
    for r in c.execute("SELECT DISTINCT import_id FROM import_rows WHERE state='duplicate'").fetchall():
        mark_duplicates(c, r["import_id"])


def commit(c, import_id):
    mark_duplicates(c, import_id)
    rows = c.execute("SELECT * FROM import_rows WHERE import_id=? AND state='confirmed' ORDER BY pos", (import_id,)).fetchall()
    for r in rows:
        d = json.loads(r["data"])
        kind = d.get("kind", "game")
        status = d["status"] or "owned"
        if kind == "subscription":
            status = status if status in ("active", "cancelled") else "cancelled" if d.get("cancelled") else "active"
            d["ownership_type"] = "subscription"
        personal = {"kind": kind, "status": status, "rating": d["rating"], "hours_played": d["hours_played"],
                    "favorite": int(d["favorite"]), "notes": d["notes"]}
        game_id = add(c, r["title"], r["metadata_id"], d if d["owned"] else None, personal, d["source"], d.get("game"))
        picture = d.get("cover_url") or ""
        if picture.startswith("https://"):
            update(c, "games", game_id, {"cover_url": picture})
            c.execute("DELETE FROM covers WHERE game_id=?", (game_id,))
        elif picture:
            save_cover(c, game_id, base64.b64decode(picture.partition(",")[2]))
        if d.get("website"):
            update(c, "games", game_id, {"website": d["website"]})
        # What the order history itself gave only fills gaps.
        saved = c.execute("SELECT cover_url, website FROM games WHERE id=?", (game_id,)).fetchone()
        update(c, "games", game_id, {k: d[given] for k, given in (("cover_url", "icon"), ("website", "page")) if d.get(given) and not saved[k]})
        update(c, "import_rows", r["id"], {"state": "added"})
    return len(rows)


def set_epic_platforms(rows, c=None):
    """Fills the platform of (title, data) import rows from Epic that do not name it, with the help of copies saved before."""
    rows = [(t, d) for t, d in rows if STORE_HEADINGS.get(_key(d["store"])) == "Epic Games" and not d["platform"]]
    claims = [(d["account"], norm(t), d["purchase_date"], d["purchase_price"]) for t, d in rows]
    saved = {}
    for o in c.execute("SELECT title, account, platform, purchase_date FROM ownerships o JOIN games g ON g.id=game_id "
                       "WHERE store='Epic Games' AND platform IN ('PC','Mobile')") if c else ():
        saved.setdefault((o["account"].casefold(), core(o["title"])), []).append(o)
    for (t, d), platform in zip(rows, epic.platforms(claims)):
        known = saved.get((d["account"].casefold(), core(t)), [])
        if not platform and d["purchase_date"] and len(known) == 1:
            # The same claim again, or the other version of the game.
            same = known[0]["purchase_date"] == d["purchase_date"]
            platform = known[0]["platform"] if same else {"PC": "Mobile", "Mobile": "PC"}[known[0]["platform"]]
        d["platform"] = platform
        d["ask_platform"] = not platform


def upgrade():
    """Corrects what earlier versions saved, once."""
    with db() as c:
        version = c.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        _upgrade_epic()
    if version < 2:
        _upgrade_september()


def _upgrade_september():
    """Dates such as "20 Sept 2026" could not be read, so rows and the copies made from them have none."""
    unread = re.compile(r"Date “([^”]*\bSept\b[^”]*)” is unclear\. Set it by hand\.\s*")
    with db() as c:
        rows = [r for r in c.execute("SELECT * FROM import_rows WHERE note LIKE '%Sept%'") if unread.search(r["note"])]
    if rows:
        backup("september-update")
    with db(write=True) as c:
        for r in rows:
            d, day = json.loads(r["data"]), _parse_date(unread.search(r["note"])[1], None)
            if not day or d["purchase_date"]:
                continue
            game = find_game(c, r["metadata_id"], r["title"], d.get("kind", "game")) if r["state"] == "added" else None
            copy = next((o for o in copies_of(c, game) if not o["purchase_date"]
                         and all(o[k] == d[k] for k in ("store", "account", "purchase_price"))), None) if game else None
            if copy:
                update(c, "ownerships", copy["id"], {"purchase_date": day})
            update(c, "import_rows", r["id"], {"data": d | {"purchase_date": day}, "note": unread.sub("", r["note"]).strip()})
        c.execute("PRAGMA user_version=2")


def _upgrade_epic():
    """For libraries from before Epic claims were told apart: corrects saved copies and reads waiting rows again."""
    with db() as c:
        used = c.execute("SELECT EXISTS(SELECT 1 FROM ownerships) OR EXISTS(SELECT 1 FROM import_rows)").fetchone()[0]
    if used:
        backup("epic-update")
    with db(write=True) as c:
        for o in c.execute("SELECT o.id, g.title, m.json FROM ownerships o JOIN games g ON g.id=o.game_id LEFT JOIN metadata m "
                           "ON m.id=g.metadata_id WHERE ownership_type='free' AND purchase_price=0").fetchall():
            if not is_free_to_play(o["json"] and json.loads(o["json"]), o["title"]):
                update(c, "ownerships", o["id"], {"ownership_type": "purchased"})
        for imp in c.execute("SELECT id FROM imports").fetchall():
            _upgrade_import(c, imp["id"])
        c.execute("PRAGMA user_version=1")


def _upgrade_import(c, import_id):
    rows = [(r, json.loads(r["data"])) for r in c.execute("SELECT * FROM import_rows WHERE import_id=? ORDER BY pos", (import_id,))]
    rows = [(r, d) for r, d in rows if d.get("history") or re.match(r"(Epic Games|Steam|GOG|EA App) email", d.get("source") or "")]
    for _, d in rows:
        d["receipt"] = True
        if d["store"] == "Epic Games" and d["platform"] == "PC":
            d["platform"] = ""  # the old version wrote PC on every copy
        if d["ownership_type"] == "free" and d["purchase_price"] == 0:
            d["ownership_type"] = "purchased"
    set_epic_platforms([(r["title"], d) for r, d in rows])
    taken = set()
    for r, d in rows:
        if r["state"] == "added":
            if d["store"] != "Epic Games":
                continue
            game = find_game(c, r["metadata_id"], r["title"])
            copy = next((o for o in copies_of(c, game) if o["id"] not in taken and o["platform"] in ("", "PC")
                         and all(o[k] == d[k] for k in ("store", "account", "purchase_date", "purchase_price"))), None) if game else None
            if copy:
                taken.add(copy["id"])
                update(c, "ownerships", copy["id"], {"platform": d["platform"]})
        elif r["state"] != "skipped":
            again = r["state"] != "confirmed" or not d["platform"]
            update(c, "import_rows", r["id"], {"data": d, **({"state": "pending"} if again else {})})


def as_dict(row):
    d = dict(row)
    for k in LIST_FIELDS:
        d[k] = json.loads(d[k])
    d["favorite"] = bool(d["favorite"])
    d.pop("art_checked", None)
    return d


def all_games(c):
    games = {g["id"]: as_dict(g) | {"ownerships": []} for g in c.execute("SELECT * FROM games ORDER BY added_at DESC")}
    for o in c.execute("SELECT * FROM ownerships ORDER BY purchase_date"):
        games[o["game_id"]]["ownerships"].append(dict(o))
    return list(games.values())
