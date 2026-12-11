# coding: utf-8
"""Stockage du cloud : l'arborescence vit dans SQLite, les fichiers sur le disque sous un nom aléatoire.
Aucun chemin du disque n'est jamais construit à partir d'un nom donné par l'utilisateur."""
import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager

GIB = 1024 ** 3
DEFAULT_QUOTA = GIB                                   # quota d'un « user » tant que l'admin n'a rien changé
UNLIMITED_ROLES = ("vip", "moderator", "admin", "owner")
CHUNK = 1024 * 1024                                   # taille d'un morceau d'envoi (le cœur limite une requête)
MAX_NODES = 20000
MAX_UPLOADS = 5
STALE_UPLOAD = 86400
INLINE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".mp4": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav",
          ".pdf": "application/pdf"}                  # seuls types affichés dans le navigateur ; le reste se télécharge
TEXT_EXT = {".txt", ".md", ".json", ".csv", ".log", ".py", ".js", ".css", ".html", ".xml", ".yml", ".yaml", ".ini",
            ".toml", ".sh", ".c", ".h", ".cpp", ".java", ".rs", ".go", ".sql"}
ARCHIVE_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".xz", ".bz2"}
lock = threading.Lock()
_NAME_BAD = re.compile(r"[\x00-\x1f\x7f/\\]")
_UID = re.compile(r"^[0-9a-f]{32}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes(id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, parent INTEGER NOT NULL DEFAULT 0,
  name TEXT NOT NULL, is_dir INTEGER NOT NULL, size INTEGER NOT NULL DEFAULT 0, blob TEXT, mtime REAL NOT NULL, trashed REAL);
