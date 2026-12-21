# coding: utf-8
"""Stockage de la messagerie (SQLite) et règles d'accès.

Salons : public (le général), pgroup (groupe public), group (groupe privé), dm (deux personnes).
Les salons « group » et « dm » ne sont lisibles que par leurs membres et par le propriétaire du site.
Chaque salon a un compteur « rev » : tout message créé, modifié ou supprimé prend la valeur suivante,
ce qui permet à l'interrogation régulière de ne renvoyer que ce qui a changé."""
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager

MAX_MESSAGES = 500          # messages gardés par salon
MAX_BODY = 1000
MAX_NAME = 40
MAX_GROUPS = 10             # groupes possédés par compte
MAX_MEMBERS = 100
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
  code TEXT UNIQUE, dm TEXT UNIQUE, rev INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS members(room INTEGER NOT NULL, user INTEGER NOT NULL, role TEXT NOT NULL DEFAULT 'member', PRIMARY KEY(room, user));
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, room INTEGER NOT NULL, user INTEGER NOT NULL, pseudo TEXT NOT NULL,
  body TEXT NOT NULL, created REAL NOT NULL, edited INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0, rev INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS messages_room ON messages(room, id);
CREATE TABLE IF NOT EXISTS reads(room INTEGER NOT NULL, user INTEGER NOT NULL, last INTEGER NOT NULL, PRIMARY KEY(room, user));
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, pseudo TEXT NOT NULL, seen REAL NOT NULL);
"""


class MsgError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def clean(value, limit, one_line=False):
    text = _CTRL.sub("", str(value or "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    if one_line:
        text = " ".join(text.split())
    if not text:
        raise MsgError("empty")
    if len(text) > limit:
        raise MsgError("too_long")
    return text


class Store:
    def __init__(self, folder):
        os.makedirs(folder, exist_ok=True)
        self.db = os.path.join(folder, "messagerie.db")
        with self.tx() as c:
            c.executescript(SCHEMA)
            if not c.execute("SELECT 1 FROM rooms WHERE kind='public'").fetchone():
                c.execute("INSERT INTO rooms(kind) VALUES('public')")

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    # ── accès ──
    def _access(self, c, u, rid):
        room = c.execute("SELECT * FROM rooms WHERE id=?", (rid,)).fetchone()
        if not room:
            raise MsgError("not_found", 404)
        m = c.execute("SELECT role FROM members WHERE room=? AND user=?", (rid, u.id)).fetchone()
        member = m["role"] if m and not u.is_guest else ""
        kind, account = room["kind"], not u.is_guest
        read = kind == "public" or (account and (kind == "pgroup" or bool(member) or u.role == "owner"))
        if not read:
            raise MsgError("not_found", 404)          # ne pas révéler qu'un salon privé existe
        write = account and (kind == "public" or bool(member))
        moderate = ((kind in ("public", "pgroup") and u.at_least("moderator")) or member in ("owner", "sub")
                    or (kind != "dm" and u.role == "owner"))
        return room, {"write": write, "moderate": moderate, "member": member, "boss": member == "owner" or u.role == "owner"}

    def touch(self, u):
        if u.is_guest:
            return
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO users(id, pseudo, seen) VALUES(?,?,?)", (u.id, u.pseudo, time.time()))

    def _find_user(self, c, pseudo):
        row = c.execute("SELECT * FROM users WHERE pseudo=? COLLATE NOCASE ORDER BY seen DESC", (str(pseudo or "").strip(),)).fetchone()
        if not row:
            raise MsgError("unknown_user", 404)
        return row

    # ── lecture ──
    def rooms(self, u):
        with self.tx() as c:
            mine = {r["room"] for r in c.execute("SELECT room FROM members WHERE user=?", (u.id,))} if not u.is_guest else set()
            out = []
            for r in c.execute("SELECT * FROM rooms ORDER BY id").fetchall():
                kind, joined = r["kind"], r["id"] in mine
                watch = kind in ("group", "dm") and not joined and u.role == "owner"
                if not (kind == "public" or (kind == "pgroup" and not u.is_guest) or joined or watch):
                    continue
                name = r["name"]
                if kind == "dm":
                    others = [x["pseudo"] for x in c.execute(
                        "SELECT u.pseudo FROM members m JOIN users u ON u.id=m.user WHERE m.room=? AND m.user!=?", (r["id"], u.id))]
                    name = " / ".join(others) or "?"
                unread = 0
                if not u.is_guest and (kind == "public" or joined):
                    unread = c.execute("SELECT COUNT(*) FROM messages WHERE room=? AND user!=? AND deleted=0 AND id>"
                                       "COALESCE((SELECT last FROM reads WHERE room=? AND user=?),0)",
                                       (r["id"], u.id, r["id"], u.id)).fetchone()[0]
                out.append({"id": r["id"], "kind": "watch" if watch else kind, "name": name, "unread": unread})
            return out

    def open(self, u, rid, after):
        with self.tx() as c:
            room, right = self._access(c, u, rid)
            rows = c.execute("SELECT * FROM messages WHERE room=? AND rev>? ORDER BY id", (rid, after)).fetchall()
            first = c.execute("SELECT MIN(id) FROM messages WHERE room=?", (rid,)).fetchone()[0] or 0
            if not u.is_guest:
                last = c.execute("SELECT COALESCE(MAX(id),0) FROM messages WHERE room=?", (rid,)).fetchone()[0]
                c.execute("INSERT OR REPLACE INTO reads(room,user,last) VALUES(?,?,?)", (rid, u.id, last))
            members = []
            if room["kind"] in ("group", "pgroup"):
                members = [dict(x) for x in c.execute(
                    "SELECT m.user AS id, COALESCE(u.pseudo,'?') AS pseudo, m.role FROM members m LEFT JOIN users u ON u.id=m.user "
                    "WHERE m.room=? ORDER BY m.role!='owner', m.role!='sub', u.pseudo", (rid,))]
            return {"id": rid, "kind": room["kind"], "rev": room["rev"], "first": first, "members": members,
                    "code": room["code"] if right["member"] in ("owner", "sub") else None, **right,
                    "messages": [{"id": m["id"], "pseudo": m["pseudo"], "mine": m["user"] == u.id and not u.is_guest,
                                  "body": "" if m["deleted"] else m["body"], "created": m["created"],
                                  "edited": bool(m["edited"]), "deleted": bool(m["deleted"])} for m in rows]}

    # ── messages ──
    def _bump(self, c, rid):
        c.execute("UPDATE rooms SET rev=rev+1 WHERE id=?", (rid,))
        return c.execute("SELECT rev FROM rooms WHERE id=?", (rid,)).fetchone()[0]

    def send(self, u, rid, body):
        body = clean(body, MAX_BODY)
        with self.tx() as c:
            if not self._access(c, u, rid)[1]["write"]:
                raise MsgError("forbidden", 403)
            c.execute("INSERT INTO messages(room,user,pseudo,body,created,rev) VALUES(?,?,?,?,?,?)",
                      (rid, u.id, u.pseudo, body, time.time(), self._bump(c, rid)))
            c.execute("DELETE FROM messages WHERE room=? AND id NOT IN (SELECT id FROM messages WHERE room=? ORDER BY id DESC LIMIT ?)",
                      (rid, rid, MAX_MESSAGES))

    def change(self, u, mid, body=None):
        """body=None : suppression."""
        with self.tx() as c:
            m = c.execute("SELECT * FROM messages WHERE id=? AND deleted=0", (mid,)).fetchone()
            if not m:
                raise MsgError("not_found", 404)
            right = self._access(c, u, m["room"])[1]
            own = m["user"] == u.id and right["write"]
            if not (own or (body is None and right["moderate"])):
                raise MsgError("forbidden", 403)
            if body is None:
                c.execute("UPDATE messages SET deleted=1, body='', rev=? WHERE id=?", (self._bump(c, m["room"]), mid))
            else:
                c.execute("UPDATE messages SET body=?, edited=1, rev=? WHERE id=?", (clean(body, MAX_BODY), self._bump(c, m["room"]), mid))

    # ── salons ──
    def create_group(self, u, name, public):
        name = clean(name, MAX_NAME, True)
        with self.tx() as c:
            if c.execute("SELECT COUNT(*) FROM members WHERE user=? AND role='owner'", (u.id,)).fetchone()[0] >= MAX_GROUPS:
                raise MsgError("too_many")
            rid = c.execute("INSERT INTO rooms(kind,name,code) VALUES(?,?,?)",
                            ("pgroup" if public else "group", name, secrets.token_hex(5))).lastrowid
            c.execute("INSERT INTO members(room,user,role) VALUES(?,?,'owner')", (rid, u.id))
            return rid

    def _add(self, c, rid, uid):
        if c.execute("SELECT COUNT(*) FROM members WHERE room=?", (rid,)).fetchone()[0] >= MAX_MEMBERS:
            raise MsgError("full")
        c.execute("INSERT OR IGNORE INTO members(room,user) VALUES(?,?)", (rid, uid))

    def join_code(self, u, code):
        with self.tx() as c:
            r = c.execute("SELECT id FROM rooms WHERE code=?", (str(code or "").strip().lower(),)).fetchone()
            if not r:
                raise MsgError("bad_code", 404)
            self._add(c, r["id"], u.id)
            return r["id"]

    def direct(self, u, pseudo):
        with self.tx() as c:
            other = self._find_user(c, pseudo)
            if other["id"] == u.id:
                raise MsgError("self")
            key = "%d:%d" % tuple(sorted((u.id, other["id"])))
            row = c.execute("SELECT id FROM rooms WHERE dm=?", (key,)).fetchone()
            if row:
                return row["id"]
            rid = c.execute("INSERT INTO rooms(kind,dm) VALUES('dm',?)", (key,)).lastrowid
            c.executemany("INSERT INTO members(room,user) VALUES(?,?)", [(rid, u.id), (rid, other["id"])])
            return rid

    def group_action(self, u, rid, action, target=None):
        with self.tx() as c:
            room, right = self._access(c, u, rid)
            if room["kind"] not in ("group", "pgroup"):
                raise MsgError("forbidden", 403)
            role = right["member"]
            boss = role == "owner" or u.role == "owner"
            staff = boss or role == "sub"
            if action == "join" and room["kind"] == "pgroup":
                self._add(c, rid, u.id)
            elif action == "leave" and role and role != "owner":
                c.execute("DELETE FROM members WHERE room=? AND user=?", (rid, u.id))
            elif action == "invite" and staff:
                self._add(c, rid, self._find_user(c, target)["id"])
            elif action == "new_code" and staff:
                c.execute("UPDATE rooms SET code=? WHERE id=?", (secrets.token_hex(5), rid))
            elif action == "delete" and boss:
                for table, col in (("messages", "room"), ("members", "room"), ("reads", "room"), ("rooms", "id")):
                    c.execute(f"DELETE FROM {table} WHERE {col}=?", (rid,))
            elif action in ("kick", "promote", "demote"):
                t = c.execute("SELECT role FROM members WHERE room=? AND user=?", (rid, target)).fetchone()
                allowed = t and t["role"] != "owner" and (boss or (action == "kick" and role == "sub" and t["role"] == "member"))
                if not allowed:
                    raise MsgError("forbidden", 403)
                if action == "kick":
                    c.execute("DELETE FROM members WHERE room=? AND user=?", (rid, target))
                else:
                    c.execute("UPDATE members SET role=? WHERE room=? AND user=?", ("sub" if action == "promote" else "member", rid, target))
            else:
                raise MsgError("forbidden", 403)
