# coding: utf-8
"""Stockage du service d'assistance : SQLite (demandes, messages, notes internes, événements).

Une demande a un auteur, une catégorie, un statut (open = non prise, progress = prise par UN modérateur, resolved)
et au plus un responsable à la fois. Les prises en charge sont des UPDATE conditionnels : si deux modérateurs cliquent
en même temps, un seul gagne (rowcount == 1), l'autre reçoit « déjà prise »."""
import re
import sqlite3
import time
from contextlib import contextmanager

CATEGORIES = ("account", "unban", "report", "bug", "suggestion", "other")
LEGACY_CATEGORIES = ("cloud",)               # ancienne catégorie : on ne peut plus la choisir, les anciennes demandes restent lisibles
ADMIN_CATS = ("account", "unban")            # seuls les admin les traitent (les modérateurs lisent et laissent des notes)
MAX_SUBJECT = 120
MAX_BODY = 4000
MAX_OPEN = 5                                 # demandes non résolues par compte (1 pour un banni)
MAX_MESSAGES = 500
LIST_LIMIT = 200
STAFF_FRESH = 90 * 86400                     # un modérateur vu depuis moins de 90 jours peut recevoir une cession

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, owner_pseudo TEXT NOT NULL,
  category TEXT NOT NULL, subject TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', outcome TEXT,
  assignee INTEGER, assignee_pseudo TEXT, created REAL NOT NULL, updated REAL NOT NULL, target TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS tickets_owner ON tickets(owner, updated);
CREATE INDEX IF NOT EXISTS tickets_status ON tickets(status, updated);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, ticket INTEGER NOT NULL, author INTEGER NOT NULL,
  pseudo TEXT NOT NULL, role TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_ticket ON messages(ticket, id);
