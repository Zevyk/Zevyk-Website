# coding: utf-8
"""Profils : description, visibilité, photo (recadrage, ré-encodage), API pour le serveur maison, page « Mon compte ».
Lancer : python test/test_profile.py"""
import base64
import io
import os
import sqlite3
import sys
import tempfile
import time

tmp = tempfile.mkdtemp()
DATA = os.path.join(tmp, "data")
os.environ.update(HUB_DATA_DIR=DATA, HUB_ENV_FILE=os.path.join(tmp, ".env"), SECRET_KEY="k" * 40, SERVER_SECRET="s" * 40)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask  # noqa: E402
from PIL import Image  # noqa: E402

from hub import accounts, api, config, db, web  # noqa: E402

passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1


# ── Une base « d'avant » : sans les colonnes du profil ──
os.makedirs(DATA)
old = sqlite3.connect(os.path.join(DATA, "hub.sqlite"))
old.execute("""CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, pseudo TEXT NOT NULL, pseudo_key TEXT NOT NULL UNIQUE,
  password_hash TEXT, role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('guest','user','vip','moderator','admin','owner')),
  banned INTEGER NOT NULL DEFAULT 0, ban_reason TEXT NOT NULL DEFAULT '', banned_at REAL, ban_until REAL, lang TEXT, theme TEXT, fx TEXT,
  terms_version TEXT, terms_at REAL, session_version INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, last_seen REAL NOT NULL)""")
old.execute("INSERT INTO users(id,email,pseudo,pseudo_key,role,created_at,last_seen) VALUES(1,'old@example.org','vieux','vieux','user',1,1)")
old.commit()
old.close()
con = db.connect()
cols = [r[1] for r in con.execute("PRAGMA table_info(users)")]
row = con.execute("SELECT * FROM users WHERE id=1").fetchone()
con.close()
check("migration : colonnes du profil ajoutées", all(c in cols for c in ("bio", "profile_public", "avatar_v")))
check("migration : compte existant intact, privé par défaut, sans photo", row["pseudo"] == "vieux" and row["profile_public"] == 0 and row["avatar_v"] == 0 and row["bio"] == "")

NOW = time.time()


def mk(uid, pseudo, role="user", banned=0):
    db.run("INSERT INTO users(id,email,pseudo,pseudo_key,role,banned,terms_version,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?)",
           (uid, None if role == "guest" else pseudo + "@example.org", pseudo, pseudo.lower(), role, banned, config.TERMS_VERSION, NOW, NOW))
    return accounts.get_user(uid)


kiwi, nova, orion, boss, guest, mango = (mk(2, "kiwi"), mk(3, "nova", "moderator"), mk(4, "orion", "admin"), mk(5, "boss", "owner"),
                                         mk(6, "Guest-1", "guest"), mk(7, "mango", "user", banned=1))
other = mk(8, "echo")


