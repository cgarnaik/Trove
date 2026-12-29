import base64
import io
import json
import sqlite3
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image

from server import app as app_module
from server import db as db_module
from server import art, library, parse, play

# A background thread that outlives its test must never reach the real library.
db_module.PATH = Path(tempfile.mkdtemp()) / "none" / "library.db"

GAMES = {
    "steam:1": "Cyberpunk 2077", "steam:2": "The Witcher 3: Wild Hunt", "steam:3": "Prey",
    "steam:4": "Prey", "steam:5": "Pokémon™ & Friends",
}


class FakeSteam:
    down = False

    def search(self, name):
        if self.down:
            raise OSError("offline")
        words = library.norm(name)
        return self.details([i for i, t in GAMES.items() if words in library.norm(t)])

    def addons(self, name):
        return ["Prey - Mooncrash"]

    def details(self, ids):
        return [{"metadata_id": i, "title": GAMES[i], "cover_url": "https://x/c.jpg", "release_date": None,
                 "genres": ["RPG"]} for i in ids if i in GAMES]


@pytest.fixture
def steam(monkeypatch):
    fake = FakeSteam()
    monkeypatch.setattr(library, "provider", fake)
    return fake


def play_search(name, limit=4):
    known = {"PasteLina - Icon Pack": ("app", False), "Prey": ("game", False), "ChatGPT": ("app", True), "Stark Stretch": ("app", True)}
    return [{"metadata_id": f"play:{t}", "title": t, "cover_url": "https://x/i.png", "description": "d", "kind": k, "is_free": f, "release_date": None, "genres": ["Tools"]}
            for t, (k, f) in known.items() if play.key(t).split()[0] == play.key(name).split()[0]]


@pytest.fixture
def api(tmp_path, monkeypatch, steam):
    monkeypatch.setattr(db_module, "PATH", tmp_path / "library.db")
    monkeypatch.setattr(art, "from_wikipedia", lambda names: {
        n: {"cover_url": "https://x/wiki.jpg", "description": "Spells.", "genres": ["Action"]} for n in names if n == "Spellbreak"})
    monkeypatch.setattr(art, "from_app_store", lambda name: {"cover_url": "https://x/app.jpg", "description": "Farm."} if name == "Doodle Farm" else None)
    monkeypatch.setattr(play, "search", play_search)
    monkeypatch.setattr(play, "search_media", lambda name, section, limit=6, exact=False: [])
    with TestClient(app_module.app, base_url="http://localhost") as client:
        yield client
        while library._running:
            time.sleep(0.01)


def wait(api, id):
    for _ in range(200):
        imp = api.get(f"/api/imports/{id}").json()
        if id not in library._running:
            return api.get(f"/api/imports/{id}").json()
        time.sleep(0.02)
    raise AssertionError(imp)


def do_import(api, name=None, content=None, **form):
    r = api.post("/api/imports", data=form, files={"files": (name, content)} if name else None)
    assert r.status_code == 201, r.text
    return wait(api, r.json()["id"])


def states(imp):
    return [r["state"] for r in imp["rows"]]


def test_only_single_exact_matches_are_confirmed(api):
    imp = do_import(api, text="1. Cyberpunk 2077\nThe Witcher 3\n- prey\nPokemon and Friends\nBloodborne\n"
                              "Cyberpunk 2077 Ultimate Edition", store="Steam")
    assert states(imp) == ["confirmed", "review", "review", "confirmed", "review", "review"]
    last = imp["rows"][-1]
    assert (last["metadata_id"], last["data"]["edition"]) == ("steam:1", "Ultimate Edition")
    assert api.post(f"/api/imports/{imp['id']}/commit").json() == {"added": 2}
    assert len(api.get("/api/games").json()) == 2


def test_same_game_in_two_stores_is_one_game_and_repeats_are_held_back(api):
    csv = "Game,Store\nCyberpunk 2077,Steam\nCyberpunk 2077,GOG\ncyberpunk 2077,steam\n"
    imp = do_import(api, "a.csv", csv)
    assert states(imp) == ["confirmed", "confirmed", "duplicate"]
    api.post(f"/api/imports/{imp['id']}/commit")
    again = do_import(api, "a.csv", csv)
    assert states(again) == ["duplicate"] * 3
    assert states(do_import(api, text="Cyberpunk 2077")) == ["duplicate"]
    row = again["rows"][0]["id"]
    api.patch(f"/api/import-rows/{row}", json={"keep_duplicate": True})
    assert api.post(f"/api/imports/{again['id']}/commit").json() == {"added": 1}
    [game] = api.get("/api/games").json()
    assert sorted(o["store"] for o in game["ownerships"]) == ["GOG", "Steam", "Steam"]
    assert game["ownerships"][0]["source"] == "a.csv"


def test_correcting_a_match_by_hand(api):
    imp = do_import(api, text="The Witcher 3\nBloodborne", store="GOG")
    witcher, blood = imp["rows"]
    api.patch(f"/api/import-rows/{witcher['id']}", json={
        "metadata_id": "steam:2", "state": "confirmed",
        "ownership": {"store": "GOG", "account": "a", "purchase_price": 499, "currency": "INR", "purchase_date": "2024-01-10"}})
    api.patch(f"/api/import-rows/{blood['id']}", json={"metadata_id": None, "state": "confirmed"})
    api.post(f"/api/imports/{imp['id']}/commit")
    games = {g["title"]: g for g in api.get("/api/games").json()}
    assert set(games) == {"The Witcher 3: Wild Hunt", "Bloodborne"}
    assert games["The Witcher 3: Wild Hunt"]["ownerships"][0]["purchase_price"] == 499
    assert api.patch(f"/api/import-rows/{blood['id']}", json={"state": "skipped"}).status_code == 409


def test_offline_lookup_fails_visibly_and_can_be_retried(api, steam):
    steam.down = True
    imp = do_import(api, text="Cyberpunk 2077")
    assert states(imp) == ["failed"]
    assert api.get("/api/search?q=prey").status_code == 502
    steam.down = False
    api.post(f"/api/imports/{imp['id']}/retry")
    assert states(wait(api, imp["id"])) == ["confirmed"]


def test_json_backup_restores_everything_without_network(api, steam):
    api.get("/api/search?q=cyberpunk")
    api.post("/api/games", json={"title": "x", "metadata_id": "steam:1", "ownership": {
        "store": "Epic", "account": "me@x.com", "edition": "Gold", "purchase_price": 9.5, "currency": "EUR", "purchase_date": "2023-02-01"}})
    api.post("/api/games", json={"title": "My Homebrew", "ownership": {"store": "itch.io", "account": "a"}})
    api.post("/api/games", json={"title": "Someday", "status": "wishlist"})
    for g in api.get("/api/games").json():
        api.patch(f"/api/games/{g['id']}", json={"rating": 8, "notes": "Größe", "favorite": True, "hours_played": 12.5})
    backup = api.get("/api/export.json").content

    def content():
        out = []
        for g in api.get("/api/games").json():
            own = [{k: v for k, v in o.items() if k not in ("id", "game_id")} for o in g["ownerships"]]
            out.append({k: v for k, v in g.items() if k not in ("id", "added_at")} | {"ownerships": own})
        return sorted(out, key=lambda g: g["title"])

    before = content()
    assert set(states(do_import(api, "backup.json", backup))) == {"duplicate"}
    for g in api.get("/api/games").json():
        api.delete(f"/api/games/{g['id']}")
    steam.down = True
    imp = do_import(api, "backup.json", backup)
    assert api.post(f"/api/imports/{imp['id']}/commit").json() == {"added": 3}
    assert content() == before


def test_csv_export_can_be_imported_again(api):
    api.post("/api/games", json={"title": "Homebrew, the “game”", "ownership": {"store": "itch.io", "account": "a", "purchase_price": 3}})
    [row] = parse.from_csv(api.get("/api/export.csv").content)
    assert row["title"] == "Homebrew, the “game”"
    assert (row["data"]["store"], row["data"]["purchase_price"]) == ("itch.io", 3)