CREATE INDEX IF NOT EXISTS nodes_dir ON nodes(owner, parent);
CREATE TABLE IF NOT EXISTS quotas(user_id INTEGER PRIMARY KEY, quota INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS prefs(user_id INTEGER PRIMARY KEY, view TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS shares(token TEXT PRIMARY KEY, node INTEGER NOT NULL, owner INTEGER NOT NULL,
  created REAL NOT NULL, expires REAL, pw TEXT);
CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY, owner INTEGER NOT NULL, parent INTEGER NOT NULL,
  name TEXT NOT NULL, size INTEGER NOT NULL, received INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
"""


class CloudError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def clean_name(name):
    name = str(name or "").strip()
    if not name or name in (".", "..") or len(name) > 200 or _NAME_BAD.search(name):
        raise CloudError("bad_name")
    return name


def ext_of(name):
    return os.path.splitext(name)[1].lower()


def kind_of(name, is_dir=False):
    if is_dir:
        return "folder"
    ext = ext_of(name)
    mime = INLINE.get(ext, "")
    if mime:
        return "pdf" if ext == ".pdf" else mime.split("/")[0]
    return "text" if ext in TEXT_EXT else "archive" if ext in ARCHIVE_EXT else "file"


def hash_pw(password):
    salt = os.urandom(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120000).hex()


def check_pw(stored, password):
    try:
        salt, digest = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", str(password).encode(), bytes.fromhex(salt), 120000).hex()
    except ValueError:
        return False
    return hmac.compare_digest(got, digest)


def _item(r, where=None):
    out = {"id": r["id"], "name": r["name"], "dir": bool(r["is_dir"]), "size": r["size"], "mtime": r["mtime"],
           "kind": kind_of(r["name"], r["is_dir"])}
    if where is not None:
        out["where"] = where
    return out


class Store:
    def __init__(self, root):
        self.root = root
        self.blobs = os.path.join(root, "blobs")
        self.tmp = os.path.join(root, "tmp")
        for d in (self.blobs, self.tmp):
            os.makedirs(d, exist_ok=True)
        self.db = os.path.join(root, "cloud.db")
        with self.tx() as c:
            c.executescript(SCHEMA)
        self.purge_stale_uploads()

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
            yield c
            c.commit()
        finally:
            c.close()

    def blob_path(self, owner, blob):
        return os.path.join(self.blobs, str(int(owner)), blob)

    def part_path(self, uid):
        if not _UID.match(uid):
            raise CloudError("not_found", 404)
        return os.path.join(self.tmp, uid + ".part")

    # ── Arborescence ────────────────────────────────────────────────────
    def _row(self, c, owner, nid):
        return c.execute("SELECT * FROM nodes WHERE id=? AND owner=?", (nid, owner)).fetchone()

    def chain(self, c, owner, r):
        """Du dossier racine jusqu'au nœud r (inclus)."""
        out, seen = [], set()
        while r is not None and r["id"] not in seen and len(out) < 64:
            seen.add(r["id"])
            out.append(r)
            r = self._row(c, owner, r["parent"]) if r["parent"] else None
        return out[::-1]

    def node(self, c, owner, nid, want_dir=None, live=True):
        r = self._row(c, owner, nid)
        if r is None or (want_dir is not None and bool(r["is_dir"]) != want_dir):
            raise CloudError("not_found", 404)
        if live and any(x["trashed"] is not None for x in self.chain(c, owner, r)):
            raise CloudError("not_found", 404)
        return r

    def listing(self, c, owner, pid, q=""):
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            rows = c.execute("SELECT * FROM nodes WHERE owner=? AND trashed IS NULL AND name LIKE ? ESCAPE '\\' "
                             "ORDER BY is_dir DESC, name COLLATE NOCASE LIMIT 200", (owner, like)).fetchall()
            items = []
            for r in rows:
                ch = self.chain(c, owner, r)
                if all(x["trashed"] is None for x in ch):
                    items.append(_item(r, "/".join(x["name"] for x in ch[:-1])))
            return {"parent": 0, "path": [], "items": items, "search": True}
        path = []
        if pid:
            path = [{"id": x["id"], "name": x["name"]} for x in self.chain(c, owner, self.node(c, owner, pid, True))]
        rows = c.execute("SELECT * FROM nodes WHERE owner=? AND parent=? AND trashed IS NULL "
                         "ORDER BY is_dir DESC, name COLLATE NOCASE", (owner, pid)).fetchall()
        return {"parent": pid, "path": path, "items": [_item(r) for r in rows], "search": False}

    def free_name(self, c, owner, parent, name, is_dir=False, exclude=None):
        taken = {r["name"].lower() for r in c.execute(
            "SELECT name FROM nodes WHERE owner=? AND parent=? AND trashed IS NULL AND id IS NOT ?", (owner, parent, exclude))}
        if name.lower() not in taken:
            return name
        stem, ext = (name, "") if is_dir else os.path.splitext(name)
        i = 1
        while f"{stem} ({i}){ext}".lower() in taken:
            i += 1
        return f"{stem} ({i}){ext}"

    def _check_room(self, c, owner):
        if c.execute("SELECT COUNT(*) FROM nodes WHERE owner=?", (owner,)).fetchone()[0] >= MAX_NODES:
            raise CloudError("limit_nodes", 413)

    def mkdir(self, c, owner, parent, name):
        name = clean_name(name)
        if parent:
            self.node(c, owner, parent, True)
        self._check_room(c, owner)
        if self.free_name(c, owner, parent, name, True) != name:
            raise CloudError("exists", 409)
        cur = c.execute("INSERT INTO nodes(owner,parent,name,is_dir,mtime) VALUES(?,?,?,1,?)", (owner, parent, name, time.time()))
        return cur.lastrowid

    def rename(self, c, owner, nid, name):
        r = self.node(c, owner, nid)
        name = clean_name(name)
        if self.free_name(c, owner, r["parent"], name, bool(r["is_dir"]), exclude=nid) != name:
            raise CloudError("exists", 409)
        c.execute("UPDATE nodes SET name=?, mtime=? WHERE id=?", (name, time.time(), nid))

    def move(self, c, owner, nid, dest):
        r = self.node(c, owner, nid)
        if dest:
            d = self.node(c, owner, dest, True)
            if any(x["id"] == nid for x in self.chain(c, owner, d)):
                raise CloudError("bad_move")
        name = self.free_name(c, owner, dest, r["name"], bool(r["is_dir"]), exclude=nid)
        c.execute("UPDATE nodes SET parent=?, name=?, mtime=? WHERE id=?", (dest, name, time.time(), nid))

    def trash(self, c, owner, nid):
        self.node(c, owner, nid)
        c.execute("UPDATE nodes SET trashed=? WHERE id=?", (time.time(), nid))
        c.execute("DELETE FROM shares WHERE node=?", (nid,))

    def trash_list(self, c, owner):
        rows = c.execute("SELECT * FROM nodes WHERE owner=? AND trashed IS NOT NULL ORDER BY trashed DESC", (owner,)).fetchall()
        ids = {r["id"] for r in rows}
        return [dict(_item(r), trashed=r["trashed"]) for r in rows if r["parent"] not in ids]

    def restore(self, c, owner, nid):
        r = self.node(c, owner, nid, live=False)
        if r["trashed"] is None:
            raise CloudError("not_found", 404)
        parent = r["parent"]
        if parent:
            p = self._row(c, owner, parent)
            if p is None or any(x["trashed"] is not None for x in self.chain(c, owner, p)):
                parent = 0
        name = self.free_name(c, owner, parent, r["name"], bool(r["is_dir"]))
        c.execute("UPDATE nodes SET trashed=NULL, parent=?, name=? WHERE id=?", (parent, name, nid))

    def descendants(self, c, owner, r):
        out, todo = [r], ([r["id"]] if r["is_dir"] else [])
        while todo:
            rows = c.execute("SELECT * FROM nodes WHERE owner=? AND parent IN (%s)" % ",".join("?" * len(todo)),
                             [owner] + todo).fetchall()
            out.extend(rows)
            todo = [x["id"] for x in rows if x["is_dir"]]
        return out

    def purge(self, c, owner, nid):
        r = self.node(c, owner, nid, live=False)
        if r["trashed"] is None:
            raise CloudError("not_found", 404)
        rows = self.descendants(c, owner, r)
        for x in rows:
            if x["blob"]:
                try:
                    os.remove(self.blob_path(owner, x["blob"]))
                except OSError:
                    pass
        marks = ",".join("?" * len(rows))
        ids = [x["id"] for x in rows]
        c.execute(f"DELETE FROM shares WHERE node IN ({marks})", ids)
        c.execute(f"DELETE FROM nodes WHERE id IN ({marks})", ids)

    def empty_trash(self, c, owner):
        for it in self.trash_list(c, owner):
            self.purge(c, owner, it["id"])

    def tree_files(self, c, owner, r):
        """(chemin relatif, chemin disque ou None pour un dossier, taille) de tout ce qui est vivant sous r."""
        out = []

        def walk(node, rel):
            for x in c.execute("SELECT * FROM nodes WHERE owner=? AND parent=? AND trashed IS NULL ORDER BY name", (owner, node)).fetchall():
                p = f"{rel}/{x['name']}"
                if x["is_dir"]:
                    out.append((p + "/", None, 0))
                    walk(x["id"], p)
                else:
                    out.append((p, self.blob_path(owner, x["blob"]), x["size"]))
        walk(r["id"], r["name"])
        return out

    # ── Quotas et préférences ───────────────────────────────────────────
    def used(self, c, owner):
        return c.execute("SELECT COALESCE(SUM(size),0) FROM nodes WHERE owner=? AND is_dir=0", (owner,)).fetchone()[0]

    def quota(self, c, owner, role):
        """None = illimité (vip, modérateur, admin), sinon le quota en octets."""
        if role in UNLIMITED_ROLES:
            return None
        row = c.execute("SELECT quota FROM quotas WHERE user_id=?", (owner,)).fetchone()
        return row[0] if row else DEFAULT_QUOTA

    def set_quota(self, c, uid, value):
        if value is None:
            c.execute("DELETE FROM quotas WHERE user_id=?", (uid,))
        else:
            c.execute("INSERT INTO quotas(user_id,quota) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET quota=excluded.quota", (uid, value))

    def usage_map(self, c):
        used = {r[0]: r[1] for r in c.execute("SELECT owner, COALESCE(SUM(size),0) FROM nodes WHERE is_dir=0 GROUP BY owner")}
        custom = {r[0]: r[1] for r in c.execute("SELECT user_id, quota FROM quotas")}
        return used, custom

    def get_view(self, c, uid):
        row = c.execute("SELECT view FROM prefs WHERE user_id=?", (uid,)).fetchone()
        return row[0] if row else "list"

    def set_view(self, c, uid, view):
        c.execute("INSERT INTO prefs(user_id,view) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET view=excluded.view", (uid, view))

    # ── Envoi par morceaux ──────────────────────────────────────────────
    def purge_stale_uploads(self):
        with self.tx() as c:
            for r in c.execute("SELECT id FROM uploads WHERE created<?", (time.time() - STALE_UPLOAD,)).fetchall():
                self._drop_upload(c, r["id"])
            known = {r["id"] for r in c.execute("SELECT id FROM uploads")}
        for name in os.listdir(self.tmp):
            path = os.path.join(self.tmp, name)
            if name.endswith(".part") and name[:-5] not in known and time.time() - os.path.getmtime(path) > 3600:
                os.remove(path)

    def _drop_upload(self, c, uid):
        c.execute("DELETE FROM uploads WHERE id=?", (uid,))
        try:
            os.remove(self.part_path(uid))
        except (OSError, CloudError):
            pass

    def _upload(self, c, owner, uid):
        u = c.execute("SELECT * FROM uploads WHERE id=? AND owner=?", (uid, owner)).fetchone()
        if u is None or not os.path.isfile(self.part_path(uid)):
            raise CloudError("not_found", 404)
        return u

    def upload_start(self, c, owner, role, parent, name, size):
        name = clean_name(name)
        if size < 0:
            raise CloudError("bad_request")
        if parent:
            self.node(c, owner, parent, True)
        self._check_room(c, owner)
        if c.execute("SELECT COUNT(*) FROM uploads WHERE owner=?", (owner,)).fetchone()[0] >= MAX_UPLOADS:
            raise CloudError("too_many", 429)
        quota = self.quota(c, owner, role)
        if quota is not None:
            pending = c.execute("SELECT COALESCE(SUM(size),0) FROM uploads WHERE owner=?", (owner,)).fetchone()[0]
            if self.used(c, owner) + pending + size > quota:
                raise CloudError("quota", 413)
        uid = secrets.token_hex(16)
        open(self.part_path(uid), "wb").close()
        c.execute("INSERT INTO uploads(id,owner,parent,name,size,created) VALUES(?,?,?,?,?,?)", (uid, owner, parent, name, size, time.time()))
        return uid

    def upload_status(self, c, owner, uid):
        return self._upload(c, owner, uid)["received"]

    def upload_chunk(self, c, owner, uid, offset, data):
        u = self._upload(c, owner, uid)
        if offset != u["received"]:
            raise CloudError("bad_offset", 409)
        if offset + len(data) > u["size"]:
            raise CloudError("too_big", 413)
        with open(self.part_path(uid), "r+b") as f:
            f.seek(offset)
            f.write(data)
        c.execute("UPDATE uploads SET received=? WHERE id=?", (offset + len(data), uid))

    def upload_finish(self, c, owner, role, uid):
        with lock:
            u = self._upload(c, owner, uid)
            if u["received"] != u["size"]:
                raise CloudError("incomplete", 409)
            quota = self.quota(c, owner, role)
            if quota is not None and self.used(c, owner) + u["size"] > quota:
                raise CloudError("quota", 413)
            parent = u["parent"]
            if parent and self._row(c, owner, parent) is None:
                parent = 0
            name = self.free_name(c, owner, parent, u["name"])
            blob = secrets.token_hex(16)
            os.makedirs(os.path.dirname(self.blob_path(owner, blob)), exist_ok=True)
            shutil.move(self.part_path(uid), self.blob_path(owner, blob))
            cur = c.execute("INSERT INTO nodes(owner,parent,name,is_dir,size,blob,mtime) VALUES(?,?,?,0,?,?,?)",
                            (owner, parent, name, u["size"], blob, time.time()))
            c.execute("DELETE FROM uploads WHERE id=?", (uid,))
            return cur.lastrowid

    def upload_cancel(self, c, owner, uid):
        self._upload(c, owner, uid)
        self._drop_upload(c, uid)

    # ── Partages ────────────────────────────────────────────────────────
    def share_create(self, c, owner, nid, days, password):
        self.node(c, owner, nid)
        if days is not None and not 1 <= days <= 365:
            raise CloudError("bad_request")
        token = secrets.token_urlsafe(9)
        c.execute("INSERT INTO shares(token,node,owner,created,expires,pw) VALUES(?,?,?,?,?,?)",
                  (token, nid, owner, time.time(), time.time() + days * 86400 if days else None,
                   hash_pw(password) if password else None))
        return token

    def share_get(self, c, token):
        s = c.execute("SELECT * FROM shares WHERE token=?", (str(token)[:40],)).fetchone()
        if s is None or (s["expires"] and s["expires"] < time.time()):
            raise CloudError("not_found", 404)
        return s, self.node(c, s["owner"], s["node"])

    def shares_of(self, c, owner):
        out = []
        for s in c.execute("SELECT * FROM shares WHERE owner=? ORDER BY created DESC", (owner,)).fetchall():
            r = self._row(c, owner, s["node"])
            if r is not None and not (s["expires"] and s["expires"] < time.time()):
                out.append({"token": s["token"], "name": r["name"], "dir": bool(r["is_dir"]), "kind": kind_of(r["name"], r["is_dir"]),
                            "expires": s["expires"], "protected": bool(s["pw"])})
        return out

    def share_stop(self, c, owner, token):
        c.execute("DELETE FROM shares WHERE token=? AND owner=?", (str(token)[:40], owner))