def png_url(size=(600, 300), color=(200, 30, 30), fmt="PNG", mime="png"):
    im = Image.new("RGB", size, color)
    im.paste((30, 30, 200), (0, 0, size[0] // 2, size[1]))          # moitié gauche bleue, moitié droite rouge
    buf = io.BytesIO()
    im.save(buf, fmt)
    return "data:image/%s;base64,%s" % (mime, base64.b64encode(buf.getvalue()).decode())


def err(fn, *a):
    try:
        fn(*a)
    except accounts.AccountError as e:
        return e.key
    return None


# ── Description ──
check("description : texte nettoyé (espaces, lignes vides, contrôles)", accounts.clean_bio("  Salut \x00 toi \r\n\r\n\r\n  ça va  ") == "Salut toi\n\nça va")
check("description : 160 caractères acceptés", len(accounts.clean_bio("x" * 160)) == 160)
check("description : 161 refusés", err(accounts.clean_bio, "x" * 161) == "err.bio_too_long")
check("description : 5 lignes refusées", err(accounts.clean_bio, "a\nb\nc\nd\ne") == "err.bio_too_long")
check("description : vide acceptée", accounts.clean_bio("   ") == "")
check("invité : pas de profil", err(accounts.set_profile, 6, "x", True) == "err.forbidden")
accounts.set_profile(2, "Je passe mon temps sur Games.", False)
check("profil enregistré (privé)", accounts.get_user(2)["bio"].startswith("Je passe") and accounts.get_user(2)["profile_public"] == 0)

# ── Visibilité ──
p = accounts.profile_for(other, 2)
check("privé : un membre ne voit que le pseudo", p == {"id": 2, "pseudo": "kiwi", "visible": False, "public": False, "self": False})
check("privé : le propriétaire du profil le voit", accounts.profile_for(kiwi, 2)["visible"] and accounts.profile_for(kiwi, 2)["bio"].startswith("Je passe"))
check("privé : admin et owner le voient", accounts.profile_for(orion, 2)["visible"] and accounts.profile_for(boss, 2)["visible"])
check("privé : un modérateur ne le voit pas", not accounts.profile_for(nova, 2)["visible"])
accounts.set_profile(2, "Je passe mon temps sur Games.", True)
check("public : visible par un autre membre", accounts.profile_for(other, 2)["visible"] and accounts.profile_for(other, 2)["role"] == "user")
check("compte invité : introuvable", err(accounts.profile_for, kiwi, 6) == "err.not_found")
check("compte inexistant : introuvable", err(accounts.profile_for, kiwi, 999) == "err.not_found")
accounts.set_profile(7, "banni", True)
check("banni : invisible pour un membre, visible pour un admin", not accounts.profile_for(other, 7)["visible"] and accounts.profile_for(orion, 7)["role"] == "banned")

# ── Photo ──
check("photo : invité refusé", err(accounts.set_avatar, 6, png_url()) == "err.forbidden")
check("photo : n'est pas une image (texte)", err(accounts.set_avatar, 2, "data:image/png;base64,bm9uCg==") == "err.avatar_bad")
check("photo : SVG refusé", err(accounts.set_avatar, 2, "data:image/svg+xml;base64,PHN2Zy8+") == "err.avatar_bad")
check("photo : pas une URL de données", err(accounts.set_avatar, 2, "http://exemple.org/a.png") == "err.avatar_bad")
check("photo : base64 invalide", err(accounts.set_avatar, 2, "data:image/png;base64,@@@") == "err.avatar_bad")
check("photo : trop lourde", err(accounts.set_avatar, 2, "data:image/png;base64," + "A" * 400_001) == "err.avatar_too_big")
check("photo : rien enregistré après les refus", accounts.get_user(2)["avatar_v"] == 0 and accounts.avatar_bytes(2) is None)
accounts.set_avatar(2, png_url())
im = Image.open(io.BytesIO(accounts.avatar_bytes(2)))
check("photo : ré-encodée en WebP 256×256", im.format == "WEBP" and im.size == (256, 256))
px = im.convert("RGB")
check("photo : recadrage carré centré (gauche bleue, droite rouge)", px.getpixel((10, 128))[2] > 150 and px.getpixel((245, 128))[0] > 150)
v1 = accounts.get_user(2)["avatar_v"]
check("photo : version enregistrée", v1 > 0 and accounts.public_user(accounts.get_user(2))["avatar"] == v1)
accounts.set_avatar(2, png_url(color=(10, 200, 10), fmt="JPEG", mime="jpeg"))
check("photo : remplacée (nouvelle version)", accounts.get_user(2)["avatar_v"] > v1)
check("photo : visible par un autre membre si profil public", accounts.avatar_for(other, 2) is not None)
accounts.set_profile(2, "x", False)
check("photo : cachée aux autres si profil privé", accounts.avatar_for(other, 2) is None and accounts.avatar_for(kiwi, 2) is not None and accounts.avatar_for(orion, 2) is not None)
accounts.clear_avatar(2)
check("photo retirée : fichier supprimé, version 0", accounts.avatar_bytes(2) is None and accounts.get_user(2)["avatar_v"] == 0 and accounts.public_user(accounts.get_user(2))["avatar"] is None)
accounts.set_avatar(8, png_url())
f8 = accounts._avatar_file(8)
check("photo de echo présente", os.path.isfile(f8))
accounts.delete_user(orion, 8)
check("suppression du compte : photo effacée", not os.path.exists(f8))
accounts.set_avatar(3, png_url())
f3 = accounts._avatar_file(3)
db.run("UPDATE users SET password_hash=? WHERE id=3", (accounts.generate_password_hash("motdepasse-long"),))
accounts.delete_account(3, "motdepasse-long")
check("compte supprimé par son titulaire : photo effacée", not os.path.exists(f3))
nova = mk(3, "nova", "moderator")

# ── API pour le serveur maison ──
app = Flask("hub", root_path=config.PKG)          # un dossier sans __init__.py : le chemin racine est donné à la main
app.secret_key = config.SECRET_KEY
app.register_blueprint(web.bp)
app.register_blueprint(api.bp, url_prefix="/api")


def token(uid):
    code = accounts.issue_exchange_code(uid)
    return accounts.redeem_exchange_code(code)[0]


def get(path, tok=None, secret=True):
    h = {"X-Server-Secret": config.SERVER_SECRET} if secret else {}
    if tok:
        h["Authorization"] = "Bearer " + tok
    return app.test_client().get(path, headers=h)


accounts.set_profile(2, "Salut", True)
accounts.set_avatar(2, png_url())
mk(8, "echo")
T = {name: token(i) for name, i in (("kiwi", 2), ("echo", 8), ("orion", 4), ("nova", 3))}
r = get("/api/users/2/profile", T["echo"])
check("API : profil public lu par un membre", r.status_code == 200 and r.get_json()["profile"]["visible"] and r.get_json()["profile"]["bio"] == "Salut")
check("API : secret serveur obligatoire", get("/api/users/2/profile", T["echo"], secret=False).status_code == 401)
check("API : jeton obligatoire", get("/api/users/2/profile").status_code == 401)
check("API : compte inexistant = 404", get("/api/users/999/profile", T["echo"]).status_code == 404)
r = get("/api/users/2/avatar", T["echo"])
check("API : photo servie en WebP", r.status_code == 200 and r.mimetype == "image/webp" and Image.open(io.BytesIO(r.data)).size == (256, 256))
accounts.set_profile(2, "Salut", False)
pr = get("/api/users/2/profile", T["echo"]).get_json()["profile"]
check("API : profil privé = pseudo seulement", pr["visible"] is False and "bio" not in pr and "avatar" not in pr)
check("API : photo d'un profil privé = 404", get("/api/users/2/avatar", T["echo"]).status_code == 404)
check("API : admin lit le profil privé et sa photo", get("/api/users/2/profile", T["orion"]).get_json()["profile"]["bio"] == "Salut" and get("/api/users/2/avatar", T["orion"]).status_code == 200)
check("API : le titulaire lit son profil privé", get("/api/users/2/profile", T["kiwi"]).get_json()["profile"]["self"] is True)
check("API : /me contient la version de la photo", app.test_client().get("/api/me", headers={"X-Server-Secret": config.SERVER_SECRET, "Authorization": "Bearer " + T["kiwi"]}).get_json()["user"]["avatar"] > 0)

# ── Page « Mon compte » ──
def login(c, uid):
    row = accounts.get_user(uid)
    with c.session_transaction() as s:
        s["uid"], s["sv"], s["csrf"] = uid, row["session_version"], "csrf-test"


def post(c, **data):
    data.update(_csrf="csrf-test")
    return c.post("/account", data=data)


c = app.test_client()
login(c, 2)
page = c.get("/account").get_data(as_text=True)
check("compte : section Profil en menu déroulant", 'class="opt"' in page and 'id="pf-crop"' in page and "avatar.js" in page and 'name="private"' in page and "checked" in page.split('name="private"')[1][:60])
i_prof, i_lang = page.index('id="pf-crop"'), page.index("account.section_lang" if False else 'name="action" value="lang"')
check("compte : la section Profil est tout en haut, avant la langue", i_prof < i_lang)
prof_block = page[page.index('<details class="opt"'):page.index("</details>")]
check("compte : le pseudo se change dans la section Profil", 'name="action" value="pseudo"' in prof_block and prof_block.count('name="action" value="pseudo"') == 1)
check("compte : pas de section Pseudo à part pour un membre", page.count('name="action" value="pseudo"') == 1)
r = post(c, action="pseudo", pseudo="kiwi2")
check("compte : changer le pseudo rouvre la section Profil", r.status_code == 302 and "open=profile" in r.headers["Location"] and accounts.get_user(2)["pseudo"] == "kiwi2")
post(c, action="pseudo", pseudo="kiwi")
r = post(c, action="profile", bio="Nouvelle description")
check("compte : enregistre sans « privé » coché = public", r.status_code == 302 and "open=profile" in r.headers["Location"] and accounts.get_user(2)["profile_public"] == 1 and accounts.get_user(2)["bio"] == "Nouvelle description")
post(c, action="profile", bio="Encore", private="1")
check("compte : « privé » coché = privé", accounts.get_user(2)["profile_public"] == 0)
post(c, action="profile", bio="x" * 161, private="1")
check("compte : description trop longue refusée", accounts.get_user(2)["bio"] == "Encore")
r = post(c, action="avatar", avatar=png_url((300, 300)))
check("compte : envoie la photo recadrée", r.status_code == 302 and accounts.get_user(2)["avatar_v"] > 0)
r = c.get("/account/avatar")
check("compte : aperçu de sa photo", r.status_code == 200 and r.mimetype == "image/webp")
check("compte : CSRF obligatoire", c.post("/account", data={"action": "profile", "bio": "pirate"}).status_code == 400 and accounts.get_user(2)["bio"] == "Encore")
post(c, action="avatar_remove")
check("compte : retire la photo", accounts.get_user(2)["avatar_v"] == 0 and c.get("/account/avatar").status_code == 404)
g = app.test_client()
login(g, 6)
gp = g.get("/account").get_data(as_text=True)
check("compte invité : pas de section Profil, mais le pseudo reste modifiable", 'id="pf-crop"' not in gp and gp.count('name="action" value="pseudo"') == 1)
check("compte invité : action refusée", (post(g, action="profile", bio="x"), accounts.get_user(6)["bio"] == "")[1])
check("photo : sans connexion, 302", app.test_client().get("/account/avatar").status_code == 302)

print(f"{passed} vérifications réussies.")