def test_manual_add_refuses_a_repeat_and_bad_values(api):
    body = {"title": "Tetris", "ownership": {"store": "GOG", "account": "a"}}
    assert api.post("/api/games", json=body).status_code == 201
    assert api.post("/api/games", json=body).status_code == 409
    assert api.post("/api/games", json={"title": "T", "ownership": {"purchase_price": -1}}).status_code == 422
    assert api.post("/api/games", json={"title": "  "}).status_code == 422
    assert api.get("/api/games", headers={"host": "evil.example"}).status_code == 400


def test_excel(api):
    book = Workbook()
    book.active.append(["My purchases"])
    book.active.append(["Product name", "Price", "Order date"])
    book.active.append([2048, 1299.5, "13/02/2024"])
    book.active.append(["Prey", "₹1,299.00", "03/04/2024"])
    buf = io.BytesIO()
    book.save(buf)
    a, b = parse.from_xlsx(buf.getvalue())
    assert (a["title"], a["data"]["purchase_price"], a["data"]["purchase_date"]) == ("2048", 1299.5, "2024-02-13")
    assert (b["data"]["purchase_price"], b["data"]["currency"], b["data"]["purchase_date"]) == (1299, "INR", "2024-04-03")


def test_unclear_values_are_reported_not_guessed():
    [row] = parse.from_csv(b"Title,Date,Price\nPrey,03/04/2024,-5\n")
    assert row["data"]["purchase_date"] is None and row["data"]["purchase_price"] is None
    assert "03/04/2024" in row["note"] and "-5" in row["note"]


@pytest.mark.parametrize("raw,price,currency", [
    ("$59.99", 59.99, "USD"), ("1.299,00 €", 1299, "EUR"), ("1,299", 1299, None), ("Free", 0, None),
    ("INR 499", 499, "INR"), ("1 299,50", 1299.5, None), ("", None, None),
])
def test_prices(raw, price, currency):
    assert parse.parse_price(raw)[:2] == (price, currency)


@pytest.mark.parametrize("name,raw", [
    ("a.csv", b"Foo,Bar\n1,2\n"), ("a.xlsx", b"nope"), ("a.json", b"{"), ("a.json", b"3"), ("a.png", b"nope"),
    ("a.exe", b""), ("a.txt", b"  \n"),
])
def test_bad_files_get_a_readable_error(api, name, raw):
    r = api.post("/api/imports", files={"files": (name, raw)})
    assert r.status_code == 400 and r.json()["detail"].startswith(name)


