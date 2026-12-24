# coding: utf-8
"""Stockage de la messagerie (SQLite) et règles d'accès.

Salons : public (le général), pgroup (groupe public), group (groupe privé), dm (deux personnes).
Les salons « group » et « dm » ne sont lisibles que par leurs membres (un signalement en transmet un extrait).
Un message supprimé est gardé (deleted : 1 = auteur, 2 = équipe) ; son contenu n'est rendu qu'au staff, en mode staff,
dans le public et les groupes publics. deleted = 3 : effacé définitivement.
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
CREATE TABLE IF NOT EXISTS history(message INTEGER NOT NULL, body TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS history_message ON history(message);
CREATE TABLE IF NOT EXISTS reads(room INTEGER NOT NULL, user INTEGER NOT NULL, last INTEGER NOT NULL, PRIMARY KEY(room, user));
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, pseudo TEXT NOT NULL, seen REAL NOT NULL, avatar INTEGER);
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
            for table, col, ddl in (("users", "avatar", "INTEGER"), ("users", "role", "TEXT"), ("messages", "reply", "INTEGER")):
                if col not in [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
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
        read = kind == "public" or (account and (kind == "pgroup" or bool(member)))
        if not read:
            raise MsgError("not_found", 404)          # ne pas révéler qu'un salon privé existe
        write = account and (kind == "public" or bool(member))
        moderate = ((kind in ("public", "pgroup") and u.at_least("moderator")) or member in ("owner", "sub")
)
        return room, {"write": write, "moderate": moderate, "member": member, "boss": member == "owner" or (kind == "pgroup" and u.role == "owner"),
                      "can_staff": kind in ("public", "pgroup") and u.at_least("moderator")}

    def touch(self, u):
        if u.is_guest:
            return
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO users(id, pseudo, seen, avatar, role) VALUES(?,?,?,?,?)",
                      (u.id, u.pseudo, time.time(), u.avatar, u.role))

    def _find_user(self, c, uid):
        """Toujours par identifiant : un pseudo peut changer."""
        row = c.execute("SELECT * FROM users WHERE id=?", (int(uid or 0),)).fetchone()
        if not row:
            raise MsgError("unknown_user", 404)
        return row

    def people(self, u):
        """Comptes déjà passés par la messagerie, proposés pour une conversation ou une invitation."""
        with self.tx() as c:
            return [dict(r) for r in c.execute(
                "SELECT id, pseudo, avatar FROM users WHERE id!=? AND COALESCE(role,'') NOT IN ('guest','banned') "
                "ORDER BY pseudo COLLATE NOCASE", (u.id,))]

    # ── lecture ──
    def rooms(self, u):
        with self.tx() as c:
            mine = {r["room"] for r in c.execute("SELECT room FROM members WHERE user=?", (u.id,))} if not u.is_guest else set()
            out = []
            for r in c.execute("SELECT * FROM rooms ORDER BY id").fetchall():
                kind, joined = r["kind"], r["id"] in mine
                if not (kind == "public" or (kind == "pgroup" and not u.is_guest) or joined):
                    continue
                name = r["name"]
                peer = avatar = None
                if kind == "dm":
                    found = c.execute(
                        "SELECT u.id, u.pseudo, u.avatar FROM members m JOIN users u ON u.id=m.user WHERE m.room=? AND m.user!=?", (r["id"], u.id)).fetchall()
                    name = " / ".join(x["pseudo"] for x in found) or "?"
                    if len(found) == 1:
                        peer, avatar = found[0]["id"], found[0]["avatar"]
                unread = 0
                if not u.is_guest and (kind == "public" or joined):
                    unread = c.execute("SELECT COUNT(*) FROM messages WHERE room=? AND user!=? AND deleted=0 AND id>"
                                       "COALESCE((SELECT last FROM reads WHERE room=? AND user=?),0)",
                                       (r["id"], u.id, r["id"], u.id)).fetchone()[0]
                out.append({"id": r["id"], "kind": kind, "name": name, "unread": unread, "peer": peer, "avatar": avatar})
            return out

    def open(self, u, rid, after, staff=False):
        with self.tx() as c:
            room, right = self._access(c, u, rid)
            rows = c.execute("SELECT * FROM messages WHERE room=? AND rev>? ORDER BY id", (rid, after)).fetchall()
            first = c.execute("SELECT MIN(id) FROM messages WHERE room=?", (rid,)).fetchone()[0] or 0
            if not u.is_guest:
                last = c.execute("SELECT COALESCE(MAX(id),0) FROM messages WHERE room=?", (rid,)).fetchone()[0]
                c.execute("INSERT OR REPLACE INTO reads(room,user,last) VALUES(?,?,?)", (rid, u.id, last))
            view = staff and right["can_staff"]
            names = dict(c.execute("SELECT id, pseudo FROM users").fetchall())      # pseudo actuel, pas celui du jour de l'envoi
            photos = dict(c.execute("SELECT id, avatar FROM users").fetchall())
            members = []
            if room["kind"] in ("group", "pgroup"):
                members = [dict(x) for x in c.execute(
                    "SELECT m.user AS id, COALESCE(u.pseudo,'?') AS pseudo, m.role FROM members m LEFT JOIN users u ON u.id=m.user "
                    "WHERE m.room=? ORDER BY m.role!='owner', m.role!='sub', u.pseudo", (rid,))]
                for x in members:
                    x["avatar"] = photos.get(x["id"])
            return {"id": rid, "kind": room["kind"], "rev": room["rev"], "first": first, "members": members,
                    "code": room["code"] if right["member"] in ("owner", "sub") else None, **right,
                    "staff": view, "messages": [self._out(c, u, m, view, photos, names) for m in rows]}

    def _out(self, c, u, m, view, photos, names):
        # Effacé, ou supprimé hors mode staff : seul l'identifiant part, l'écran retire le message.
        if m["deleted"] and (m["deleted"] == 3 or not view or not m["body"]):
            return {"id": m["id"], "hidden": True}
        out = {"id": m["id"], "pseudo": names.get(m["user"], m["pseudo"]), "uid": m["user"], "avatar": photos.get(m["user"]),
               "mine": m["user"] == u.id and not u.is_guest, "body": m["body"], "created": m["created"],
               "edited": bool(m["edited"]), "deleted": m["deleted"]}
        if m["reply"]:
            o = c.execute("SELECT user, pseudo, body, deleted FROM messages WHERE id=?", (m["reply"],)).fetchone()
            gone = not o or o["deleted"] == 3 or (o["deleted"] and not view)
            out["re"] = {"gone": True} if gone else {"pseudo": names.get(o["user"], o["pseudo"]), "body": o["body"][:120]}
        if view:
            out["history"] = [dict(h) for h in c.execute("SELECT body, at FROM history WHERE message=? ORDER BY rowid", (m["id"],))]
        return out

    # ── messages ──
    def _bump(self, c, rid):
        c.execute("UPDATE rooms SET rev=rev+1 WHERE id=?", (rid,))
        return c.execute("SELECT rev FROM rooms WHERE id=?", (rid,)).fetchone()[0]

    def _touch_message(self, c, rid, mid):
        """Renvoie aux écrans le message et les réponses qui le citent."""
        c.execute("UPDATE messages SET rev=? WHERE id=? OR reply=?", (self._bump(c, rid), mid, mid))

    def send(self, u, rid, body, reply=None):
        body = clean(body, MAX_BODY)
        with self.tx() as c:
            if not self._access(c, u, rid)[1]["write"]:
                raise MsgError("forbidden", 403)
            if reply and not c.execute("SELECT 1 FROM messages WHERE id=? AND room=? AND deleted=0", (reply, rid)).fetchone():
                raise MsgError("not_found", 404)
            c.execute("INSERT INTO messages(room,user,pseudo,body,created,rev,reply) VALUES(?,?,?,?,?,?,?)",
                      (rid, u.id, u.pseudo, body, time.time(), self._bump(c, rid), reply or None))
            c.execute("DELETE FROM messages WHERE room=? AND id NOT IN (SELECT id FROM messages WHERE room=? ORDER BY id DESC LIMIT ?)",
                      (rid, rid, MAX_MESSAGES))
            c.execute("DELETE FROM history WHERE message NOT IN (SELECT id FROM messages)")

    def change(self, u, mid, body=None):
        """body=None : suppression (le contenu est gardé pour le staff)."""
        with self.tx() as c:
            m = c.execute("SELECT * FROM messages WHERE id=? AND deleted=0", (mid,)).fetchone()
            if not m:
                raise MsgError("not_found", 404)
            right = self._access(c, u, m["room"])[1]
            own = m["user"] == u.id and right["write"]
            if not (own or (body is None and right["moderate"])):
                raise MsgError("forbidden", 403)
            if body is None:
                c.execute("UPDATE messages SET deleted=? WHERE id=?", (1 if own else 2, mid))
            else:
                body = clean(body, MAX_BODY)
                if body == m["body"]:
                    return
                c.execute("INSERT INTO history(message, body, at) VALUES(?,?,?)", (mid, m["body"], time.time()))
                c.execute("UPDATE messages SET body=?, edited=1 WHERE id=?", (body, mid))
            self._touch_message(c, m["room"], mid)

    def erase(self, u, mid):
        """Effacement définitif : admins seulement, là où le mode staff existe."""
        with self.tx() as c:
            m = c.execute("SELECT room FROM messages WHERE id=?", (mid,)).fetchone()
            if not m:
                raise MsgError("not_found", 404)
            if not (self._access(c, u, m["room"])[1]["can_staff"] and u.at_least("admin")):
                raise MsgError("forbidden", 403)
            c.execute("UPDATE messages SET body='', deleted=3 WHERE id=?", (mid,))
            c.execute("DELETE FROM history WHERE message=?", (mid,))
            self._touch_message(c, m["room"], mid)

    def excerpt(self, u, mid, before=20, after=10):
        """Extrait transmis par un signalement : le message visé, ce qui précède et ce qui suit, avec les anciennes versions."""
        with self.tx() as c:
            m = c.execute("SELECT * FROM messages WHERE id=? AND deleted=0", (mid,)).fetchone()
            if not m:
                raise MsgError("not_found", 404)
            room = self._access(c, u, m["room"])[0]
            if m["user"] == u.id:
                raise MsgError("self")
            q = "SELECT * FROM messages WHERE room=? AND deleted<3 AND id%s? ORDER BY id %s LIMIT ?"
            rows = list(reversed(c.execute(q % ("<", "DESC"), (room["id"], mid, before)).fetchall())) + [m]
            rows += c.execute(q % (">", "ASC"), (room["id"], mid, after)).fetchall()
            lines = []
            for r in rows:
                old = [h["body"] for h in c.execute("SELECT body FROM history WHERE message=? ORDER BY rowid", (r["id"],))]
                lines.append({"pseudo": r["pseudo"], "body": r["body"], "created": r["created"], "deleted": r["deleted"],
                              "old": old, "target": r["id"] == mid})
            people = {r["user"] for r in rows}
            if room["kind"] in ("group", "dm"):
                people |= {x["user"] for x in c.execute("SELECT user FROM members WHERE room=?", (room["id"],))}
            roles = dict(c.execute("SELECT id, role FROM users").fetchall())
            # Un admin concerné (ou un rôle encore inconnu, par prudence) : seul le propriétaire verra le signalement.
            scope = "owner" if any(roles.get(p) in (None, "admin", "owner") for p in people) else "admin"
            return {"kind": room["kind"], "room": room["name"], "pseudo": m["pseudo"], "body": m["body"],
                    "created": m["created"], "lines": lines, "scope": scope, "people": sorted(people)}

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

    def direct(self, u, uid):
        with self.tx() as c:
            other = self._find_user(c, uid)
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
            boss = right["boss"]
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
                c.execute("DELETE FROM history WHERE message IN (SELECT id FROM messages WHERE room=?)", (rid,))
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
