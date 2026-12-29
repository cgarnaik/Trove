import base64
import csv
import hmac
import io
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Cookie, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import art, library
from .db import backup, db, init, insert, now, update
from .parse import GAME_FIELDS, KINDS, OWNERSHIP_TYPES, STATUSES, STORE_HEADINGS, ParseError, _key, from_text, parse_file

PASSWORD = os.environ.get("APP_PASSWORD", "")
# Railway provides the first; ALLOWED_HOSTS adds custom domains, separated by commas.
PUBLIC_HOSTS = [h.strip() for v in ("RAILWAY_PUBLIC_DOMAIN", "ALLOWED_HOSTS")
                for h in os.environ.get(v, "").split(",") if h.strip()]
MAX_UPLOAD = 25 * 1024 * 1024
SIGNED_IN = timedelta(days=400)  # the longest a browser keeps a cookie
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Link = Annotated[str, StringConstraints(pattern="^https://|^$", max_length=2000)]
Status = Literal[STATUSES]
Kind = Literal[KINDS]
OwnershipType = Literal[OWNERSHIP_TYPES]


class Login(BaseModel):
    password: str


class Ownership(BaseModel):
    store: Short = ""
    account: Short = ""
    edition: Short = ""
    platform: Short = ""
    purchase_date: date | None = None
    purchase_price: float | None = Field(None, ge=0, allow_inf_nan=False)
    currency: Annotated[str, StringConstraints(pattern="^[A-Z]{3}$")] | None = None
    ownership_type: OwnershipType = "purchased"

    @model_validator(mode="after")
    def needs_account(self):
        if self.store and not self.account and self.ownership_type not in ("physical", "borrowed"):
            raise ValueError("enter the account email or ID for this store")
        return self


class AccountFill(BaseModel):
    store: str
    account: Annotated[Short, Field(min_length=1)]


class Marking(BaseModel):
    ids: list[str]
    ownership_type: Literal["free", "purchased"] | None = None
    platform: Literal["PC", "Mobile"] | None = None


class NewGame(BaseModel):
    title: Title
    metadata_id: str | None = None
    kind: Kind = "game"
    status: Status = "owned"
    ownership: Ownership | None = None
    allow_duplicate: bool = False
    website: Link = ""


class GameLink(BaseModel):
    metadata_id: str
    keep_picture: bool = False


class GamePatch(BaseModel):
    title: Title = None
    website: Link = None
    cover_url: Link = None
    kind: Kind = None
    status: Status = None
    rating: int | None = Field(None, ge=1, le=10)
    hours_played: float = Field(None, ge=0, allow_inf_nan=False)
    favorite: bool = None
    notes: str = None


class RowPatch(BaseModel):
    title: Title = None
    metadata_id: str | None = None
    state: Literal["confirmed", "skipped", "review"] = None
    keep_duplicate: bool = None
    website: Link = None
    platform: Short = None
    kind: Kind = None
    cover_url: Link = None
    ownership: Ownership = None


def check_deployment(env, public_hosts):
    """Refuses to start online when that would expose or lose the library."""
    on_railway = "RAILWAY_ENVIRONMENT_NAME" in env
    if (on_railway or public_hosts) and len(env.get("APP_PASSWORD", "")) < 12:
        raise RuntimeError("Set APP_PASSWORD to a password of at least 12 characters.")
    if on_railway and not env.get("RAILWAY_VOLUME_MOUNT_PATH"):
        raise RuntimeError("Attach a volume to this service. Without one, every deploy would erase the library.")


@asynccontextmanager
async def lifespan(_):
    check_deployment(os.environ, PUBLIC_HOSTS)
    init()
    library.upgrade()
    with db() as c:
        unfinished = c.execute("SELECT DISTINCT import_id FROM import_rows WHERE state='pending'").fetchall()
    for r in unfinished:
        library.start_matching(r["import_id"])
    library.sync()
    yield


app = FastAPI(title="Trove", lifespan=lifespan)


def _token_hash(token):
    # Keyed with the password, so changing it signs every browser out.
    return hmac.digest(PASSWORD.encode(), token.encode(), "sha256")


