# coding: utf-8
"""Rôle « owner », migration de la base, API des invités : python test/test_owner.py"""
import os
import re
import sqlite3
import sys
import tempfile
import time

tmp = tempfile.mkdtemp()
DATA = os.path.join(tmp, "data")
os.environ.update(HUB_DATA_DIR=DATA, HUB_ENV_FILE=os.path.join(tmp, ".env"), SECRET_KEY="k" * 40,
                  SERVER_SECRET="s" * 40, OWNER_EMAIL="boss@example.org", ADMIN_EMAILS="adm@example.org")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from werkzeug.security import generate_password_hash  # noqa: E402

passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


PW = "motdepasse-long"
NOW = time.time()
OLD_USERS = """CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, pseudo TEXT NOT NULL, pseudo_key TEXT NOT NULL UNIQUE,
    password_hash TEXT, role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('guest','user','vip','moderator','admin')),
    banned INTEGER NOT NULL DEFAULT 0, ban_reason TEXT NOT NULL DEFAULT '', banned_at REAL, lang TEXT, theme TEXT,
    terms_version TEXT, terms_at REAL, session_version INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, last_seen REAL NOT NULL)"""

# ── Une base « d'avant » : ancienne contrainte CHECK, vrais comptes, jetons liés ──
os.makedirs(DATA)
old = sqlite3.connect(os.path.join(DATA, "hub.sqlite"))
old.execute(OLD_USERS)
old.execute("CREATE TABLE access_tokens (token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
            "session_version INTEGER NOT NULL, created_at REAL NOT NULL, last_seen REAL NOT NULL)")
h = generate_password_hash(PW)
rows = [  # id, email, pseudo, role, last_seen
    (1, "alice@example.org", "alice", "user", NOW),
    (2, "adm@example.org", "adm", "admin", NOW),
    (3, "boss@example.org", "boss", "admin", NOW),              # le futur propriétaire : compte déjà existant
    (4, None, "Guest-0001", "guest", NOW - 3 * 86400),          # invité inactif
    (5, None, "Guest-0002", "guest", NOW),                      # invité actif
    (6, "guestmail@example.org", "Guest-0003", "guest", NOW - 10 * 86400),   # « invité » avec e-mail : jamais touché
    (7, "mod@example.org", "mod", "moderator", NOW),
]
for uid, email, pseudo, role, seen in rows:
    old.execute("INSERT INTO users(id,email,pseudo,pseudo_key,password_hash,role,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                (uid, email, pseudo, pseudo.lower(), h if email else None, role, NOW, seen))
old.execute("INSERT INTO access_tokens VALUES('t1',4,0,?,?)", (NOW, NOW))
old.commit()
old.close()

from hub import accounts, config, create_app, db, mailer  # noqa: E402
from hub.accounts import AccountError  # noqa: E402

app = create_app()

# ── Migration ──
check("base ancienne : la première connexion migre", accounts.get_user(1)["pseudo"] == "alice")
check("tous les comptes sont conservés", [r["id"] for r in db.many("SELECT id FROM users ORDER BY id")] == [1, 2, 3, 4, 5, 6, 7])
check("rôles et mots de passe conservés", accounts.get_user(2)["role"] == "admin" and accounts.get_user(1)["password_hash"] == h)
sql = db.one("SELECT sql FROM sqlite_master WHERE name='users'")["sql"]
check("la contrainte accepte maintenant « owner »", "'owner'" in sql)
check("jeton de l'invité conservé", db.one("SELECT user_id FROM access_tokens WHERE token_hash='t1'")["user_id"] == 4)
check("index « un seul propriétaire » présent", db.one("SELECT 1 FROM sqlite_master WHERE name='one_owner'") is not None)
backups = os.listdir(os.path.join(DATA, "backups"))
check("sauvegarde faite avant la migration", len(backups) == 1 and backups[0].startswith("hub-avant-owner-"))
b = sqlite3.connect(os.path.join(DATA, "backups", backups[0]))
check("la sauvegarde est l'ancienne base, intacte", b.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 7
      and "'owner'" not in b.execute("SELECT sql FROM sqlite_master WHERE name='users'").fetchone()[0])
b.close()
db._migrate_owner()
check("migration rejouée : rien de plus", len(os.listdir(os.path.join(DATA, "backups"))) == 1)

# Migration qui échoue : tout est annulé, la table et les données restent comme avant
bad = os.path.join(tmp, "bad.sqlite")
c = sqlite3.connect(bad)
c.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT UNIQUE, pseudo TEXT NOT NULL, pseudo_key TEXT NOT NULL UNIQUE, "
          "password_hash TEXT, role TEXT NOT NULL, banned INTEGER NOT NULL DEFAULT 0, ban_reason TEXT NOT NULL DEFAULT '', "
          "banned_at REAL, lang TEXT, theme TEXT, terms_version TEXT, terms_at REAL, session_version INTEGER NOT NULL DEFAULT 0, "
          "created_at REAL NOT NULL, last_seen REAL NOT NULL)")
