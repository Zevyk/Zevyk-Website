# coding: utf-8
"""Stockage des annonces, sondages et questions de la communauté (page d'accueil) : SQLite.

Une publication a un type (announcement, poll, question), un auteur (admin ou owner), une date de fin obligatoire (expires)
et peut être retirée à la main (removed). Elle est « active » tant qu'elle n'est pas retirée et pas expirée.
Un sondage : 2 à 8 options, un seul vote par compte (définitif). Une question : une seule réponse par compte ;
les réponses ne sont lues que par le staff (voir app.py), jamais renvoyées aux autres membres."""
import os
import re
import sqlite3
import time
from contextlib import contextmanager

KINDS = ("announcement", "poll", "question")
MAX_TITLE, MAX_BODY, MAX_OPTION, MAX_ANSWER = 120, 1000, 80, 500
MIN_OPTIONS, MAX_OPTIONS = 2, 8
MAX_ACTIVE = 6                          # publications actives en même temps (l'accueil reste lisible)
DAYS = (1, 3, 7, 30)                    # durées proposées ; une date précise est aussi acceptée
MIN_UNTIL, MAX_UNTIL = 300, 365 * 86400
ENDED_LIMIT = 10                        # publications terminées montrées au staff
DAY = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '', author INTEGER NOT NULL, author_pseudo TEXT NOT NULL, created REAL NOT NULL,
  expires REAL NOT NULL, removed REAL);