def signed_in(token):
    oldest = (datetime.now(timezone.utc) - SIGNED_IN).isoformat()
    with db() as c:
        return c.execute("SELECT 1 FROM sessions WHERE hash=? AND created_at>?", (_token_hash(token), oldest)).fetchone() is not None


@app.middleware("http")
async def require_login(request, call_next):
    # The interface itself holds nothing private, and shows the sign-in page.
    path = request.scope["path"]
    public = path in ("/", "/index.html", "/api/login") or path.startswith("/assets/")
    if PASSWORD and not public and not await run_in_threadpool(signed_in, request.cookies.get("session", "")):
        return JSONResponse({"detail": "Sign in to open the library."}, 401)
    # Browsers attach the session to requests from other sites too, so those may not change anything.
    if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return Response("Request from another site refused.", 403)
    return await call_next(request)


# Without a password only this computer may connect, and no website may pose as it.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", *PUBLIC_HOSTS])


def found(ok):
    if not ok:
        raise HTTPException(404, "Not found. It may have been deleted.")


# shortcut: no limit on attempts, add one if the password is ever short enough to guess
@app.post("/api/login", status_code=204)
def login(body: Login, response: Response):
    if not hmac.compare_digest(body.password.encode(), PASSWORD.encode()):
        raise HTTPException(401, "The password is not right.")
    token = secrets.token_urlsafe(32)
    with db(write=True) as c:
        insert(c, "sessions", {"hash": _token_hash(token), "created_at": now()})
    response.set_cookie("session", token, max_age=int(SIGNED_IN.total_seconds()), httponly=True, samesite="lax", secure=bool(PUBLIC_HOSTS))


@app.post("/api/logout", status_code=204)
def logout(response: Response, session: Annotated[str, Cookie()] = ""):
    with db(write=True) as c:
        c.execute("DELETE FROM sessions WHERE hash=?", (_token_hash(session),))
    response.delete_cookie("session")


@app.get("/api/games")
def games():
    with db() as c:
        return library.all_games(c)


@app.get("/api/search")
def search(q: str, play: bool = False, kind: Kind = "app"):
    try:
        if q.strip().startswith(("https://", "http://")):
            return library.from_link(q)
        return (library.search_play(q, kind) if play else library.search(q)) if q.strip() else []
    except (OSError, ValueError, KeyError):
        raise HTTPException(502, "Search is unavailable. Check your connection, or add it without a match.")


@app.get("/api/pictures")
def pictures(q: Title, kind: Kind = "game"):
    try:
        return library.pictures(q, kind)
    except OSError:
        raise HTTPException(502, "Picture search is unavailable. Check your connection, or use a file or a link.")


@app.post("/api/games", status_code=201)
def add_game(body: NewGame):
    own = body.ownership and body.ownership.model_dump(mode="json")
    with db(write=True) as c:
        title = body.title
        meta = c.execute("SELECT json FROM metadata WHERE id=?", (body.metadata_id,)).fetchone()
        if meta:
            title = json.loads(meta["json"])["title"]
        existing = library.find_game(c, body.metadata_id if meta else None, title, body.kind)
        if existing and not body.allow_duplicate and (not own or library.is_owned(c, existing, own | {"kind": body.kind})):
            raise HTTPException(409, f"{title} is already in your library.")
        id = library.add(c, body.title, body.metadata_id, own, {"status": body.status, "kind": body.kind}, "manual")
        if body.website:
            update(c, "games", id, {"website": body.website})
    library.sync()
    return {"id": id}


@app.patch("/api/games/{id}", status_code=204)
def edit_game(id: str, body: GamePatch):
    with db(write=True) as c:
        changes = body.model_dump(exclude_unset=True)
        found(update(c, "games", id, changes))
        if "cover_url" in changes:
            c.execute("DELETE FROM covers WHERE game_id=?", (id,))


@app.post("/api/games/{id}/link", status_code=204)
def link_game(id: str, body: GameLink):
    with db(write=True) as c:
        found(c.execute("SELECT 1 FROM games WHERE id=?", (id,)).fetchone())
        meta = c.execute("SELECT json FROM metadata WHERE id=?", (body.metadata_id,)).fetchone()
        found(meta)
        other = c.execute("SELECT title FROM games WHERE metadata_id=? AND id<>?", (body.metadata_id, id)).fetchone()
        if other:
            raise HTTPException(409, f"This link already belongs to {other['title']} in your library.")
        library.link(c, id, json.loads(meta["json"]), body.keep_picture)


