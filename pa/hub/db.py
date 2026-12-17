# coding: utf-8
"""SQLite : une connexion par appel (simple et sûr avec plusieurs threads)."""
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

PATH = os.path.join(config.DATA_DIR, "hub.sqlite")

USERS_DDL = """
CREATE TABLE {name} (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    email          TEXT UNIQUE,
    pseudo         TEXT NOT NULL,
    pseudo_key     TEXT NOT NULL UNIQUE,
    password_hash  TEXT,
    role           TEXT NOT NULL DEFAULT 'user'
                   CHECK (role IN ('guest','user','vip','moderator','admin','owner')),
    banned         INTEGER NOT NULL DEFAULT 0,
    ban_reason     TEXT NOT NULL DEFAULT '',
    banned_at      REAL,
    ban_until      REAL,
    lang           TEXT,
    theme          TEXT,
    fx             TEXT,
    bio            TEXT NOT NULL DEFAULT '',
    profile_public INTEGER NOT NULL DEFAULT 0,
    avatar_v       INTEGER NOT NULL DEFAULT 0,
    terms_version  TEXT,
    terms_at       REAL,
    session_version INTEGER NOT NULL DEFAULT 0,
    created_at     REAL NOT NULL,
    last_seen      REAL NOT NULL
)
"""