def test_password_guards_every_page(api, monkeypatch):
    monkeypatch.setattr(app_module, "PASSWORD", "correct hörse battery")
    def closed():
        return all(api.get(p).status_code == 401 for p in ("/api/games", "/api/export.json", "/api/covers/x", "/docs", "/openapi.json"))

    def login(password="correct hörse battery"):
        return api.post("/api/login", json={"password": password})

    assert closed() and api.get("/").status_code != 401
    api.cookies.set("session", "made up")
    assert closed()
    api.cookies.clear()
    assert login("wrong").status_code == login("").status_code == 401 and closed()
    r = login()
    assert r.status_code == 204 and "HttpOnly" in r.headers["set-cookie"] and "Max-Age=34560000" in r.headers["set-cookie"]
    assert api.get("/api/games").status_code == 200
    r = api.post("/api/games", json={"title": "Tetris"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert api.post("/api/games", json={"title": "Tetris"}).status_code == 201

    old = api.cookies["session"]
    assert api.post("/api/logout").status_code == 204 and closed()
    api.cookies.set("session", old)
    assert closed()  # the session itself ended, not only the cookie
    api.cookies.clear()
    login()
    monkeypatch.setattr(app_module, "PASSWORD", "a new password")
    assert closed()  # a new password signs every browser out
    api.cookies.clear()
    login("a new password")
    assert not closed()
    with db_module.db(write=True) as c:
        c.execute("UPDATE sessions SET created_at='2020-01-01T00:00:00.000Z'")
    assert closed()


def test_signing_in_works_after_accounts_were_removed(api, monkeypatch):
    monkeypatch.setattr(app_module, "PASSWORD", "correct horse battery")
    with db_module.db(write=True) as c:
        c.execute("DROP TABLE sessions")
        c.execute("CREATE TABLE accounts (name TEXT PRIMARY KEY)")
        c.execute("CREATE TABLE sessions (hash BLOB PRIMARY KEY, account TEXT NOT NULL REFERENCES accounts(name), created_at TEXT NOT NULL)")
        c.execute("INSERT INTO accounts VALUES ('me')")
        c.execute("INSERT INTO sessions VALUES (x'00', 'me', '2026-12-29')")
    db_module.init()
    assert api.post("/api/login", json={"password": "correct horse battery"}).status_code == 204
    assert api.get("/api/games").status_code == 200


@pytest.mark.parametrize("env,hosts,problem", [
    ({}, [], None),
    ({"RAILWAY_ENVIRONMENT_NAME": "production"}, [], "APP_PASSWORD"),
    ({"APP_PASSWORD": "short"}, ["games.example"], "APP_PASSWORD"),
    ({"RAILWAY_ENVIRONMENT_NAME": "production", "APP_PASSWORD": "x" * 12}, [], "volume"),
    ({"RAILWAY_ENVIRONMENT_NAME": "production", "APP_PASSWORD": "x" * 12, "RAILWAY_VOLUME_MOUNT_PATH": "/data"}, [], None),
])
def test_refuses_an_unsafe_deployment(env, hosts, problem):
    if problem:
        with pytest.raises(RuntimeError, match=problem):
            app_module.check_deployment(env, hosts)
    else:
        app_module.check_deployment(env, hosts)


PASTED = """_______
Epic  (one@mail.com)
_____
🎮 Cyberpunk 2077
Not on your main account
-------
🔁 Prey (PC)
Epic (two@mail.com)
Cyberpunk 2077
Stove:  (S17 )
------
https://store.onstove.com/en
Detroit: Become Human (one@mail.com)
Done
______
| 🎮 Game | Players |
| :--- | --- |
| **Cat Quest II** | 2 |
Moving Out\t✅\tparty
"""


def test_pasted_headings_set_store_and_account():
    rows = [(r["title"], r["data"]["store"], r["data"]["account"], r["data"]["platform"]) for r in parse.from_text(PASTED)]
    assert rows == [
        ("Cyberpunk 2077", "Epic Games", "one@mail.com", ""), ("Prey", "Epic Games", "one@mail.com", "PC"),
        ("Cyberpunk 2077", "Epic Games", "two@mail.com", ""),
        ("Detroit: Become Human", "STOVE", "S17 / one@mail.com", ""), ("Cat Quest II", "", "", ""), ("Moving Out", "", "", ""),
    ]


def copies(api):
    return sorted((g["title"], o["store"], o["account"]) for g in api.get("/api/games").json() for o in g["ownerships"])


def test_one_game_on_several_accounts(api):
    def bring(text, **form):
        imp = do_import(api, text=text, **form)
        api.post(f"/api/imports/{imp['id']}/commit")
        return states(imp)

    bring("Cyberpunk 2077")
    assert copies(api) == [("Cyberpunk 2077", "", "")]
    # The copy without a store is completed, and only the second account adds a copy.
    assert bring("Epic (one@mail.com)\nCyberpunk 2077\nEpic (two@mail.com)\nCyberpunk 2077") == ["confirmed"] * 2
    both = [("Cyberpunk 2077", "Epic Games", "one@mail.com"), ("Cyberpunk 2077", "Epic Games", "two@mail.com")]
    assert copies(api) == both
    assert bring("Epic (ONE@mail.com)\nCyberpunk 2077\nEpic\nCyberpunk 2077") == ["duplicate"] * 2
    assert copies(api) == both
    assert bring("Steam\nCyberpunk 2077", store="GOG", account="gog-id") == ["confirmed"]
    assert ("Cyberpunk 2077", "Steam", "") in copies(api)
    assert api.post("/api/accounts", json={"store": "Steam", "account": "me"}).status_code == 204
    assert copies(api) == [*both, ("Cyberpunk 2077", "Steam", "me")]


def test_account_is_required_for_digital_stores(api):
    r = api.post("/api/games", json={"title": "Tetris", "ownership": {"store": "GOG"}})
    assert r.status_code == 422 and "account email or ID" in r.text
    assert api.post("/api/games", json={"title": "Tetris", "ownership": {"store": "PS5", "ownership_type": "physical"}}).status_code == 201


def test_free_and_paid(api, steam, monkeypatch):
    plain = steam.details
    monkeypatch.setattr(steam, "details", lambda ids: [m | {"is_free": m["metadata_id"] == "steam:1"} for m in plain(ids)])

    def kinds():
        return {(g["title"], o["store"]): o["ownership_type"] for g in api.get("/api/games").json() for o in g["ownerships"]}

    # Free-to-play is recognized, unless a price shows that this copy was bought.
    imp = do_import(api, "a.csv", "Title,Store,Price\nCyberpunk 2077,Steam,\nCyberpunk 2077,GOG,20\nPokemon and Friends,Steam,\n")
    api.post(f"/api/imports/{imp['id']}/commit")
    assert kinds() == {("Cyberpunk 2077", "Steam"): "free", ("Cyberpunk 2077", "GOG"): "purchased",
                       ("Pokémon™ & Friends", "Steam"): "purchased"}
    api.post("/api/games", json={"title": "Tetris", "ownership": {"store": "Cartridge", "ownership_type": "physical"}})
    ids = [o["id"] for g in api.get("/api/games").json() for o in g["ownerships"]]
    assert api.post("/api/ownerships/mark", json={"ids": ids, "ownership_type": "free"}).status_code == 204
    assert sorted(kinds().values()) == ["free", "free", "free", "physical"]


def test_a_free_copy_without_store_is_completed_not_doubled(api):
    api.post("/api/games", json={"title": "Bloodborne", "ownership": {"ownership_type": "free"}})
    imp = do_import(api, text="Epic (one@mail.com)\nBloodborne")
    api.patch(f"/api/import-rows/{imp['rows'][0]['id']}", json={"state": "confirmed"})
    api.post(f"/api/imports/{imp['id']}/commit")
    assert copies(api) == [("Bloodborne", "Epic Games", "one@mail.com")]


RECEIPTS = (Path(__file__).parent / "receipts.txt").read_text()
READ = [
    ("UNBEATABLE", "Epic Games", "me@mail.com", "2026-12-26", 0, "INR", "purchased", "Epic Games email F1000000000000001"),
    ("UNCHARTED™: Legacy of Thieves Collection", "Steam", "player40", "2026-12-27", 1088, "INR", "purchased", "Steam email"),
    ("Conarium", "GOG", "Player009", "2026-10-22", 0, "USD", "purchased", "GOG email aaaa1111bbbb"),
    ("Anthem™ Legion of Dawn Edition", "EA App", "me@mail.com", "2023-12-22", 106.14, "INR", "purchased", "EA App email 1000000000002"),
]


def read(text):
    fields = ("store", "account", "purchase_date", "purchase_price", "currency", "ownership_type", "source")
    return [(r["title"], *(r["data"][f] for f in fields)) for r in parse.from_text(text)]


def test_purchase_emails():
    assert read(RECEIPTS) == READ
    # Mail apps may put every table cell on its own line.
    assert read(RECEIPTS.replace("\t", "\n")) == READ
    assert {r["note"] for r in parse.from_text(RECEIPTS)} == {""}


def test_an_order_of_several_games_shares_its_discount():
    text = RECEIPTS.replace("Discounts:", "Second Game\tSomeone\t₹405.00 INR\nDiscounts:").replace("₹0.00 INR", "₹810.00 INR")
    rows = parse.from_text(text)[:2]
    assert [r["data"]["purchase_price"] for r in rows] == [607.5, 202.5]
    assert "share of the order total" in rows[0]["note"]


def test_unknown_or_cut_off_emails_are_refused(api):
    for text in ("Order ID: 5\nSome Game\n$5", "Thank you for your recent transaction on Steam.\nAccount name: me"):
        r = api.post("/api/imports", data={"text": text})
        assert r.status_code == 400 and "mail" in r.json()["detail"]


def test_an_email_completes_the_saved_copy_on_the_same_account(api):
    epic = "Thank you for your purchase!\nme@mail.com\nDecember 26, 2026\tEpic Games Store\nPrice:\nPrey\tX\t₹500.00 INR\nTOTAL: ₹500.00 INR"

    def bring(text):
        imp = do_import(api, text=text)
        for r in imp["rows"]:
            if r["state"] == "review":
                api.patch(f"/api/import-rows/{r['id']}", json={"state": "confirmed", "metadata_id": "steam:3"})
        after = states(api.get(f"/api/imports/{imp['id']}").json())
        api.post(f"/api/imports/{imp['id']}/commit")
        return after

    bring("Epic (other@mail.com)\nPrey\nEpic (ID7 / me@mail.com)\nPrey")
    assert bring(epic) == ["confirmed"]
    [game] = api.get("/api/games").json()
    got = {o["account"]: (o["purchase_price"], o["purchase_date"], o["platform"]) for o in game["ownerships"]}
    assert got == {"other@mail.com": (None, None, "PC"), "ID7 / me@mail.com": (500, "2026-12-26", "PC")}
    assert bring(epic) == ["duplicate"]
    assert bring("Epic (me@mail.com)\nPrey") == ["duplicate"]


EPIC_HISTORY = """Dec 26, 2026
DescriptionPurchasedUNBEATABLE
Price- ₹0.00
MarketplaceEpic Games Store
\t
Dec 24, 2026
DescriptionPurchasedSea of Stars: Sunset Edition
Price- ₹1,215.00
MarketplaceEpic Games
"""
GOG_HISTORY = """ order #cccc2222dddd
2 days ago
0.00 (Free)
0.00
Memoria
order #aaaa1111bbbb
Oct 23, 2026
0.00 (Free)
"""
STEAM_HISTORY = """S
27 Dec, 2026\t
UNCHARTED™: Legacy of Thieves Collection
Purchase
₹ 561 Wallet
₹ 527 UPI
-67%
₹ 3,299 ₹ 1,088
₹ 1,088\t-₹ 561\t₹ 0.08
25 Dec, 2026\t
Refund
Refund
Wallet Credit
20 Dec, 2026
Prey
Purchase
₹ 499 UPI
₹ 499
19 Dec, 2026
Hades
Celeste
Purchase
₹ 900
"""
LEGACY_HISTORY = """ \tGame Name \tOrder Date \tOrder ID
\tI Love Finding Cats and Pups \tSeptember 25, 2024 \t1000003
Amazon Luna Giveaway – Please, Touch The Artwork \tPlease Touch The Artwork \tJuly 24, 2026 \t1000004
"""


def test_order_histories():
    def of(text):
        fields = ("store", "purchase_date", "purchase_price", "currency", "ownership_type", "source")
        return [(r["title"], *(r["data"][f] for f in fields)) for r in parse.from_text(text)]

    ago = (date.today() - timedelta(2)).isoformat()
    assert of(EPIC_HISTORY) == [
        ("UNBEATABLE", "Epic Games", "2026-12-26", 0, "INR", "purchased", "Epic Games order history"),
        ("Sea of Stars: Sunset Edition", "Epic Games", "2026-12-24", 1215, "INR", "purchased", "Epic Games order history")]
    assert of("GOG:\n" + GOG_HISTORY) == [("Memoria", "GOG", ago, 0, None, "purchased", "GOG order cccc2222dddd")]
    assert "aaaa1111bbbb" in parse.from_text(GOG_HISTORY)[0]["note"]
    steam = of(STEAM_HISTORY)
    assert steam == of(STEAM_HISTORY.replace("\t", "\n"))
    assert [r[:5] for r in steam] == [
        ("UNCHARTED™: Legacy of Thieves Collection", "Steam", "2026-12-27", 1088, "INR"), ("Prey", "Steam", "2026-12-20", 499, "INR"),
        ("Hades", "Steam", "2026-12-19", None, "INR"), ("Celeste", "Steam", "2026-12-19", None, "INR")]
    assert "one price" in parse.from_text(STEAM_HISTORY)[2]["note"]
    assert of("Legacygames:\n-----\n" + LEGACY_HISTORY) == [
        ("I Love Finding Cats and Pups", "Legacy Games", "2024-09-25", None, None, None, "Legacy Games order 1000003"),
        ("Please Touch The Artwork", "Legacy Games", "2026-07-24", 0, None, "purchased", "Legacy Games order 1000004")]


@pytest.mark.parametrize("written,title", [
    ("DREDGE - Amazon Prime", "DREDGE"), ("Dishonored - Definitive Edition - Amazon Luna", "Dishonored - Definitive Edition"),
    ("GRIP – prime gaming", "GRIP"), ("Prey (Amazon Prime)", "Prey"), ("Amazon Luna Giveaway – Prey", "Prey"), ("Prime Gaming: Prey", "Prey"),
    ("Metroid Prime", "Metroid Prime"), ("Amazon Prime", "Amazon Prime"), ("Styx - Master of Shadows", "Styx - Master of Shadows"),
])
def test_who_gave_a_game_away_is_not_part_of_its_name(written, title):
    history = f"order #aaaa1111bbbb\nOct 23, 2026\n0.00 (Free)\n0.00\n{written}\n"
    assert [r["title"] for r in parse.from_text(history) + parse.from_text(written)] == [title] * 2


def test_a_complete_pack_is_a_game_and_a_demo_is_not():
    assert library._addon("Captain Blood Demo") == "sure" and library.ADDON.search("Party Pack")
    assert not library.ADDON.search("XCOM: Enemy Unknown Complete Pack")
    assert library.core("XCOM: Enemy Unknown Complete Pack") == "xcom enemy unknown"


def test_a_history_needs_its_account(api):
    r = api.post("/api/imports", data={"text": EPIC_HISTORY})
    assert r.status_code == 400 and "which account" in r.json()["detail"]
    imp = do_import(api, text=EPIC_HISTORY, store="epic", account="me@mail.com")
    assert {r["data"]["account"] for r in imp["rows"]} == {"me@mail.com"}
    assert parse.from_text("Epic (one@mail.com)\n----\n" + EPIC_HISTORY)[0]["data"]["account"] == "one@mail.com"


def test_remove_all_keeps_a_backup_and_frees_waiting_rows(api):
    api.post("/api/games", json={"title": "Prey"})
    api.get("/api/search?q=cyberpunk")
    api.post("/api/games", json={"title": "x", "metadata_id": "steam:1"})
    api.post("/api/games", json={"title": "Cyberpunk 2077", "metadata_id": "steam:1", "ownership": {}, "allow_duplicate": True})
    imp = do_import(api, text="Cyberpunk 2077")
    assert states(imp) == ["duplicate"]
    r = api.delete("/api/games").json()
    assert r["removed"] == 2 and api.get("/api/games").json() == []
    saved = sqlite3.connect(db_module.PATH.with_name(r["backup"]))
    assert saved.execute("SELECT count(*) FROM games").fetchone() == (2,)
    assert states(api.get(f"/api/imports/{imp['id']}").json()) == ["confirmed"]


def test_epic_copies_are_for_pc_or_mobile(api):
    text = "Epic (one@mail.com)\nCyberpunk 2077\nSteam\nPokemon and Friends"
    imp = do_import(api, text=text, epic_platform="Mobile")
    assert [r["data"]["platform"] for r in imp["rows"]] == ["Mobile", ""]
    assert [r["data"]["platform"] for r in do_import(api, text=text)["rows"]] == ["PC", ""]
    row = imp["rows"][0]["id"]
    api.patch(f"/api/import-rows/{row}", json={"platform": "PC"})
    api.post(f"/api/imports/{imp['id']}/commit")
    # The mobile version on the same account is a second copy.
    mobile = do_import(api, text=text, epic_platform="Mobile")
    assert states(mobile) == ["confirmed", "duplicate"]
    api.post(f"/api/imports/{mobile['id']}/commit")
    copies = [o for g in api.get("/api/games").json() for o in g["ownerships"] if o["store"] == "Epic Games"]
    assert sorted(o["platform"] for o in copies) == ["Mobile", "PC"]
    api.post("/api/ownerships/mark", json={"ids": [o["id"] for o in copies], "platform": "Mobile"})
    after = [o for g in api.get("/api/games").json() for o in g["ownerships"] if o["store"] == "Epic Games"]
    assert [(o["platform"], o["ownership_type"]) for o in after] == [("Mobile", "purchased")] * 2


def epic_history(*claims):
    return "".join(f"{day}\nDescriptionPurchased{title}\nPrice- ₹0.00\nMarketplace{(*market, 'Epic Games Store')[0]}\n\t\n"
                   for day, title, *market in claims)


def test_epic_history_tells_mobile_from_pc():
    from server.epic import platforms

    def of(*claims):
        return platforms([("me", name, day, price) for name, day, price in claims])

    assert of(("dead cells", "2025-12-12", 0), ("hogwarts legacy", "2025-12-12", 0), ("loop hero", "2023-08-03", 0),
              ("rocket league sideswipe", "2025-01-26", 0)) == ["Mobile", "PC", "PC", "Mobile"]
    # Given on both on the same day: one claim is unclear, two claims are one of each.
    assert of(("machinarium", "2025-08-28", 0)) == [""]
    assert of(("zoeti", "2025-11-21", 0), ("zoeti", "2025-11-20", 0)) == ["Mobile", "PC"]
    assert platforms([("a", "zoeti", "2025-11-21", 0), ("b", "zoeti", "2025-11-20", 0)]) == ["", ""]
    # Another week tells them apart, a price or a date after the list does not.
    assert of(("down in bermuda", "2026-05-21", 0)) == ["PC"] and of(("down in bermuda", "2026-08-27", 0)) == ["Mobile"]
    assert of(("evoland 2", "2026-08-27", 17.96), ("some new game", "2027-02-01", 0), ("some new game", None, None)) == ["", "", "PC"]


def test_store_names_need_little_review(api, steam, monkeypatch):
    plain = steam.details
    known = {"steam:3": 9000, "steam:4": 12}
    monkeypatch.setattr(steam, "details", lambda ids: [m | {"reviews": known.get(m["metadata_id"], 60)} for m in plain(ids)])
    text = epic_history(("Dec 19, 2024", "Prey"), ("Dec 18, 2024", "Cyberpunk 2077 - Standard Edition"), ("Dec 17, 2024", "The Witcher 3"),
                        ("Dec 16, 2024", "VALORANT"), ("Dec 15, 2024", "Prey - Mooncrash"), ("Dec 14, 2024", "Party Pack"),
                        ("Dec 13, 2024", "Desert City", "Fab Marketplace"), ("Aug 28, 2025", "Machinarium"))
    imp = do_import(api, text=text, store="Epic", account="me@mail.com")
    assert [(r["state"], r["metadata_id"]) for r in imp["rows"]] == [
        ("confirmed", "steam:3"), ("confirmed", "steam:1"), ("confirmed", "steam:2"), ("confirmed", None),
        ("skipped", None), ("skipped", None), ("skipped", None), ("review", None)]
    # Choosing the platform was all that was missing.
    api.patch(f"/api/import-rows/{imp['rows'][-1]['id']}", json={"platform": "Mobile"})
    api.post(f"/api/imports/{imp['id']}/commit")
    kinds = {g["title"]: (o["ownership_type"], o["purchase_price"], o["platform"]) for g in api.get("/api/games").json() for o in g["ownerships"]}
    assert kinds == {"Prey": ("purchased", 0, "PC"), "Cyberpunk 2077": ("purchased", 0, "PC"), "The Witcher 3: Wild Hunt": ("purchased", 0, "PC"),
                     "VALORANT": ("free", 0, "PC"), "Machinarium": ("purchased", 0, "Mobile")}


def test_older_libraries_are_corrected_once(api):
    text = epic_history(("Nov 21, 2025", "Zoeti"), ("Nov 20, 2025", "Zoeti"), ("Dec 12, 2025", "Dead Cells"), ("Jan 28, 2022", "VALORANT"),
                        ("Dec 18, 2024", "Cyberpunk 2077 - Standard Edition"))
    imp = do_import(api, text=text, store="Epic", account="me@mail.com", epic_platform="PC")
    assert states(imp) == ["confirmed", "duplicate", "confirmed", "confirmed", "confirmed"]
    api.patch(f"/api/import-rows/{imp['rows'][-1]['id']}", json={"state": "review"})
    api.post(f"/api/imports/{imp['id']}/commit")
    # As the earlier version saved it: every claim for 0 was free.
    with db_module.db(write=True) as c:
        c.execute("UPDATE ownerships SET ownership_type='free'")
        c.execute("UPDATE import_rows SET data=json_remove(json_set(data,'$.ownership_type','free'),'$.receipt')")
        c.execute("PRAGMA user_version=0")
    library.upgrade()
    library.start_matching(imp["id"])
    assert states(wait(api, imp["id"])) == ["added", "confirmed", "added", "added", "confirmed"]
    api.post(f"/api/imports/{imp['id']}/commit")

    def saved():
        return sorted((g["title"], o["platform"], o["ownership_type"]) for g in api.get("/api/games").json() for o in g["ownerships"])

    right = [("Cyberpunk 2077", "PC", "purchased"), ("Dead Cells", "Mobile", "purchased"), ("VALORANT", "PC", "free"),
             ("Zoeti", "Mobile", "purchased"), ("Zoeti", "PC", "purchased")]
    assert saved() == right
    assert len(list(db_module.PATH.parent.glob("library-before-epic-update-*.db"))) == 1
    # A later choice of the user stays.
    ids = [o["id"] for g in api.get("/api/games").json() for o in g["ownerships"]]
    api.post("/api/ownerships/mark", json={"ids": ids, "ownership_type": "free"})
    library.upgrade()
    assert {k for *_, k in saved()} == {"free"}


def covers(api):
    for _ in range(200):
        if not api.get("/api/sync").json()["running"]:
            break
        time.sleep(0.02)
    return {g["title"]: g["cover_url"] for g in api.get("/api/games").json()}


def test_missing_pictures_and_data_are_found(api, monkeypatch):
    for title in ("Spellbreak", "Doodle Farm: Breeds and Beasts", "Julai"):
        api.post("/api/games", json={"title": title})
    covers(api)
    library.sync()  # one added while a search was ending waits for the next one
    assert covers(api) == {"Spellbreak": "https://x/wiki.jpg", "Doodle Farm: Breeds and Beasts": "https://x/app.jpg", "Julai": None}
    # A picture may come from another game in the series, data may not.
    assert {g["title"]: g["description"] for g in api.get("/api/games").json()} == {
        "Spellbreak": "Spells.", "Doodle Farm: Breeds and Beasts": None, "Julai": None}
    # Nothing is asked twice, unless the user wants it.
    monkeypatch.setattr(art, "from_app_store", lambda name: {"cover_url": "https://x/new.jpg", "description": "New.", "release_date": "2020-01-01"})
    library.sync()
    assert covers(api)["Julai"] is None
    assert api.post("/api/sync").status_code == 202
    assert covers(api)["Julai"] == "https://x/new.jpg"
    assert covers(api)["Spellbreak"] == "https://x/wiki.jpg"


def test_resync_fills_a_matched_game(api, steam, monkeypatch):
    api.get("/api/search?q=cyberpunk")
    api.post("/api/games", json={"title": "x", "metadata_id": "steam:1"})
    covers(api)
    plain_details = steam.details
    monkeypatch.setattr(steam, "details", lambda ids: [m | {"description": "Night City.", "genres": ["Other"]} for m in plain_details(ids)])
    api.post("/api/sync")
    covers(api)
    game = api.get("/api/games").json()[0]
    assert (game["description"], game["genres"]) == ("Night City.", ["RPG"])


def test_names_to_find_pictures_for():
    assert art.names("Fallout® Classic Collection", "Fallout® Classic Collection")[-1] == "Fallout"
    assert art.names("3 out of 10: Season Two", "3 out of 10: Season Two")[-1] == "3 out of 10"
    assert art.names("Hood: Outlaws & Legends", "Hood: Outlaws & Legends")[0] == "Hood: Outlaws & Legends"


def test_an_uploaded_picture_is_kept_and_backed_up(api):
    id = api.post("/api/games", json={"title": "Julai"}).json()["id"]
    png = io.BytesIO()
    Image.new("RGBA", (1200, 1800), (200, 10, 10, 255)).save(png, "PNG")
    assert api.post(f"/api/games/{id}/cover", files={"file": ("a.png", png.getvalue())}).status_code == 204
    url = covers(api)["Julai"]
    shown = api.get(url)
    assert shown.headers["content-type"] == "image/jpeg" and Image.open(io.BytesIO(shown.content)).size == (600, 900)
    assert api.post(f"/api/games/{id}/cover", files={"file": ("a.png", b"<svg onload=alert(1)>")}).status_code == 400
    assert api.post("/api/games/nope/cover", files={"file": ("a.png", png.getvalue())}).status_code == 404

    backup = api.get("/api/export.json").content
    assert b"data:image/jpeg;base64," in backup
    api.delete(f"/api/games/{id}")
    assert api.get(url).status_code == 404
    imp = do_import(api, "backup.json", backup)
    api.post(f"/api/imports/{imp['id']}/commit")
    assert api.get(covers(api)["Julai"]).content[:2] == b"\xff\xd8"
    # A damaged picture does not stop the game from coming back.
    api.delete("/api/games")
    broken = backup.replace(base64.b64encode(b"\xff\xd8\xff"), b"AAAA")
    imp = do_import(api, "backup.json", broken)
    api.post(f"/api/imports/{imp['id']}/commit")
    assert covers(api) == {"Julai": None}


def test_a_picture_chosen_while_importing_is_kept(api):
    png = io.BytesIO()
    Image.new("RGB", (60, 90)).save(png, "PNG")
    upload = {"file": ("a.png", png.getvalue())}
    imp = do_import(api, text="Cyberpunk 2077\nJulai\nTetris")
    linked, uploaded, plain = (f"/api/import-rows/{r['id']}" for r in imp["rows"])
    assert api.patch(linked, json={"cover_url": "http://x/a.jpg"}).status_code == 422
    assert api.patch(linked, json={"cover_url": "https://x/mine.jpg"}).status_code == 204
    assert api.post(f"{uploaded}/cover", files={"file": ("a.png", b"no")}).status_code == 400
    assert api.post(f"{uploaded}/cover", files=upload).status_code == 204
    for row in (uploaded, plain):
        api.patch(row, json={"state": "confirmed", "metadata_id": None})
    assert api.post(f"/api/imports/{imp['id']}/commit").json() == {"added": 3}
    got = covers(api)
    assert got["Cyberpunk 2077"] == "https://x/mine.jpg" and api.get(got["Julai"]).content[:2] == b"\xff\xd8"
    assert api.post(f"{uploaded}/cover", files=upload).status_code == 409

    # Matching the game later does not replace the picture either.
    id = api.post("/api/games", json={"title": "Prey"}).json()["id"]
    api.patch(f"/api/games/{id}", json={"cover_url": "https://x/prey.jpg"})
    api.get("/api/search?q=prey")
    api.post("/api/games", json={"title": "Prey", "metadata_id": "steam:3", "ownership": {"store": "GOG", "account": "me"}})
    assert covers(api)["Prey"] == "https://x/prey.jpg"


def test_picture_search(api, steam, monkeypatch):
    def found(q):
        return [p["cover_url"] for p in api.get("/api/pictures", params={"q": q}).json()]

    assert found("Prey") == ["https://x/c.jpg", "https://x/i.png"]
    steam.down = True
    assert found("Spellbreak") == ["https://x/wiki.jpg"]

    def down(*_):
        raise OSError("offline")
    monkeypatch.setattr(play, "search", down)
    monkeypatch.setattr(art, "from_wikipedia", down)
    assert api.get("/api/pictures?q=Prey").status_code == 502


def test_the_newest_game_of_each_import_and_copy_dates(api):
    text = epic_history(("Dec 18, 2024", "VALORANT"), ("Dec 19, 2024", "Prey"))
    imp = do_import(api, text=text, store="Epic", account="me@mail.com")
    listed = api.get("/api/imports").json()[0]
    assert listed["sources"] == [{"store": "Epic Games", "account": "me@mail.com", "latest_date": "2024-12-19", "latest_title": "Prey"}]
    api.post(f"/api/imports/{imp['id']}/commit")
    own = next(o for g in api.get("/api/games").json() for o in g["ownerships"])
    assert own["added_at"][:4] == str(date.today().year)
    saved = api.get("/api/export.json").content.replace(own["added_at"].encode(), b"2020-01-02T00:00:00.000Z")
    api.delete("/api/games")
    imp = do_import(api, "backup.json", saved)
    api.post(f"/api/imports/{imp['id']}/commit")
    assert next(o for g in api.get("/api/games").json() for o in g["ownerships"])["added_at"].startswith("2020-01-02")


def test_a_later_paste_uses_the_copies_saved_before(api):
    pc = do_import(api, text=epic_history(("Aug 28, 2025", "Machinarium")), store="Epic", account="me@mail.com", epic_platform="PC")
    api.post(f"/api/imports/{pc['id']}/commit")
    later = do_import(api, text=epic_history(("Aug 30, 2025", "Machinarium"), ), store="Epic", account="me@mail.com")
    assert [(r["state"], r["data"]["platform"]) for r in later["rows"]] == [("confirmed", "Mobile")]
    again = do_import(api, text=epic_history(("Aug 28, 2025", "Machinarium")), store="Epic", account="me@mail.com")
    assert states(again) == ["duplicate"]


def play_order(title, day, price, *said):
    return "\n".join([title, title, *said, day, price]) + "\n"


PLAY_HISTORY = ("Order history\n" + play_order("ChatGPT Go", "30 Oct 2026", "₹399.00", "Cancelled") + play_order("PasteLina - Icon Pack", "30 Oct 2026", "₹0.00")
                + play_order("Stark Stretch", "7 Mar 2026", "₹0.00") + play_order("Pack of 1 Spotlight", "7 Apr 2026", "₹29.00", "Paid by someone else") + "Report a problem\n"
                + play_order("Prey", "21 Mar 2026", "₹0.00") + play_order("Lost App", "20 Mar 2026", "₹0.00")
                + play_order("PasteLina - Icon Pack", "1 Mar 2026", "₹50.00", "Refunded"))


def test_google_play_orders_are_sorted_into_sections(api):
    r = api.post("/api/imports", data={"text": PLAY_HISTORY})
    assert r.status_code == 400 and "which account" in r.json()["detail"]
    imp = do_import(api, text=PLAY_HISTORY, account="me@mail.com")
    assert [(r["title"], r["state"], r["data"]["kind"]) for r in imp["rows"]] == [
        ("ChatGPT Go", "review", "subscription"), ("PasteLina - Icon Pack", "confirmed", "app"), ("Stark Stretch", "confirmed", "app"),
        ("Pack of 1 Spotlight", "skipped", "app"), ("Prey", "confirmed", "game"), ("Lost App", "review", "app"), ("PasteLina - Icon Pack", "skipped", "app")]
    first = imp["rows"][0]["data"]
    assert (first["store"], first["platform"], first["purchase_date"], first["purchase_price"]) == ("Google Play", "Mobile", "2026-10-30", 399)
    api.patch(f"/api/import-rows/{imp['rows'][0]['id']}", json={"state": "confirmed"})
    api.patch(f"/api/import-rows/{imp['rows'][5]['id']}", json={"kind": "game", "state": "confirmed"})
    api.post(f"/api/imports/{imp['id']}/commit")
    saved = {g["title"]: (g["kind"], g["status"], g["ownerships"][0]["ownership_type"]) for g in api.get("/api/games").json()}
    # An app that costs money and was given away is paid at 0; one that is free for everyone is free.
    assert saved == {"ChatGPT Go": ("subscription", "cancelled", "subscription"), "PasteLina - Icon Pack": ("app", "owned", "purchased"),
                     "Stark Stretch": ("app", "owned", "free"), "Prey": ("game", "owned", "purchased"), "Lost App": ("game", "owned", "purchased")}
    covers(api)
    assert states(do_import(api, text=PLAY_HISTORY, account="me@mail.com")) == [
        "review", "duplicate", "duplicate", "skipped", "duplicate", "review", "skipped"]
    # A game moved to Apps stays there, and the next import still knows it.
    prey = next(g for g in api.get("/api/games").json() if g["title"] == "Prey")
    api.patch(f"/api/games/{prey['id']}", json={"kind": "app", "status": "owned"})
    imp = do_import(api, text=PLAY_HISTORY, account="me@mail.com")
    assert states(imp)[4] == "duplicate"
    api.post(f"/api/imports/{imp['id']}/commit")
    saved["Prey"] = ("app", "owned", "purchased")
    assert {g["title"]: g["kind"] for g in api.get("/api/games").json()} == {t: v[0] for t, v in saved.items()}
    # The backup keeps the sections.
    backup = api.get("/api/export.json").content
    api.delete("/api/games")
    imp = do_import(api, "backup.json", backup)
    api.post(f"/api/imports/{imp['id']}/commit")
    assert {g["title"]: (g["kind"], g["status"], g["ownerships"][0]["ownership_type"]) for g in api.get("/api/games").json()} == saved


def test_google_play_search_finds_little_known_apps(monkeypatch):
    asked = []

    def page(path, params):
        asked.append(params.get("q") or params["id"])
        if path == "apps/details":
            name = {"a.known": "Money Manager", "a.small": "Money &amp; Bills"}[params["id"]]
            return f'<script type="application/ld+json">{{"name": "{name}", "applicationCategory": "FINANCE"}}</script>'
        shown = [("a.small", "Money &amp; Bills")] if params["q"] == '"Money & Bills"' else [("a.known", "Money Manager")]
        return "".join(f'<a class="x" href="/store/apps/details?id={i}"><span>₹1</span><span class="t">{t}</span></a>' for i, t in shown)
    monkeypatch.setattr(play, "_page", page)
    assert [a["title"] for a in play.search("Money & Bills")] == ["Money & Bills"] and asked == ['"Money & Bills"', "a.small"]
    assert [a["title"] for a in play.search("Gone App")] == ["Money Manager"]
    assert [a["title"] for a in play.search("https://play.google.com/store/apps/details?hl=en&id=a.small")] == ["Money & Bills"]


def test_unknown_play_names_can_be_looked_up_again(api, monkeypatch):
    text = "Order history\n" + "".join(play_order(t, "20 Sept 2026", p) for t, p in (
        ("Lost App", "₹0.00"), ("SH027 Watch Face, WearOS watch", "₹0.00"), ("Folder Widget - Pro", "₹149.00"),
        ("Smartwatch (WearOS) App Unlock", "₹399.00"), ("Pre-registration Reward", "₹0.00")))
    imp = do_import(api, text=text, account="me@mail.com")
    assert states(imp) == ["review", "confirmed", "confirmed", "skipped", "skipped"]
    assert {(r["metadata_id"], r["data"]["kind"], r["data"]["purchase_date"]) for r in imp["rows"]} == {(None, "app", "2026-09-20")}
    monkeypatch.setattr(play, "search", lambda name, limit=4: [play_search("Prey")[0] | {"title": name}])
    api.post(f"/api/imports/{imp['id']}/retry")
    again = wait(api, imp["id"])
    assert states(again)[0] == "confirmed" and again["rows"][0]["metadata_id"] and again["rows"][0]["note"] == ""


def test_september_dates_of_older_imports_are_repaired_once(api):
    imp = do_import(api, text=play_order("PasteLina - Icon Pack", "20 Sept 2026", "₹0.00") + play_order("Lost App", "1 Sept 2024", "₹0.00"), account="me@mail.com")
    api.post(f"/api/imports/{imp['id']}/commit")
    with db_module.db(write=True) as c:
        c.execute("UPDATE ownerships SET purchase_date=NULL")
        for day, title in (("20 Sept 2026", "PasteLina - Icon Pack"), ("1 Sept 2024", "Lost App")):
            c.execute("UPDATE import_rows SET data=json_set(data,'$.purchase_date',NULL), note=trim(? || note) WHERE title=?",
                      (f"Date “{day}” is unclear. Set it by hand. ", title))
        c.execute("PRAGMA user_version=1")
    library.upgrade()
    library.upgrade()
    assert [o["purchase_date"] for g in api.get("/api/games").json() for o in g["ownerships"]] == ["2026-09-20"]
    rows = api.get(f"/api/imports/{imp['id']}").json()["rows"]
    assert [r["data"]["purchase_date"] for r in rows] == ["2026-09-20", "2024-09-01"] and not any("unclear" in r["note"] for r in rows)
    assert len(list(db_module.PATH.parent.glob("library-before-september-update-*.db"))) == 1


def test_each_payment_of_a_subscription_is_kept_once(api):
    own = {"store": "Google Play", "account": "me@mail.com", "ownership_type": "subscription", "purchase_price": 399, "currency": "INR"}
    for day, code in (("2026-09-30", 201), ("2026-10-30", 201), ("2026-10-30", 409)):
        body = {"title": "ChatGPT Go", "kind": "subscription", "status": "active", "ownership": own | {"purchase_date": day}}
        assert api.post("/api/games", json=body).status_code == code
    games = api.get("/api/games").json()
    assert len(games) == 1 and len(games[0]["ownerships"]) == 2
    assert covers(api) == {"ChatGPT Go": "https://x/i.png"}


def test_a_game_from_play_and_steam_is_one_game_and_an_app_is_not(api):
    def bring(**form):
        imp = do_import(api, **form)
        for r in imp["rows"]:
            api.patch(f"/api/import-rows/{r['id']}", json={"state": "confirmed"})
        api.post(f"/api/imports/{imp['id']}/commit")

    bring(text="Prey", store="Steam", account="me")
    bring(text=play_order("Prey", "21 Mar 2026", "₹0.00"), account="me@mail.com")
    games = api.get("/api/games").json()
    assert [(g["title"], len(g["ownerships"])) for g in games] == [("Prey", 2)]
    api.post("/api/games", json={"title": "Prey", "kind": "app"})
    assert len(api.get("/api/games").json()) == 2


def test_store_links_are_saved_even_when_the_store_removed_the_item(api, monkeypatch):
    gone = "https://play.google.com/store/apps/details?id=com.gone&hl=en_IN"
    monkeypatch.setattr(play, "search", lambda name, limit=4: [] if "com.gone" in name else play_search(name))
    assert api.get("/api/search", params={"q": gone}).json() == []
    assert api.get("/api/search", params={"q": "https://store.steampowered.com/app/1/Cyberpunk/"}).json()[0]["metadata_id"] == "steam:1"
    assert api.get("/api/search", params={"q": "https://example.com/prey"}).json() == []

    id = api.post("/api/imports", data={"text": "Gone Game", "store": "Google Play", "account": "a"}).json()["id"]
    row = wait(api, id)["rows"][0]
    url = f"/api/import-rows/{row['id']}"
    assert api.patch(url, json={"website": "javascript:alert(1)"}).status_code == 422
    assert api.patch(url, json={"metadata_id": None, "title": "Gone Game", "state": "confirmed", "website": gone}).status_code == 204
    assert api.post(f"/api/imports/{id}/commit").json() == {"added": 1}
    assert api.get("/api/games").json()[0]["website"] == gone
    api.post("/api/games", json={"title": "By hand", "status": "wishlist", "website": gone})
    assert next(g for g in api.get("/api/games").json() if g["title"] == "By hand")["website"] == gone


def test_linking_a_saved_game_keeps_its_name_and_the_chosen_picture(api):
    api.get("/api/search", params={"q": "cyberpunk"})
    ids = [api.post("/api/games", json={"title": t, "status": "wishlist"}).json()["id"] for t in ("My Cyberpunk", "Other")]
    api.patch(f"/api/games/{ids[0]}", json={"cover_url": "https://x/mine.jpg"})
    game = lambda: next(g for g in api.get("/api/games").json() if g["id"] == ids[0])
    link = lambda id, **body: api.post(f"/api/games/{id}/link", json={"metadata_id": "steam:1", **body}).status_code
    assert link(ids[0], keep_picture=True) == 204
    assert (game()["title"], game()["cover_url"], game()["genres"]) == ("My Cyberpunk", "https://x/mine.jpg", ["RPG"])
    assert link(ids[0]) == 204 and game()["cover_url"] == "https://x/c.jpg"
    assert link(ids[1]) == 409 and link("nope") == 404


def play_html(title, date, price, id, kind=7, said=""):
    link = f'<a class="x" href="/store/apps/details?id={id}">{title}</a>' if id else title
    return (f'<div data-item-type="{kind}"><div><img src="https://play-lh.googleusercontent.com/ic-{kind}_a=s50" srcset="x 2x" alt="{title}"></div>'
            f'<div><div>{link}<div>{said}</div></div><div>{date}</div></div><div>{price}</div><div></div></div>')


def test_google_play_html_finds_apps_by_their_link(api, monkeypatch):
    known = {"a.new": ("New Name", "game"), "a.chat": ("ChatGPT", "app"), "a.city": ("City", "game")}
    monkeypatch.setattr(play, "details", lambda id: {"metadata_id": f"play:{id}", "title": known[id][0], "kind": known[id][1], "website": "https://x/new",
                                                     "cover_url": "https://x/new.png", "release_date": None, "genres": []} if id in known else None)
    text = (play_html("ChatGPT Go", "30 Oct 2026", "₹399.00", "a.chat", 21, "Cancelled") + play_html("Old &amp; Name", "20 Sept 2026", "₹1,050.00", "a.new")
            + play_html("Gone", "1 Mar 2024", "₹0.00", "a.gone") + play_html("Back", "1 Mar 2024", "₹10.00", "a.new", 7, "Refunded")
            + play_html("Season pass", "1 Mar 2024", "₹10.00", "a.city", 99) + play_html("No link", "1 Mar 2024", "₹10.00", "")
            + '<div data-item-type="7"><img src="https://play-lh')
    assert "which account" in api.post("/api/imports", data={"text": text}).json()["detail"]
    imp = do_import(api, text=text, account="me@mail.com")
    assert [(r["title"], r["state"], r["data"]["kind"], r["metadata_id"]) for r in imp["rows"]] == [
        ("ChatGPT Go", "confirmed", "subscription", None), ("Old & Name", "confirmed", "game", "play:a.new"), ("Gone", "confirmed", "app", None),
        ("Back", "skipped", "app", None), ("Season pass", "review", "app", None), ("No link", "confirmed", "app", None)]
    assert "middle of the order" in imp["rows"][-1]["note"]
    assert (imp["rows"][1]["data"]["purchase_date"], imp["rows"][1]["data"]["purchase_price"]) == ("2026-09-20", 1050)
    # A picture and link that are already there stay.
    mine = api.post("/api/games", json={"title": "No link", "kind": "app", "status": "wishlist", "website": "https://x/mine"}).json()["id"]
    api.patch(f"/api/games/{mine}", json={"cover_url": "https://x/mine.png"})
    api.post(f"/api/imports/{imp['id']}/commit")
    page, icon = "https://play.google.com/store/apps/details?id=", "https://play-lh.googleusercontent.com/ic-"
    assert {g["title"]: (g["status"], g["website"], g["cover_url"]) for g in api.get("/api/games").json()} == {
        "ChatGPT Go": ("cancelled", page + "a.chat", icon + "21_a=s512"), "New Name": ("owned", "https://x/new", "https://x/new.png"),
        "Gone": ("owned", page + "a.gone", icon + "7_a=s512"), "No link": ("owned", "https://x/mine", "https://x/mine.png")}


def test_one_unusual_order_does_not_stop_a_google_play_html(api, monkeypatch):
    monkeypatch.setattr(play, "details", lambda id: None)
    imp = do_import(api, account="a", text=play_html("Soon", "soon", "₹1.00", "a.a") + play_html("No price", "1 Mar 2024", "", "a.b")
                    + play_html("Monthly", "Paid on 1 Mar 2024", "₹399.00/month", "a.c") + play_html("Fine", "1 Mar 2024", "₹1.00", "a.d"))
    assert [(r["title"], r["state"], r["data"]["purchase_date"], r["data"]["purchase_price"]) for r in imp["rows"]] == [
        ("Soon", "review", None, 1), ("No price", "review", "2024-03-01", None),
        ("Monthly", "confirmed", "2024-03-01", 399), ("Fine", "confirmed", "2024-03-01", 1)]
    assert "No price was found in “No price · 1 Mar 2024”" in imp["rows"][1]["note"]
    bare = "".join(play_html(t, "1 Mar 2024", "₹1.00", "a.d") for t in ("One", "Two")).replace("data-item-type", "data-x")
    assert [r["title"] for r in do_import(api, text=bare, account="b")["rows"]] == ["One", "Two"]


def media(title, section, id):
    return {"metadata_id": f"play:{section}/{id}", "title": title, "cover_url": f"https://x/{id}.jpg", "description": "d", "release_date": None,
            "website": play.page_of(f"{section}/{id}"), "genres": ["Drama"], "kind": play.MEDIA[section]}


def test_movies_and_books_of_a_google_play_history_get_their_own_sections(api, monkeypatch):
    shop = {"movies": [("Sintel", "s1"), ("Blank: A Love Story", "b1"), ("Twin Film", "t1"), ("Twin Film", "t2")], "books": [("Dragons (Book 1)", "d1")]}
    monkeypatch.setattr(play, "search_media", lambda name, section, limit=6, exact=False: [
        media(t, section, i) for t, i in shop[section] if play.key(t) == play.key(name)])
    order = lambda title, *more: "\n".join([title, title, "5 Sept 2017", "₹0.00", *more]) + "\n"
    buttons = ("Delete forever", "Show or hide from my library")
    text = (order("(Sample) Maths 11", *buttons) + order("PasteLina - Icon Pack") + order("Dragons (Book 1)", *buttons) + order("Sintel")
            + order("Twin Film") + order("(Sample) Dragons (Book 1)", *buttons) + "Blank: A Love Story\nBlank: A Love Story\n19 Oct 2014")
    imp = do_import(api, text=text, account="me")
    assert [(r["title"], r["state"], r["data"]["kind"], r["metadata_id"], r["data"]["edition"]) for r in imp["rows"]] == [
        ("(Sample) Maths 11", "confirmed", "book", None, "Sample"), ("PasteLina - Icon Pack", "confirmed", "app", "play:PasteLina - Icon Pack", ""),
        ("Dragons (Book 1)", "confirmed", "book", "play:books/d1", ""), ("Sintel", "review", "movie", "play:movies/s1", ""),
        ("Twin Film", "review", "movie", "play:movies/t1", ""), ("(Sample) Dragons (Book 1)", "confirmed", "book", "play:books/d1", "Sample"),
        ("Blank: A Love Story", "review", "movie", "play:movies/b1", "")]
    assert "before the price" in imp["rows"][-1]["note"] and imp["rows"][-1]["data"]["purchase_date"] == "2014-10-19"
    api.post(f"/api/imports/{imp['id']}/commit")
    assert {(g["title"], g["kind"], len(g["ownerships"])) for g in api.get("/api/games").json()} == {
        ("(Sample) Maths 11", "book", 1), ("PasteLina - Icon Pack", "app", 1), ("Dragons (Book 1)", "book", 2)}
    # Two movies may share a name.
    with db_module.db(write=True) as c:
        for i in ("t1", "t2"):
            c.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (f"play:movies/{i}", json.dumps(media("Twin Film", "movies", i))))
    for i in ("t1", "t2"):
        assert api.post("/api/games", json={"title": "Twin Film", "metadata_id": f"play:movies/{i}", "kind": "movie", "status": "wishlist"}).status_code == 201
    assert len([g for g in api.get("/api/games").json() if g["kind"] == "movie"]) == 2


def test_google_play_html_tells_movies_and_books_by_their_link(api, monkeypatch):
    monkeypatch.setattr(play, "details", lambda ref: media("Film", "movies", "f.P") if ref == "movies/f.P" else None)
    html = (play_html("Film", "1 Mar 2024", "₹0.00", "f.P", 25).replace("/store/apps/details", "/store/movies/details/Film")
            + play_html("Lost Book", "1 Mar 2024", "₹0.00", "b-_1", 5).replace("/store/apps/", "/store/books/"))
    imp = do_import(api, text=html, account="me")
    assert [(r["state"], r["data"]["kind"], r["metadata_id"], r["data"]["page"]) for r in imp["rows"]] == [
        ("confirmed", "movie", "play:movies/f.P", "https://play.google.com/store/movies/details?id=f.P"),
        ("confirmed", "book", None, "https://play.google.com/store/books/details?id=b-_1")]


def test_a_book_page_is_read(monkeypatch):
    monkeypatch.setattr(play, "_page", lambda path, params: {
        "search": '<a class="x" href="/store/books/details/A_Dune?id=d-1"><img><div title="Dune &amp; Co"></div></a>'
                  '<a href="/store/books/details/B?id=d-2"><div title="Other"></div></a>',
        "books/details": '<meta property="og:title" content="Dune by F - Books on Google Play"><meta property="og:image" content="https://play.google.com/books/x/d-1?fife">'
                         '<meta itemprop="description" content="You will be able to read this."><meta itemprop="description" content="Sand &#39;n worms"><meta itemprop="description" content="F was born.">'
                         '<div itemprop="genre"><span aria-hidden="true">Sci-fi &amp; more</span></div><script type="application/ld+json">'
                         '{"name": "Dune & Co", "author": [{"name": "F"}], "workExample": {"datePublished": "2003-08-26"}}</script>'}[path])
    book, = play.search_media("Dune & Co", "books", exact=True)
    assert (book["metadata_id"], book["title"], book["developers"], book["release_date"], book["genres"], book["description"], book["cover_url"]) == (
        "play:books/d-1", "Dune & Co", ["F"], "2003-08-26", ["Sci-fi & more"], "Sand 'n worms", "https://play.google.com/books/x/d-1?fife=w512-h768")


def test_a_backup_keeps_copies_bought_on_different_days(api):
    own = {"store": "Steam", "account": "a", "purchase_date": "2024-01-01"}
    id = api.post("/api/games", json={"title": "Twice", "ownership": own}).json()["id"]
    api.post(f"/api/games/{id}/ownerships", json=own | {"purchase_date": "2025-01-01"})
    backup = api.get("/api/export.json").content
    assert states(do_import(api, "backup.json", backup)) == ["duplicate", "duplicate"]
    api.delete("/api/games")
    imp = do_import(api, "backup.json", backup)
    api.post(f"/api/imports/{imp['id']}/commit")
    assert [o["purchase_date"] for o in api.get("/api/games").json()[0]["ownerships"]] == ["2024-01-01", "2025-01-01"]
