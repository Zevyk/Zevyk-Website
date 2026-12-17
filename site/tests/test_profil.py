# coding: utf-8
"""Test du service « profil » et de la sidebar (avatar, lien « Mon profil », bouton de fermeture) : PythonAnywhere est simulé
au niveau du transport (le vrai client core/pa.py est utilisé). Lancer : python tests/test_profil.py"""
import html
import os
import re
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40,
                  LOCAL_SECRET="l" * 40, DEFAULT_LANG="fr")
os.makedirs(os.path.join(tmp, "data", "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
shutil.copytree(os.path.join(HOME, "services", "profil"), os.path.join(os.environ["HOME_SERVICES_DIR"], "profil"),
                ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, pa, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("profil")
assert svc is not None and svc.port == 5130 and svc.access == "user" and svc.nav is False

WEBP = b"RIFF\x1a\x00\x00\x00WEBPVP8 "
# id -> compte simulé sur PythonAnywhere
PA = {
    2: dict(pseudo="kiwi", role="user", bio="Salut <script>alert(1)</script>", public=False, avatar=7),
    4: dict(pseudo="orion", role="admin", bio="", public=False, avatar=0),
    8: dict(pseudo="echo", role="user", bio="Hello", public=True, avatar=0),
    9: dict(pseudo="Guest-1", role="guest", bio="", public=False, avatar=0),
}
ACCOUNTS = {"kiwi": (2, "user", 7), "orion": (4, "admin", None), "echo": (8, "user", None), "guest": (9, "guest", None)}
state = {"down": False, "profile_calls": 0, "avatar_calls": 0}


def viewer_of(headers):
    token = headers.get("Authorization", "")[7:]
    return ACCOUNTS.get(token) and PA[ACCOUNTS[token][0]] | {"id": ACCOUNTS[token][0]}


def visible(viewer, uid):
    return viewer["id"] == uid or viewer["role"] in ("admin", "owner") or PA[uid]["public"]


def fake_transport(method, path, headers, body, timeout):
    if state["down"]:
        raise pa.PAUnavailable("down")
    m = re.match(r"^/api/users/(\d+)/profile$", path)
    viewer = viewer_of(headers)
    assert m and viewer and headers["X-Server-Secret"] == "s" * 40
    state["profile_calls"] += 1
    uid = int(m.group(1))
    if uid not in PA or PA[uid]["role"] == "guest":
        return 404, {"error": "err.not_found"}
    p = PA[uid]
    out = {"id": uid, "pseudo": p["pseudo"], "visible": visible(viewer, uid), "public": p["public"], "self": viewer["id"] == uid}
    if out["visible"]:
        out.update(role=p["role"], bio=p["bio"], avatar=p["avatar"] or None)
    return 200, {"profile": out}


def fake_raw(method, path, headers, timeout):
    if state["down"]:
        raise pa.PAUnavailable("down")
    m = re.match(r"^/api/users/(\d+)/avatar$", path)
    viewer = viewer_of(headers)
    assert m and viewer
    state["avatar_calls"] += 1
    uid = int(m.group(1))
    if uid not in PA or not PA[uid]["avatar"] or not visible(viewer, uid):
        return 404, b""
    return 200, WEBP


pa.transport, pa.raw_transport = fake_transport, fake_raw
USERS = {sid: auth.User.from_api({"id": i, "pseudo": sid, "role": role, "base_role": role, "is_guest": role == "guest", "lang": "fr",
                                  "avatar": av, "terms_ok": True}) for sid, (i, role, av) in ACCOUNTS.items()}
USERS["banni"] = auth.User.from_api({"id": 10, "pseudo": "banni", "role": "banned", "base_role": "user", "banned": True, "terms_ok": True})
sessions.get = lambda sid: types.SimpleNamespace(user=USERS.get(sid), token=sid) if sid in USERS else None
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


K, O, E, G, B = (client(x) for x in ("kiwi", "orion", "echo", "guest", "banni"))
ok = fail = 0


def check(label, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("ÉCHEC :", label)


def text(r):
    return r.get_data(as_text=True)


# ── accès ──
check("invité : pas d'accès au service", G.get("/2").status_code == 403)
check("banni : pas d'accès", B.get("/2").status_code == 403)
r = K.get("/")
check("« / » renvoie vers son propre profil", r.status_code == 302 and r.headers["Location"].endswith("/2"))

# ── profil privé ──
r = K.get("/2")
t = text(r)
check("titulaire : voit son profil privé (pseudo, description échappée, photo, rôle)",
      r.status_code == 200 and "<h1>kiwi</h1>" in t and "Salut &lt;script&gt;alert(1)&lt;/script&gt;" in t and "<script>alert(1)" not in t
      and "/avatar/2?v=7" in t and "Utilisateur" in t)
check("titulaire : note « ton profil est privé » + lien de modification", "Ton profil est privé" in t and "/account?open=profile" in t)
check("page : jamais mise en cache", r.headers["Cache-Control"] == "no-store")
t = text(E.get("/2"))
check("autre membre : seulement le pseudo + « profil privé »", "<h1>kiwi</h1>" in t and "Ce profil est privé." in t and "Salut" not in t and '<p class="pf-bio">' not in t
      and "/avatar/2" not in t.split('<main class="content">')[1])
t = text(O.get("/2"))
check("admin : voit le profil privé avec une note", "Salut &lt;script&gt;" in t and "tu le vois parce que tu es admin" in t)
# ── profil public ──
t = text(K.get("/8"))
check("profil public : visible par un membre, sans note ni lien de modification", "<h1>echo</h1>" in t and "Hello" in t and "profil est privé" not in t and "Modifier mon profil" not in t)
check("profil introuvable : 404", K.get("/999").status_code == 404 and "n'existe pas" in html.unescape(text(K.get("/999"))))
check("compte invité : introuvable", K.get("/9").status_code == 404)
state["down"] = True
r = K.get("/8")
check("PA injoignable : 503 avec message", r.status_code == 503 and "momentanément indisponible" in text(r))
state["down"] = False

# ── photo ──
state["avatar_calls"] = 0
r = K.get("/avatar/2?v=7")
check("sa photo : WebP, cache navigateur 1 jour", r.status_code == 200 and r.mimetype == "image/webp" and r.data == WEBP and r.headers["Cache-Control"] == "private, max-age=86400")
K.get("/avatar/2?v=7")
check("sa photo : gardée en mémoire (un seul appel à PA)", state["avatar_calls"] == 1)
K.get("/avatar/2?v=8")
check("nouvelle version = nouvel appel à PA", state["avatar_calls"] == 2)
r = E.get("/avatar/2")
check("photo d'un profil privé : 404 pour un autre membre", r.status_code == 404)
check("photo d'un profil privé : visible par un admin", O.get("/avatar/2").status_code == 200)
PA[2]["public"] = True
before = state["avatar_calls"]
r = E.get("/avatar/2")
E.get("/avatar/2")
check("photo d'un profil public : visible, cache court, pas de copie en mémoire", r.status_code == 200 and r.headers["Cache-Control"] == "private, max-age=300" and state["avatar_calls"] == before + 2)
PA[2]["public"] = False
check("sans photo : 404", K.get("/avatar/8").status_code == 404)
state["down"] = True
check("PA injoignable : 502", E.get("/avatar/2").status_code == 502)
check("sa photo reste servie même si PA est injoignable (déjà en mémoire)", K.get("/avatar/2?v=7").status_code == 200)
state["down"] = False

# ── sidebar ──
t = text(K.get("/2"))
side = t.split("</aside>")[0]
check("sidebar : avatar avec la photo", 'class="av"' in side and re.search(r'<img src="/s/kiwi/profil/avatar/2\?v=7"', side) is not None)
check("sidebar : lien « Mon profil »", re.search(r'href="/s/kiwi/profil/2">Mon profil', side) is not None)
check("sidebar : « Conditions d'utilisation » sur sa propre ligne, centré", 'class="side-terms"' in side)
check("sidebar : bouton pour fermer", 'class="icon-btn sidebar-close" data-toggle-sidebar aria-label="Fermer le menu"' in side)
side = text(E.get("/2")).split("</aside>")[0]
check("sidebar sans photo : initiale seule", '<span class="av">E</span>' in side)
check("auth : version de la photo lue depuis PA", USERS["kiwi"].avatar == 7 and USERS["echo"].avatar is None)
check("auth : valeurs invalides ignorées", all(auth.User.from_api({"id": 1, "pseudo": "x", "avatar": v}).avatar is None for v in ("x", -3, 0, None, 1.5)))

# ── client PA ──
check("pa.profile : None si introuvable", pa.profile("kiwi", 999) is None)
check("pa.profile : profil complet", pa.profile("kiwi", 2)["bio"].startswith("Salut"))
check("pa.avatar : None si pas de photo", pa.avatar("echo", 8) is None)
pa.transport = lambda *a, **k: (500, {})
try:
    pa.profile("kiwi", 2)
    check("pa.profile : erreur serveur levée", False)
except pa.PAUnavailable:
    check("pa.profile : erreur serveur levée", True)
pa.transport = fake_transport

# ── fichiers ──
for f in ("static/profil.css", "templates/profile.html"):
    check("fichier présent : " + f, os.path.isfile(os.path.join(HOME, "services", "profil", f)))
import json  # noqa: E402
LANG = os.path.join(HOME, "lang")
fr = json.load(open(os.path.join(LANG, "manual", "fr", "profil.json"), encoding="utf-8"))
en = json.load(open(os.path.join(LANG, "en", "profil.json"), encoding="utf-8"))
check("textes : mêmes clés en français et en anglais", fr.keys() == en.keys())
core = [json.load(open(os.path.join(LANG, layer, "common.json"), encoding="utf-8"))["core"] for layer in (os.path.join("manual", "fr"), "en")]
check("cœur : « fermer le menu » et « mon profil » traduits", all("close_menu" in c and "my_profile" in c for c in core))

print(f"{ok} vérifications réussies, {fail} échec(s).")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