c.execute("INSERT INTO users(id,pseudo,pseudo_key,role,created_at,last_seen) VALUES(1,'x','x','superman',1,1)")
c.commit()
c.close()
good_path = db.PATH
db.PATH = bad
try:
    failed = False
    try:
        db._migrate_owner()
    except sqlite3.IntegrityError:
        failed = True
finally:
    db.PATH = good_path
c = sqlite3.connect(bad)
check("migration impossible : erreur claire, base inchangée",
      failed and c.execute("SELECT role FROM users").fetchone()[0] == "superman"
      and "users_new" not in str(c.execute("SELECT name FROM sqlite_master").fetchall()))
c.close()

# ── Désignation du propriétaire ──
mailer.outbox.clear()


def code_for(email):
    return re.search(r"\b(\d{6})\b", [m for m in mailer.outbox if m["to"] == email][-1]["body"]).group(1)


def signup(email, pseudo):
    accounts.start_signup(email, pseudo, PW, "fr", "1.1.1.1")
    return accounts.finish_signup(email, code_for(email))


check("avant la connexion, le compte de OWNER_EMAIL est encore admin", accounts.get_user(3)["role"] == "admin")
row = accounts.authenticate("boss@example.org", PW, "1.1.1.1")
check("connexion du compte OWNER_EMAIL : il devient owner", row["role"] == "owner" and accounts.get_user(3)["role"] == "owner")
check("un autre compte ne devient pas owner à la connexion", accounts.authenticate("alice@example.org", PW, "1.1.1.1")["role"] == "user")
config.OWNER_EMAIL = "alice@example.org"
check("déjà un propriétaire : l'adresse désignée ne le devient pas", accounts.authenticate("alice@example.org", PW, "1.1.1.1")["role"] == "user")
try:
    db.run("UPDATE users SET role='owner' WHERE id=1")
    two = True
except sqlite3.IntegrityError:
    two = False
check("la base refuse un deuxième propriétaire", not two)
config.OWNER_EMAIL = "boss@example.org"
check("propriétaire jamais rétrogradé par une reconnexion", accounts.authenticate("boss@example.org", PW, "1.1.1.1")["role"] == "owner")

db.run("UPDATE users SET role='admin' WHERE id=3")            # on retire le propriétaire pour tester l'inscription
config.OWNER_EMAIL = "new@example.org"
check("inscription avec OWNER_EMAIL, sans propriétaire : owner", signup("new@example.org", "newboss")["role"] == "owner")
check("inscription avec une autre adresse : simple utilisateur", signup("adm2@example.org", "adm2")["role"] == "user")
config.ADMIN_EMAILS = ("adm3@example.org",)
check("inscription avec ADMIN_EMAILS : admin", signup("adm3@example.org", "adm3")["role"] == "admin")
db.run("UPDATE users SET role='admin' WHERE id=(SELECT id FROM users WHERE email='new@example.org')")
db.run("UPDATE users SET role='owner' WHERE id=3")
config.OWNER_EMAIL = "boss@example.org"
owner, admin, mod, alice = (accounts.get_user(i) for i in (3, 2, 7, 1))
check("pseudo réservé autorisé pour l'adresse du propriétaire", accounts.check_pseudo("admin", "boss@example.org") is None)

# ── Rôles : seul le propriétaire ──
def forbidden(fn, *a):
    try:
        fn(*a)
    except AccountError as e:
        return e.key == "err.forbidden"
    return False


check("owner : alice => vip", accounts.set_role(owner, 1, "vip") is None and accounts.get_user(1)["role"] == "vip")
check("owner : un admin => moderator", accounts.set_role(owner, 2, "moderator") is None and accounts.get_user(2)["role"] == "moderator")
accounts.set_role(owner, 2, "admin")
admin = accounts.get_user(2)
check("admin ne change aucun rôle", forbidden(accounts.set_role, admin, 1, "user"))
check("owner ne change pas son propre rôle", forbidden(accounts.set_role, owner, 3, "user"))
check("personne ne devient owner par l'API", forbidden(accounts.set_role, owner, 1, "owner"))
check("jamais « guest » en rôle assigné", forbidden(accounts.set_role, owner, 1, "guest"))
check("pas de rôle sur un invité", forbidden(accounts.set_role, owner, 4, "user"))
check("rôle inconnu refusé", forbidden(accounts.set_role, owner, 1, "root"))