SCHEMA = USERS_DDL.format(name="IF NOT EXISTS users") + ";" + """
CREATE TABLE IF NOT EXISTS codes (
    email      TEXT NOT NULL,
    purpose    TEXT NOT NULL,
    code_hash  TEXT NOT NULL,
    expires_at REAL NOT NULL,
    sent_at    REAL NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0,
    payload    TEXT,
    PRIMARY KEY (email, purpose)
);
CREATE TABLE IF NOT EXISTS throttle (
    key      TEXT PRIMARY KEY,
    count    INTEGER NOT NULL,
    reset_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS exchange_codes (
    code_hash  TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at REAL NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS access_tokens (
    token_hash      TEXT PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_version INTEGER NOT NULL,
    created_at      REAL NOT NULL,
    last_seen       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS access_tokens_user ON access_tokens(user_id);
CREATE TABLE IF NOT EXISTS banned_emails (
    email     TEXT PRIMARY KEY,
    reason    TEXT NOT NULL DEFAULT '',
    banned_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ban_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    pseudo     TEXT NOT NULL,
    reason     TEXT NOT NULL DEFAULT '',
    comment    TEXT NOT NULL DEFAULT '',
    until      REAL,
    by_id      INTEGER,
    by_pseudo  TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    ended_at   REAL,
    end_kind   TEXT,
    ended_by   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ban_log_user ON ban_log(user_id, ended_at);
CREATE INDEX IF NOT EXISTS ban_log_date ON ban_log(created_at);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_lock = threading.Lock()
_ready = False


class _Result:
    __slots__ = ("lastrowid", "rowcount")

    def __init__(self, cur):
        self.lastrowid = cur.lastrowid
        self.rowcount = cur.rowcount



def _backup_before_migration():
    folder = os.path.join(config.DATA_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, time.strftime("hub-avant-owner-%Y%m%d-%H%M%S.sqlite"))
    src, dst = sqlite3.connect(PATH, timeout=30), sqlite3.connect(dest)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()


def _migrate_owner():
    """Rôle « owner » : l'ancienne contrainte CHECK de users ne le connaît pas et SQLite ne sait pas la modifier.
    On recrée la table (procédure officielle : nouvelle table, copie, suppression de l'ancienne, renommage) dans une
    seule transaction, après une sauvegarde de la base. Un échec annule tout et empêche le démarrage : la base reste
    intacte. Ne fait rien si la table est déjà à jour. Garantit aussi qu'il n'y a qu'un seul propriétaire."""
    con = sqlite3.connect(PATH, timeout=30, isolation_level=None)
    try:
        def table_sql():
            row = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
            return (row[0] or "") if row else ""

        if "'owner'" not in table_sql():
            _backup_before_migration()
            con.execute("PRAGMA foreign_keys=OFF")           # ne peut pas se changer dans une transaction
            con.execute("BEGIN IMMEDIATE")
            try:
                if "'owner'" not in table_sql():             # un autre processus a pu migrer entre-temps
                    old = [r[1] for r in con.execute("PRAGMA table_info(users)")]
                    con.execute(USERS_DDL.format(name="users_new"))
                    new = [r[1] for r in con.execute("PRAGMA table_info(users_new)")]
                    cols = ", ".join(c for c in new if c in old)
                    con.execute(f"INSERT INTO users_new({cols}) SELECT {cols} FROM users")
                    con.execute("DROP TABLE users")
                    con.execute("ALTER TABLE users_new RENAME TO users")
                    if con.execute("PRAGMA foreign_key_check").fetchall():
                        raise RuntimeError("migration owner : références cassées, annulée")
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_owner ON users(role) WHERE role='owner'")
    finally:
        con.close()


def _migrate_ban():
    """Bannissement temporaire : ajoute la colonne « ban_until » aux bases créées avant. Sans effet si elle existe."""
    con = sqlite3.connect(PATH, timeout=30)
    try:
        if "ban_until" not in [r[1] for r in con.execute("PRAGMA table_info(users)")]:
            con.execute("ALTER TABLE users ADD COLUMN ban_until REAL")
        # les bannissements déjà en cours (avant l'historique) y entrent une fois, sans auteur connu
        con.execute("INSERT INTO ban_log(user_id,pseudo,reason,until,by_pseudo,created_at) "
                    "SELECT id,pseudo,ban_reason,ban_until,'',COALESCE(banned_at,created_at) FROM users u WHERE banned=1 "
                    "AND NOT EXISTS (SELECT 1 FROM ban_log b WHERE b.user_id=u.id AND b.ended_at IS NULL)")
        con.commit()
    finally:
        con.close()


def _migrate_fx():
    """Animations de fond : ajoute la colonne « fx » (auto | on | off, NULL = jamais réglé) aux bases créées avant."""
    con = sqlite3.connect(PATH, timeout=30)
    try:
        if "fx" not in [r[1] for r in con.execute("PRAGMA table_info(users)")]:
            con.execute("ALTER TABLE users ADD COLUMN fx TEXT")
        con.commit()
    finally:
        con.close()


def _migrate_profile():
    """Profils : description, profil public (0 = privé, par défaut) et version de la photo (0 = aucune) aux bases créées avant."""
    con = sqlite3.connect(PATH, timeout=30)
    try:
        have = [r[1] for r in con.execute("PRAGMA table_info(users)")]
        for col, ddl in (("bio", "TEXT NOT NULL DEFAULT ''"), ("profile_public", "INTEGER NOT NULL DEFAULT 0"),
                         ("avatar_v", "INTEGER NOT NULL DEFAULT 0")):
            if col not in have:
                con.execute("ALTER TABLE users ADD COLUMN %s %s" % (col, ddl))
        con.commit()
    finally:
        con.close()


def connect():
    global _ready
    if not _ready:
        with _lock:
            if not _ready:
                os.makedirs(config.DATA_DIR, exist_ok=True)
                c = sqlite3.connect(PATH, timeout=10)
                c.executescript(SCHEMA)
                c.commit()
                c.close()
                _migrate_owner()
                _migrate_ban()
                _migrate_fx()
                _migrate_profile()
                _ready = True
    con = sqlite3.connect(PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def one(sql, args=()):
    con = connect()
    try:
        return con.execute(sql, args).fetchone()
    finally:
        con.close()


def many(sql, args=()):
    con = connect()
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def run(sql, args=()):
    con = connect()
    try:
        cur = con.execute(sql, args)
        con.commit()
        return _Result(cur)
    finally:
        con.close()


@contextmanager
def tx():
    con = connect()
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def kv_get(key, default=None):
    row = one("SELECT value FROM kv WHERE key=?", (key,))
    return row["value"] if row else default


def kv_set(key, value):
    run("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)))
