import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

# Railway sets this variable to where the permanent disk is attached.
PATH = Path(os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or Path(__file__).parent.parent / "data") / "library.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, metadata_id TEXT UNIQUE,
  cover_url TEXT, background_url TEXT, description TEXT, release_date TEXT, website TEXT,
  developers TEXT NOT NULL DEFAULT '[]', publishers TEXT NOT NULL DEFAULT '[]',
  genres TEXT NOT NULL DEFAULT '[]', platforms TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'owned', rating INTEGER, hours_played REAL NOT NULL DEFAULT 0,
  favorite INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ')));
CREATE TABLE IF NOT EXISTS ownerships (
  id TEXT PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  store TEXT NOT NULL DEFAULT '', account TEXT NOT NULL DEFAULT '', edition TEXT NOT NULL DEFAULT '', platform TEXT NOT NULL DEFAULT '',
  purchase_date TEXT, purchase_price REAL, currency TEXT,
  ownership_type TEXT NOT NULL DEFAULT 'purchased', source TEXT NOT NULL DEFAULT 'manual');
CREATE INDEX IF NOT EXISTS ownerships_game ON ownerships(game_id);
CREATE TABLE IF NOT EXISTS imports (
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ')));
CREATE TABLE IF NOT EXISTS import_rows (
  id TEXT PRIMARY KEY, import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL, title TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
  metadata_id TEXT, candidates TEXT NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '',
  keep_duplicate INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS import_rows_import ON import_rows(import_id, pos);
CREATE TABLE IF NOT EXISTS covers (game_id TEXT PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE, jpeg BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS metadata (id TEXT PRIMARY KEY, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (hash BLOB PRIMARY KEY, created_at TEXT NOT NULL);
"""


def init():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(PATH)
    c.execute("PRAGMA journal_mode=WAL")
    if "account" in [col[1] for col in c.execute("PRAGMA table_info(sessions)")]:
        c.executescript("DROP TABLE sessions; DROP TABLE accounts;")  # from when each person signed up
    c.executescript(SCHEMA)
    if "account" not in [col[1] for col in c.execute("PRAGMA table_info(ownerships)")]:
        c.execute("ALTER TABLE ownerships ADD COLUMN account TEXT NOT NULL DEFAULT ''")
    if "added_at" not in [col[1] for col in c.execute("PRAGMA table_info(ownerships)")]:
        c.execute("ALTER TABLE ownerships ADD COLUMN added_at TEXT")
        c.execute("UPDATE ownerships SET added_at=(SELECT added_at FROM games WHERE id=game_id)")
    if "kind" not in [col[1] for col in c.execute("PRAGMA table_info(games)")]:
        c.execute("ALTER TABLE games ADD COLUMN kind TEXT NOT NULL DEFAULT 'game'")
    if "art_checked" not in [col[1] for col in c.execute("PRAGMA table_info(games)")]:
        c.execute("ALTER TABLE games ADD COLUMN art_checked INTEGER NOT NULL DEFAULT 0")
    c.execute("UPDATE import_rows SET data=json_set(data,'$.account','') WHERE json_extract(data,'$.account') IS NULL")
    c.commit()
    c.close()


@contextmanager
def db(write=False):
    c = sqlite3.connect(PATH, isolation_level=None, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield c
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def backup(reason="remove-all"):
    """Saves a copy of the whole database beside it and returns the file name."""
    path = PATH.with_name(f"library-before-{reason}-{datetime.now():%Y-%m-%d-%H%M%S-%f}.db")
    c = sqlite3.connect(PATH)
    try:
        c.execute("VACUUM INTO ?", (str(path),))
    finally:
        c.close()
    return path.name


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def insert(c, table, row):
    values = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in row.values()]
    c.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", values)


def update(c, table, id, row):
    """Returns False when the row does not exist. Column names must come from code, never from a request."""
    if not row:
        return c.execute(f"SELECT 1 FROM {table} WHERE id=?", (id,)).fetchone() is not None
    values = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in row.values()]
    sets = ",".join(f"{k}=?" for k in row)
    return c.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*values, id)).rowcount > 0