# ── Modération par niveaux ──
check("admin ne bannit pas le propriétaire", forbidden(accounts.ban, admin, 3))
check("admin ne supprime pas le propriétaire", forbidden(accounts.delete_user, admin, 3))
check("admin bannit un utilisateur", accounts.ban(admin, 1, "spam") is None and accounts.get_user(1)["banned"] == 1)
check("owner lève le bannissement", accounts.unban(owner, 1) is None)
check("owner bannit un admin", accounts.ban(owner, 2, "test") is None)
accounts.unban(owner, 2)
check("nul ne peut bannir le propriétaire", forbidden(accounts.ban, owner, 3) and forbidden(accounts.ban, admin, 3))
check("modérateur ne supprime personne", forbidden(accounts.delete_user, mod, 1))
check("admin gère les e-mails bannis", accounts.list_banned_emails() == [] and accounts.unban_email(admin, "x@y.fr") is None)
check("modérateur : pas d'e-mails bannis", forbidden(accounts.unban_email, mod, "x@y.fr"))

# ── API : /me, invités, liste sans invités ──
H = {"X-Server-Secret": "s" * 40}
api = app.test_client()


def token(uid):
    r = api.post("/api/exchange", headers=H, json={"code": accounts.issue_exchange_code(uid)})
    assert r.status_code == 200, r.get_json()
    return dict(H, Authorization="Bearer " + r.json["access_token"])


T = {name: token(uid) for name, uid in (("owner", 3), ("admin", 2), ("mod", 7), ("user", 1))}
check("/api/me renvoie « owner »", api.get("/api/me", headers=T["owner"]).json["user"]["role"] == "owner")
g = lambda who, days="1": api.get(f"/api/admin/guests?days={days}", headers=T[who])  # noqa: E731
check("invités : un simple utilisateur est refusé", g("user").status_code == 403)
r = g("mod")
check("invités : le modérateur voit les nombres (avec e-mail = non compté)", r.status_code == 200 and r.json == {"total": 2, "inactive": 1})
check("invités : réponse sans e-mail ni pseudo", set(r.json) == {"total", "inactive"})
check("invités : days invalide refusé", g("admin", "0").status_code == 400 and g("admin", "abc").status_code == 400)
check("purge : modérateur refusé", api.post("/api/admin/guests/purge", headers=T["mod"], json={"days": 1}).status_code == 403)
check("purge : days absent refusé", api.post("/api/admin/guests/purge", headers=T["admin"], json={}).status_code == 400)
r = api.post("/api/admin/guests/purge", headers=T["admin"], json={"days": 1})
check("purge : seul l'invité inactif sans e-mail est supprimé", r.status_code == 200 and r.json == {"deleted": 1})
left = [x["id"] for x in db.many("SELECT id FROM users WHERE role='guest' ORDER BY id")]
check("l'invité actif et celui qui a un e-mail restent", left == [5, 6])
check("son jeton a disparu avec lui (cascade)", db.one("SELECT 1 FROM access_tokens WHERE token_hash='t1'") is None)
check("rien de plus à purger", api.post("/api/admin/guests/purge", headers=T["owner"], json={"days": 1}).json == {"deleted": 0})
users = api.get("/api/admin/users?limit=50", headers=T["mod"]).json["users"]
check("liste des comptes avec invités par défaut", any(u["base_role"] == "guest" for u in users))
users = api.get("/api/admin/users?limit=50&exclude_guests=1", headers=T["mod"]).json["users"]
check("liste sans invités avec exclude_guests=1", users and not any(u["base_role"] == "guest" for u in users))
check("e-mails bannis : admin oui, modérateur non", api.get("/api/admin/banned-emails", headers=T["admin"]).status_code == 200
      and api.get("/api/admin/banned-emails", headers=T["mod"]).status_code == 403)
check("API : seul l'owner change un rôle", api.post("/api/admin/users/1/role", headers=T["admin"], json={"role": "user"}).status_code == 403
      and api.post("/api/admin/users/1/role", headers=T["owner"], json={"role": "user"}).status_code == 200)
check("API : personne ne devient owner", api.post("/api/admin/users/1/role", headers=T["owner"], json={"role": "owner"}).status_code == 403)
print(f"\n{passed} vérifications réussies")