CREATE TABLE IF NOT EXISTS staff(user_id INTEGER PRIMARY KEY, pseudo TEXT NOT NULL, role TEXT NOT NULL, seen REAL NOT NULL);
"""
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class SupportError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def clean_text(value, limit, one_line=False, required=True):
    text = _CTRL.sub("", str(value or "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    if one_line:
        text = " ".join(text.split())
    if (required and not text) or len(text) > limit:
        raise SupportError("too_long" if len(text) > limit else "empty")
    return text


class Store:
    def __init__(self, path):
        import os
        os.makedirs(path, exist_ok=True)
        self.db = os.path.join(path, "support.db")
        with self.tx() as c:
            c.executescript(SCHEMA)
            if "target" not in [r[1] for r in c.execute("PRAGMA table_info(tickets)")]:      # base créée avant « signaler un utilisateur »
                c.execute("ALTER TABLE tickets ADD COLUMN target TEXT NOT NULL DEFAULT ''")
            have = [r[1] for r in c.execute("PRAGMA table_info(tickets)")]
            for col, ddl in (("archived", "INTEGER NOT NULL DEFAULT 0"), ("archived_at", "REAL"), ("close_req", "REAL"),
                             ("scope", "TEXT NOT NULL DEFAULT ''"), ("people", "TEXT NOT NULL DEFAULT ''"),
                             ("mail", "TEXT NOT NULL DEFAULT ''"), ("mail_lang", "TEXT NOT NULL DEFAULT ''"), ("mail_at", "REAL NOT NULL DEFAULT 0")):
                if col not in have:                                # archivage et « demande de fermeture » (ajoutés après coup)
                    c.execute("ALTER TABLE tickets ADD COLUMN %s %s" % (col, ddl))

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.db, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")        # en WAL : plus d'fsync à chaque envoi (très lent sur clé USB), la base ne peut pas se corrompre
            yield c
            c.commit()
        finally:
            c.close()

    # ── Lecture ─────────────────────────────────────────────────────────
    def get(self, c, tid):
        r = c.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if r is None:
            raise SupportError("not_found", 404)
        return r

    def listing(self, c, viewer, see_all, filt="all", q="", hide=None):
        where, args = ["archived=%d" % (1 if filt == "archived" else 0)], []
        if not see_all:
            where.append("owner=?")
            args.append(viewer)
        if filt == "open":
            where.append("status='open'")
        elif filt == "mine":
            where.append("assignee=?")
            args.append(viewer)
        elif filt == "resolved":
            where.append("status='resolved'")
        elif filt == "archived":
            pass
        elif filt == "admin":
            where.append("category IN (%s) AND status!='resolved'" % ",".join("?" * len(ADMIN_CATS)))
            args.extend(ADMIN_CATS)
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(subject LIKE ? ESCAPE '\\' OR owner_pseudo LIKE ? ESCAPE '\\')")
            args.extend([like, like])
        sql = "SELECT * FROM tickets" + (" WHERE " + " AND ".join(where) if where else "")
        sql += " ORDER BY (status='resolved'), updated DESC LIMIT %d" % LIST_LIMIT
        rows = c.execute(sql, args).fetchall()
        if hide:                                         # un modérateur signalé ne voit pas les signalements qui le visent
            rows = [r for r in rows if r["target"].casefold() != hide.casefold()]
        return rows

    def messages(self, c, tid, after=0, notes=False):
        return c.execute("SELECT * FROM messages WHERE ticket=? AND id>? AND (kind!='note' OR ?) ORDER BY id LIMIT ?",
                         (tid, after, 1 if notes else 0, MAX_MESSAGES + 50)).fetchall()

    def open_count(self, c, owner, unban=False):
        """Demandes non résolues du compte. Les demandes de déban se comptent à part : un banni a droit à une seule
        demande de déban, quelles que soient ses autres demandes déjà ouvertes (elles ne comptent pas)."""
        return c.execute("SELECT COUNT(*) FROM tickets WHERE owner=? AND status!='resolved' AND archived=0 AND category%s'unban'"
                         % ("=" if unban else "!="), (owner,)).fetchone()[0]

    def message_count(self, c, tid):
        return c.execute("SELECT COUNT(*) FROM messages WHERE ticket=? AND kind!='event'", (tid,)).fetchone()[0]

    # ── Écriture ────────────────────────────────────────────────────────
    def create(self, c, owner, pseudo, role, category, subject, body, target=""):
        now = time.time()
        tid = c.execute("INSERT INTO tickets(owner, owner_pseudo, category, subject, created, updated, target) VALUES(?,?,?,?,?,?,?)",
                        (owner, pseudo, category, subject, now, now, target)).lastrowid
        self.add(c, tid, owner, pseudo, role, "msg", body)
        return tid

    def add(self, c, tid, author, pseudo, role, kind, body, extra=""):
        now = time.time()
        mid = c.execute("INSERT INTO messages(ticket, author, pseudo, role, kind, body, extra, created) VALUES(?,?,?,?,?,?,?,?)",
                        (tid, author, pseudo, role, kind, body, extra, now)).lastrowid
        c.execute("UPDATE tickets SET updated=? WHERE id=?", (now, tid))
        return mid

    def claim(self, c, tid, uid, pseudo, force=False):
        """Prend la demande. Sans `force` : seulement si personne ne l'a prise. Retourne False si on a perdu la course."""
        sql = "UPDATE tickets SET assignee=?, assignee_pseudo=?, status='progress', updated=? WHERE id=? AND status!='resolved'"
        if not force:
            sql += " AND status='open' AND assignee IS NULL"
        return c.execute(sql, (uid, pseudo, time.time(), tid)).rowcount == 1

    def release(self, c, tid, actor, is_admin):
        return c.execute("UPDATE tickets SET assignee=NULL, assignee_pseudo=NULL, status='open', updated=? "
                         "WHERE id=? AND status='progress' AND (assignee=? OR ?=1)", (time.time(), tid, actor, int(is_admin))).rowcount == 1

    def transfer(self, c, tid, to_id, to_pseudo, actor, is_admin):
        return c.execute("UPDATE tickets SET assignee=?, assignee_pseudo=?, status='progress', updated=? "
                         "WHERE id=? AND status='progress' AND (assignee=? OR ?=1)",
                         (to_id, to_pseudo, time.time(), tid, actor, int(is_admin))).rowcount == 1

    def resolve(self, c, tid, outcome, actor, is_admin):
        return c.execute("UPDATE tickets SET status='resolved', outcome=?, close_req=NULL, updated=? "
                         "WHERE id=? AND status!='resolved' AND (assignee=? OR ?=1)",
                         (outcome, time.time(), tid, actor, int(is_admin))).rowcount == 1

    def reopen(self, c, tid):
        return c.execute("UPDATE tickets SET status=CASE WHEN assignee IS NULL THEN 'open' ELSE 'progress' END, outcome=NULL, close_req=NULL, updated=? "
                         "WHERE id=? AND status='resolved'", (time.time(), tid)).rowcount == 1

    # ── Archivage, suppression et fermeture ─────────────────────────────
    def archive(self, c, ids):
        """« Supprimer » : la demande quitte les listes mais reste dans les archives (visible des admins)."""
        ids = [int(i) for i in ids]
        if not ids:
            return 0
        erased = self._erase_restricted(c, "id IN (%s)" % ",".join("?" * len(ids)), ids)
        return erased + c.execute("UPDATE tickets SET archived=1, archived_at=? WHERE archived=0 AND id IN (%s)" % ",".join("?" * len(ids)),
                         [time.time()] + ids).rowcount

    def restore(self, c, ids):
        ids = [int(i) for i in ids]
        if not ids:
            return 0
        return c.execute("UPDATE tickets SET archived=0, archived_at=NULL WHERE archived=1 AND id IN (%s)" % ",".join("?" * len(ids)),
                         ids).rowcount

    def destroy(self, c, ids):
        """Suppression définitive, seulement pour ce qui est déjà archivé : demande, messages et notes disparaissent."""
        ids = [r[0] for r in c.execute("SELECT id FROM tickets WHERE archived=1 AND id IN (%s)" % ",".join("?" * len(ids)),
                                       [int(i) for i in ids]).fetchall()] if ids else []
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        c.execute("DELETE FROM messages WHERE ticket IN (%s)" % marks, ids)
        return c.execute("DELETE FROM tickets WHERE id IN (%s)" % marks, ids).rowcount

    def archive_old(self, c, days):
        """Archive les demandes résolues depuis plus de `days` jours."""
        now = time.time()
        erased = self._erase_restricted(c, "status='resolved' AND updated<?", [now - days * 86400])
        return erased + c.execute("UPDATE tickets SET archived=1, archived_at=? WHERE archived=0 AND status='resolved' AND updated<?",
                         (now, now - days * 86400)).rowcount

    def restrict(self, c, tid, scope, people):
        """Signalement venu de la messagerie : réservé aux admins (scope 'admin') ou au propriétaire ('owner')."""
        c.execute("UPDATE tickets SET scope=?, people=? WHERE id=?", (scope, ",%s," % ",".join(str(int(p)) for p in people), tid))

    def _erase_restricted(self, c, where, args):
        """Ces signalements ne s'archivent pas : la demande et l'export sont détruits."""
        found = [r[0] for r in c.execute("SELECT id FROM tickets WHERE scope!='' AND " + where, args).fetchall()]
        for tid in found:
            c.execute("DELETE FROM messages WHERE ticket=?", (tid,))
            c.execute("DELETE FROM tickets WHERE id=?", (tid,))
        return len(found)

    def ask_close(self, c, tid):
        return c.execute("UPDATE tickets SET close_req=?, updated=? WHERE id=? AND status='progress' AND close_req IS NULL AND archived=0",
                         (time.time(), time.time(), tid)).rowcount == 1

    def decline_close(self, c, tid):
        return c.execute("UPDATE tickets SET close_req=NULL, updated=? WHERE id=? AND close_req IS NOT NULL AND status!='resolved'",
                         (time.time(), tid)).rowcount == 1

    # ── Équipe (modérateurs et admins déjà venus sur le service : cibles possibles d'une cession) ──
    def see_staff(self, c, uid, pseudo, role):
        c.execute("INSERT INTO staff(user_id, pseudo, role, seen) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                  "pseudo=excluded.pseudo, role=excluded.role, seen=excluded.seen", (uid, pseudo, role, time.time()))

    def staff(self, c, exclude, admin_only=False):
        roles = ("admin", "owner") if admin_only else ("moderator", "admin", "owner")
        return c.execute("SELECT * FROM staff WHERE user_id!=? AND seen>? AND role IN (%s) ORDER BY pseudo COLLATE NOCASE" %
                         ",".join("?" * len(roles)), (exclude, time.time() - STAFF_FRESH) + roles).fetchall()