def read_picture(file):
    if (file.size or 0) > MAX_UPLOAD:
        raise HTTPException(413, "Pictures can be at most 25 MB.")
    try:
        return art.prepare(file.file.read())
    except ValueError as e:
        raise HTTPException(400, f"{file.filename}: {e}")


@app.post("/api/games/{id}/cover", status_code=204)
def upload_cover(id: str, file: UploadFile):
    jpeg = read_picture(file)
    with db(write=True) as c:
        found(c.execute("SELECT 1 FROM games WHERE id=?", (id,)).fetchone())
        library.save_cover(c, id, jpeg)


@app.get("/api/covers/{id}")
def cover(id: str):
    with db() as c:
        row = c.execute("SELECT jpeg FROM covers WHERE game_id=?", (id,)).fetchone()
    found(row)
    return Response(row["jpeg"], media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.get("/api/sync")
def sync_state():
    with db() as c:
        return {"running": "sync" in library._running, "left": library.sync_left(c)}


@app.post("/api/sync", status_code=202)
def sync():
    """Fills in missing pictures, descriptions, release dates and genres."""
    library.sync(again=True)


@app.delete("/api/games/{id}", status_code=204)
def delete_game(id: str):
    with db(write=True) as c:
        found(c.execute("DELETE FROM games WHERE id=?", (id,)).rowcount)
        library.refresh_duplicates(c)


@app.delete("/api/games")
def delete_all_games():
    saved = backup()
    with db(write=True) as c:
        removed = c.execute("DELETE FROM games").rowcount
        library.refresh_duplicates(c)
    return {"removed": removed, "backup": saved}


@app.post("/api/games/{id}/ownerships", status_code=201)
def add_ownership(id: str, body: Ownership):
    with db(write=True) as c:
        found(c.execute("SELECT 1 FROM games WHERE id=?", (id,)).fetchone())
        insert(c, "ownerships", {"id": str(uuid4()), "game_id": id, **body.model_dump(mode="json"), "source": "manual", "added_at": now()})
        c.execute("UPDATE games SET status='owned' WHERE id=? AND status='wishlist'", (id,))


@app.put("/api/ownerships/{id}", status_code=204)
def edit_ownership(id: str, body: Ownership):
    with db(write=True) as c:
        found(update(c, "ownerships", id, body.model_dump(mode="json")))


@app.delete("/api/ownerships/{id}", status_code=204)
def delete_ownership(id: str):
    with db(write=True) as c:
        found(c.execute("DELETE FROM ownerships WHERE id=?", (id,)).rowcount)


@app.post("/api/ownerships/mark", status_code=204)
def mark_ownerships(body: Marking):
    """Marks copies free or paid, or PC or mobile. Subscriptions, discs and borrowed games keep their type."""
    with db(write=True) as c:
        if body.platform:
            c.executemany("UPDATE ownerships SET platform=? WHERE id=?", [(body.platform, id) for id in body.ids])
        if not body.ownership_type:
            return
        c.executemany("UPDATE ownerships SET ownership_type=? WHERE id=? AND ownership_type IN ('free','purchased')",
                      [(body.ownership_type, id) for id in body.ids])


@app.post("/api/accounts", status_code=204)
def fill_account(body: AccountFill):
    """Sets the account on a store's copies that have none."""
    with db(write=True) as c:
        c.execute("UPDATE ownerships SET account=? WHERE store=? AND account='' "
                  "AND ownership_type NOT IN ('physical','borrowed')", (body.account, body.store))


@app.post("/api/imports", status_code=201)
def create_import(files: list[UploadFile] = File([]), text: str = Form(""), store: str = Form("", max_length=100),
                  account: str = Form("", max_length=100), epic_platform: Literal["", "PC", "Mobile"] = Form(""),
                  ownership_type: OwnershipType = Form("purchased")):
    rows, names = [], []
    store = STORE_HEADINGS.get(_key(store), store)
    if text.strip():
        names.append("Pasted list")
        try:
            rows += [(r, "Pasted list") for r in from_text(text)]
        except ParseError as e:
            raise HTTPException(400, f"Pasted text: {e}")
    for f in files:
        name = f.filename or "file"
        if (f.size or 0) > MAX_UPLOAD:
            raise HTTPException(413, f"{name}: files can be at most 25 MB.")
        try:
            rows += [(r, name) for r in parse_file(name, f.file.read())]
        except ParseError as e:
            raise HTTPException(400, f"{name}: {e}")
        names.append(name)
    if not rows:
        raise HTTPException(400, "Paste some game names or choose a file first.")
    if not account.strip():
        unnamed = next((r["data"]["store"] for r, _ in rows if r["data"].get("history") and not r["data"]["account"]), None)
        if unnamed:
            raise HTTPException(400, f"This {unnamed} history does not say which account it is from. Enter the account email or ID.")
    import_id = str(uuid4())
    for r, source in rows:
        data = r["data"]
        data["source"] = data.get("source") or source
        if not r["confirmed"]:
            data["store"] = data["store"] or store.strip()
            # The account belongs to the store chosen with it, not to other stores in the same list.
            if not store.strip() or library.norm(store) == library.norm(data["store"]):
                data["account"] = data["account"] or account.strip()
            data["ownership_type"] = data["ownership_type"] or ownership_type
            if STORE_HEADINGS.get(_key(data["store"])) == "Epic Games":
                data["platform"] = data["platform"] or epic_platform
            elif library.is_play(data):
                data["platform"] = data["platform"] or "Mobile"
    with db(write=True) as c:
        library.set_epic_platforms([(r["title"], r["data"]) for r, _ in rows if not r["confirmed"]], c)
        insert(c, "imports", {"id": import_id, "name": ", ".join(names)})
        for pos, (r, _) in enumerate(rows):
            data = r["data"]
            insert(c, "import_rows", {
                "id": str(uuid4()), "import_id": import_id, "pos": pos, "title": r["title"], "note": r["note"],
                "state": "confirmed" if r["confirmed"] else "pending",
                "metadata_id": data["metadata_id"] if r["confirmed"] else None, "data": data})
    library.start_matching(import_id)
    return {"id": import_id}


@app.get("/api/imports")
def imports():
    with db() as c:
        out = {i["id"]: dict(i) | {"counts": {}, "sources": []} for i in c.execute("SELECT * FROM imports ORDER BY created_at DESC")}
        for r in c.execute("SELECT import_id, state, count(*) AS n FROM import_rows GROUP BY 1, 2"):
            out[r["import_id"]]["counts"][r["state"]] = r["n"]
        # SQLite takes the title from the row that holds the maximum.
        for r in c.execute("SELECT import_id, json_extract(data,'$.store') AS store, json_extract(data,'$.account') AS account, "
                           "max(json_extract(data,'$.purchase_date')) AS latest_date, title AS latest_title "
                           "FROM import_rows WHERE store<>'' GROUP BY 1, 2, 3 ORDER BY count(*) DESC"):
            out[r["import_id"]]["sources"].append({k: r[k] for k in ("store", "account", "latest_date", "latest_title")})
        return list(out.values())


@app.get("/api/imports/{id}")
def get_import(id: str):
    with db() as c:
        imp = c.execute("SELECT * FROM imports WHERE id=?", (id,)).fetchone()
        found(imp)
        rows = [dict(r) for r in c.execute("SELECT * FROM import_rows WHERE import_id=? ORDER BY pos", (id,))]
        wanted = set()
        for r in rows:
            r["candidates"], r["data"] = json.loads(r["candidates"]), json.loads(r["data"])
            r["data"].pop("game", None)
            wanted |= {*r["candidates"], r["metadata_id"]}
        metas = {}
        for i in wanted:
            m = c.execute("SELECT json FROM metadata WHERE id=?", (i,)).fetchone()
            if m:
                m = json.loads(m["json"])
                metas[i] = {k: m[k] for k in ("title", "cover_url", "release_date")}
        return dict(imp) | {"rows": rows, "metadata": metas}


@app.patch("/api/import-rows/{id}", status_code=204)
def edit_row(id: str, body: RowPatch):
    changes = body.model_dump(exclude_unset=True, mode="json")
    own = changes.pop("ownership", None) or {}
    if "platform" in changes:
        own["platform"] = changes.pop("platform")
    if "kind" in changes:
        own["kind"] = changes.pop("kind")
    if "cover_url" in changes:
        own["cover_url"] = changes.pop("cover_url")
    if "website" in changes:
        own["website"] = changes.pop("website")
    with db(write=True) as c:
        row = c.execute("SELECT * FROM import_rows WHERE id=?", (id,)).fetchone()
        found(row)
        if row["state"] == "added":
            raise HTTPException(409, "This game is already in your library. Edit it there.")
        new_id = changes.get("metadata_id")
        if new_id:
            meta = c.execute("SELECT json FROM metadata WHERE id=?", (new_id,)).fetchone()
            found(meta)
            own = {"kind": json.loads(meta["json"]).get("kind", "game")} | own
            known = json.loads(row["candidates"])
            if new_id not in known:
                changes["candidates"] = [new_id, *known]
        data = json.loads(row["data"])
        if "metadata_id" in changes or "title" in changes:
            data.pop("game", None)  # the backup's own metadata no longer describes this row
            data.pop("website", None)
        if own.get("platform") and data.pop("ask_platform", None) == "only":
            changes = {"state": "confirmed", "note": ""} | changes
        changes["data"] = data | own
        update(c, "import_rows", id, changes)
        library.mark_duplicates(c, row["import_id"])


@app.post("/api/import-rows/{id}/cover", status_code=204)
def upload_row_cover(id: str, file: UploadFile):
    # shortcut: kept inside the row and sent with the whole import, give it an address when many rows get an upload
    picture = "data:image/jpeg;base64," + base64.b64encode(read_picture(file)).decode()
    with db(write=True) as c:
        row = c.execute("SELECT state, data FROM import_rows WHERE id=?", (id,)).fetchone()
        found(row)
        if row["state"] == "added":
            raise HTTPException(409, "This game is already in your library. Edit it there.")
        update(c, "import_rows", id, {"data": json.loads(row["data"]) | {"cover_url": picture}})


@app.post("/api/imports/{id}/retry", status_code=204)
def retry(id: str):
    with db(write=True) as c:
        library.look_again(c, id)
    library.start_matching(id)


@app.post("/api/imports/{id}/commit")
def commit(id: str):
    with db(write=True) as c:
        added = library.commit(c, id)
    library.sync()
    return {"added": added}


@app.delete("/api/imports/{id}", status_code=204)
def delete_import(id: str):
    with db(write=True) as c:
        found(c.execute("DELETE FROM imports WHERE id=?", (id,)).rowcount)


@app.get("/api/export.json")
def export_json():
    with db() as c:
        games = library.all_games(c)
        pictures = {r["game_id"]: r["jpeg"] for r in c.execute("SELECT * FROM covers")}
    for g in games:
        if g["id"] in pictures:
            g["cover_url"] = "data:image/jpeg;base64," + base64.b64encode(pictures[g["id"]]).decode()
    body = json.dumps({"games": games}, ensure_ascii=False, indent=2)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="trove-{date.today()}.json"'})


@app.get("/api/export.csv")
def export_csv():
    personal = ("status", "rating", "hours_played", "favorite", "notes")
    own = ("store", "account", "edition", "platform", "purchase_date", "purchase_price", "currency", "ownership_type", "source")
    meta = [f for f in GAME_FIELDS if f != "title"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["title", "kind", *own, *personal, *meta])
    with db() as c:
        for g in library.all_games(c):
            for o in g["ownerships"] or [{}]:
                w.writerow([g["title"], g["kind"], *(o.get(k) for k in own), *(g[k] for k in personal),
                            *(", ".join(g[k]) if isinstance(g[k], list) else g[k] for k in meta)])
    # The byte order mark makes Excel read the file as UTF-8.
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="trove-{date.today()}.csv"'})


app.mount("/", StaticFiles(directory=Path(__file__).parent.parent / "web" / "dist", html=True, check_dir=False))