CREATE INDEX IF NOT EXISTS posts_active ON posts(removed, expires);
CREATE TABLE IF NOT EXISTS options(id INTEGER PRIMARY KEY AUTOINCREMENT, post INTEGER NOT NULL, pos INTEGER NOT NULL, label TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS options_post ON options(post, pos);
CREATE TABLE IF NOT EXISTS votes(post INTEGER NOT NULL, user INTEGER NOT NULL, option INTEGER NOT NULL, created REAL NOT NULL,
  PRIMARY KEY(post, user));
CREATE INDEX IF NOT EXISTS votes_option ON votes(option);
CREATE TABLE IF NOT EXISTS answers(id INTEGER PRIMARY KEY AUTOINCREMENT, post INTEGER NOT NULL, author INTEGER NOT NULL,
  pseudo TEXT NOT NULL, body TEXT NOT NULL, created REAL NOT NULL, UNIQUE(post, author));
"""
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class AnnounceError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def clean_text(value, limit, one_line=False, required=True):
    text = _CTRL.sub("", str(value or "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    if one_line:
        text = " ".join(text.split())
    if (required and not text) or len(text) > limit:
        raise AnnounceError("too_long" if len(text) > limit else "empty")
    return text


def expiry(days, until, now):
    """Date de fin : soit « until » (horodatage, entre 5 minutes et 1 an), soit « days » parmi DAYS."""
    if until not in (None, "", 0, False):
        try:
            end = float(until)
        except (TypeError, ValueError):
            raise AnnounceError("bad_expiry")
        if not (now + MIN_UNTIL <= end <= now + MAX_UNTIL):
            raise AnnounceError("bad_expiry")
        return end
    try:
        n = int(days)
    except (TypeError, ValueError):
        raise AnnounceError("bad_expiry")
    if n not in DAYS:
        raise AnnounceError("bad_expiry")
    return now + n * DAY


class Store:
    def __init__(self, path):
        os.makedirs(path, exist_ok=True)
        self.db = os.path.join(path, "announce.db")
        with self.tx() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")           # comme le support : les écritures sur clé USB sont lentes
            yield c
            c.commit()
        finally:
            c.close()

    # ── Lecture ─────────────────────────────────────────────────────────
    def post(self, c, pid):
        r = c.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        if r is None:
            raise AnnounceError("not_found", 404)
        return r

    def active_count(self, c, now):
        return c.execute("SELECT COUNT(*) FROM posts WHERE removed IS NULL AND expires>?", (now,)).fetchone()[0]

    def _view(self, c, r, uid, staff, now):
        state = "removed" if r["removed"] is not None else ("expired" if r["expires"] <= now else "active")
        d = {"id": r["id"], "kind": r["kind"], "title": r["title"], "body": r["body"], "author": r["author_pseudo"],
             "created": r["created"], "expires": r["expires"], "state": state,
             "ended_at": r["removed"] if state == "removed" else (r["expires"] if state == "expired" else None)}
        if r["kind"] == "poll":
            opts = [dict(id=o["id"], label=o["label"], votes=o["n"]) for o in c.execute(
                "SELECT o.id, o.label, (SELECT COUNT(*) FROM votes v WHERE v.option=o.id) AS n FROM options o "
                "WHERE o.post=? ORDER BY o.pos", (r["id"],))]
            mine = c.execute("SELECT option FROM votes WHERE post=? AND user=?", (r["id"], uid)).fetchone()
            d.update(options=opts, total=sum(o["votes"] for o in opts), mine=mine[0] if mine else None)
        elif r["kind"] == "question":
            d["answered"] = c.execute("SELECT 1 FROM answers WHERE post=? AND author=?", (r["id"], uid)).fetchone() is not None
            if staff:                                         # le nombre de réponses n'est connu que du staff
                d["answers"] = c.execute("SELECT COUNT(*) FROM answers WHERE post=?", (r["id"],)).fetchone()[0]
        return d

    def feed(self, c, uid, now, staff):
        rows = c.execute("SELECT * FROM posts WHERE removed IS NULL AND expires>? ORDER BY created DESC", (now,)).fetchall()
        out = {"items": [self._view(c, r, uid, staff, now) for r in rows], "ended": []}
        if staff:
            ended = c.execute("SELECT * FROM posts WHERE removed IS NOT NULL OR expires<=? "
                              "ORDER BY COALESCE(removed, expires) DESC LIMIT ?", (now, ENDED_LIMIT)).fetchall()
            out["ended"] = [self._view(c, r, uid, staff, now) for r in ended]
        return out

    def answers(self, c, pid):
        self.post(c, pid)
        return [dict(r) for r in c.execute("SELECT id, pseudo, body, created FROM answers WHERE post=? ORDER BY id", (pid,))]

    # ── Écriture ────────────────────────────────────────────────────────
    def create(self, c, kind, title, body, options, end, author, pseudo, now):
        if kind not in KINDS:
            raise AnnounceError("bad_kind")
        title = clean_text(title, MAX_TITLE, one_line=True)
        body = clean_text(body, MAX_BODY, required=False)
        labels = []
        if kind == "poll":
            raw = [str(o).strip() for o in (options if isinstance(options, list) else []) if str(o or "").strip()]
            labels = [clean_text(o, MAX_OPTION, one_line=True) for o in raw]
            if not (MIN_OPTIONS <= len(labels) <= MAX_OPTIONS) or len({x.lower() for x in labels}) != len(labels):
                raise AnnounceError("bad_options")
        if self.active_count(c, now) >= MAX_ACTIVE:
            raise AnnounceError("too_many")
        cur = c.execute("INSERT INTO posts(kind, title, body, author, author_pseudo, created, expires) VALUES(?,?,?,?,?,?,?)",
                        (kind, title, body, author, pseudo, now, end))
        for i, label in enumerate(labels):
            c.execute("INSERT INTO options(post, pos, label) VALUES(?,?,?)", (cur.lastrowid, i, label))
        return cur.lastrowid

    def remove(self, c, pid, now):
        r = self.post(c, pid)
        if r["removed"] is not None or r["expires"] <= now:
            raise AnnounceError("closed")
        c.execute("UPDATE posts SET removed=? WHERE id=?", (now, pid))

    def delete(self, c, pid, now):
        """Supprime pour de bon une publication terminée (retirée ou expirée) avec ses options, votes et réponses."""
        r = self.post(c, pid)
        if r["removed"] is None and r["expires"] > now:
            raise AnnounceError("still_active", 409)
        for table in ("votes", "answers", "options"):
            c.execute("DELETE FROM %s WHERE post=?" % table, (pid,))
        c.execute("DELETE FROM posts WHERE id=?", (pid,))

    def _open(self, c, pid, kind, now):
        r = self.post(c, pid)
        if r["kind"] != kind or r["removed"] is not None or r["expires"] <= now:
            raise AnnounceError("closed", 409)
        return r

    def vote(self, c, pid, uid, option, now):
        self._open(c, pid, "poll", now)
        if c.execute("SELECT 1 FROM options WHERE id=? AND post=?", (option, pid)).fetchone() is None:
            raise AnnounceError("bad_option")
        try:
            c.execute("INSERT INTO votes(post, user, option, created) VALUES(?,?,?,?)", (pid, uid, option, now))
        except sqlite3.IntegrityError:
            raise AnnounceError("already_voted", 409)

    def answer(self, c, pid, uid, pseudo, body, now):
        self._open(c, pid, "question", now)
        body = clean_text(body, MAX_ANSWER)
        try:
            c.execute("INSERT INTO answers(post, author, pseudo, body, created) VALUES(?,?,?,?,?)", (pid, uid, pseudo, body, now))
        except sqlite3.IntegrityError:
            raise AnnounceError("already_answered", 409)

    def delete_answer(self, c, aid):
        if c.execute("DELETE FROM answers WHERE id=?", (aid,)).rowcount != 1:
            raise AnnounceError("not_found", 404)
