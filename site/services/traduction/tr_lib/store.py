# coding: utf-8
"""Stockage du service de traduction : SQLite (drapeaux « traducteur » et propositions de correction à valider)."""
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from core import config

MAX_TEXT = 2000
SCHEMA = """
CREATE TABLE IF NOT EXISTS flags(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, pseudo TEXT NOT NULL,
  lang TEXT NOT NULL, expires REAL, granted_by TEXT NOT NULL, created REAL NOT NULL, UNIQUE(user_id, lang));
CREATE TABLE IF NOT EXISTS proposals(id INTEGER PRIMARY KEY AUTOINCREMENT, tree TEXT NOT NULL, lang TEXT NOT NULL,
  file TEXT NOT NULL, key TEXT NOT NULL, text TEXT NOT NULL, old_text TEXT NOT NULL, src_hash TEXT NOT NULL,
  user_id INTEGER NOT NULL, pseudo TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created REAL NOT NULL,
  decided_by TEXT, decided REAL);
CREATE INDEX IF NOT EXISTS proposals_status ON proposals(status, lang);
"""


class TrError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


_lock = threading.RLock()
_db = None


def _conn():
    global _db
    if _db is None:
        folder = os.path.join(config.DATA_DIR, "traduction")
        os.makedirs(folder, exist_ok=True)
        _db = sqlite3.connect(os.path.join(folder, "traduction.db"), check_same_thread=False)
        _db.row_factory = sqlite3.Row
        _db.executescript(SCHEMA)
    return _db


@contextmanager
def tx():
    with _lock:
        c = _conn()
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


# ── drapeaux ────────────────────────────────────────────────────────────

def grant(c, user_id, pseudo, lang, expires, by):
    c.execute("INSERT INTO flags(user_id, pseudo, lang, expires, granted_by, created) VALUES(?,?,?,?,?,?) "
              "ON CONFLICT(user_id, lang) DO UPDATE SET expires=excluded.expires, pseudo=excluded.pseudo, granted_by=excluded.granted_by",
              (user_id, pseudo, lang, expires, by, time.time()))


def active_flags(c, user_id=None, now=None):
    now = now or time.time()
    sql, args = "SELECT * FROM flags WHERE (expires IS NULL OR expires > ?)", [now]
    if user_id is not None:
        sql, args = sql + " AND user_id = ?", args + [user_id]
    return _rows(c.execute(sql + " ORDER BY pseudo COLLATE NOCASE, lang", args))


def revoke(c, flag_id, only_user=None):
    sql, args = "DELETE FROM flags WHERE id = ?", [flag_id]
    if only_user is not None:
        sql, args = sql + " AND user_id = ?", args + [only_user]
    if c.execute(sql, args).rowcount != 1:
        raise TrError("not_found", 404)


def purge_expired(c):
    c.execute("DELETE FROM flags WHERE expires IS NOT NULL AND expires <= ?", (time.time(),))


# ── propositions ────────────────────────────────────────────────────────

def propose(c, tree, lang, file, key, text, old_text, src_hash, user_id, pseudo):
    c.execute("DELETE FROM proposals WHERE status='pending' AND tree=? AND lang=? AND file=? AND key=? AND user_id=?",
              (tree, lang, file, key, user_id))
    c.execute("INSERT INTO proposals(tree, lang, file, key, text, old_text, src_hash, user_id, pseudo, created) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (tree, lang, file, key, text, old_text, src_hash, user_id, pseudo, time.time()))


def pending(c, lang=None, tree=None, file=None):
    sql, args = "SELECT * FROM proposals WHERE status='pending'", []
    for col, val in (("lang", lang), ("tree", tree), ("file", file)):
        if val:
            sql, args = sql + f" AND {col} = ?", args + [val]
    return _rows(c.execute(sql + " ORDER BY created", args))


def pending_count(c):
    return c.execute("SELECT COUNT(*) FROM proposals WHERE status='pending'").fetchone()[0]


def get_pending(c, pid):
    r = c.execute("SELECT * FROM proposals WHERE id=? AND status='pending'", (pid,)).fetchone()
    if r is None:
        raise TrError("not_found", 404)
    return dict(r)


def decide(c, pid, status, by):
    c.execute("UPDATE proposals SET status=?, decided_by=?, decided=? WHERE id=? AND status='pending'", (status, by, time.time(), pid))
