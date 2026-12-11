# coding: utf-8
"""Test du service cloud (sans réseau, sans PythonAnywhere : la session est simulée).
Lancer : python tests/test_cloud.py"""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40,
                  LOCAL_SECRET="l" * 40, DEFAULT_LANG="fr")
os.makedirs(os.path.join(tmp, "data", "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
for name in ("accueil", "cloud"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, i18n, pa, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("cloud")
assert svc is not None and svc.port == 5500

USERS = {}


def make_user(uid, role, guest=False):
    return auth.User(id=uid, pseudo=f"u{uid}", email=None, role=role, base_role=role, is_guest=guest, lang="fr", theme=None,
                     banned=False, ban_reason="", terms_ok=True)


sessions.get = lambda sid: types.SimpleNamespace(user=USERS.get(sid), token="tok") if sid in USERS else None
pa.admin = lambda token, method, path, body=None: {"users": [
    {"id": 1, "pseudo": "u1", "role": "user", "base_role": "user"}, {"id": 2, "pseudo": "u2", "role": "vip", "base_role": "vip"},
    {"id": 9, "pseudo": "inv", "role": "guest", "base_role": "guest"}]}
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


USERS.update(a=make_user(1, "user"), b=make_user(3, "user"), v=make_user(2, "vip"), adm=make_user(4, "admin"), g=make_user(9, "guest", True))
A, B, V, ADM, G = (client(x) for x in ("a", "b", "v", "adm", "g"))
ok = fail = 0


def check(label, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("ÉCHEC :", label)


def jpost(c, url, data=None, method="post"):
    return getattr(c, method)(url, data=json.dumps(data if data is not None else {}), content_type="application/json")


def upload(c, name, data, parent=0):
    r = jpost(c, "/api/upload/start", {"parent": parent, "name": name, "size": len(data)})
    if r.status_code != 200:
        return r
    uid = r.get_json()["id"]
    for off in range(0, len(data), 1024 * 1024):
        rr = c.put(f"/api/upload/{uid}/{off}", data=data[off:off + 1024 * 1024], content_type="application/octet-stream")
        assert rr.status_code == 200, rr.get_json()
    return jpost(c, f"/api/upload/{uid}/finish")


# invité : page d'inscription, aucune API
r = G.get("/")
check("invité : page inscription", r.status_code == 200 and b"/register" in r.data)
check("invité : API refusée", G.get("/api/list").status_code == 403)
check("user : page cloud", A.get("/").status_code == 200 and b'id="cloud"' in A.get("/").data)

# dossiers, envoi (3 Mo = plusieurs morceaux), liste, téléchargement
check("dossier créé", jpost(A, "/api/folder", {"parent": 0, "name": "Photos"}).status_code == 200)
check("doublon refusé", jpost(A, "/api/folder", {"parent": 0, "name": "photos"}).status_code == 409)
check("nom invalide", jpost(A, "/api/folder", {"parent": 0, "name": "a/b"}).status_code == 400)
folder = [i for i in A.get("/api/list").get_json()["items"] if i["name"] == "Photos"][0]["id"]
blob = os.urandom(3 * 1024 * 1024 + 123)
r = upload(A, "gros.bin", blob, folder)
check("envoi par morceaux", r.status_code == 200)
fid = r.get_json()["id"]
check("téléchargement identique", A.get(f"/api/file/{fid}").data == blob)
lst = A.get(f"/api/list?parent={folder}").get_json()
check("chemin complet", [p["name"] for p in lst["path"]] == ["Photos"] and lst["items"][0]["name"] == "gros.bin")
check("quota affiché", lst["used"] == len(blob) and lst["quota"] == 1024 ** 3)
check("doublon d'envoi renommé", jpost(A, "/api/upload/start", {"parent": folder, "name": "x", "size": 1}).status_code == 200)
r2 = upload(A, "gros.bin", b"abc", folder)
names = [i["name"] for i in A.get(f"/api/list?parent={folder}").get_json()["items"]]
check("renommage auto", "gros (1).bin" in names)
check("mauvais offset", A.put("/api/upload/" + jpost(A, "/api/upload/start", {"parent": 0, "name": "o", "size": 10}).get_json()["id"] + "/5",
                              data=b"12345", content_type="application/octet-stream").status_code == 409)

# isolation entre comptes
check("autre compte : 404 fichier", B.get(f"/api/file/{fid}").status_code == 404)
check("autre compte : 404 dossier", B.get(f"/api/list?parent={folder}").status_code == 404)
check("autre compte : rien à renommer", jpost(B, "/api/rename", {"id": fid, "name": "x"}).status_code == 404)
check("autre compte : liste vide", B.get("/api/list").get_json()["items"] == [])

# quota : 1 Go par défaut, vip illimité, admin modifie
check("quota dépassé refusé", jpost(B, "/api/upload/start", {"parent": 0, "name": "big", "size": 2 * 1024 ** 3}).status_code == 413)
check("vip illimité", V.get("/api/list").get_json()["quota"] is None and jpost(V, "/api/upload/start", {"parent": 0, "name": "big", "size": 50 * 1024 ** 3}).status_code == 200)
check("user ne voit pas les quotas", A.get("/api/quotas").status_code == 403)
q = ADM.get("/api/quotas").get_json()
check("liste quotas sans invités", [u["id"] for u in q["users"]] == [1, 2] and q["users"][0]["quota"] == 1024 ** 3 and q["users"][1]["unlimited"])
check("admin change le quota", jpost(ADM, "/api/quotas/3", {"gb": 0.001}).status_code == 200)
check("nouveau quota appliqué", jpost(B, "/api/upload/start", {"parent": 0, "name": "x", "size": 2 * 1024 * 1024}).status_code == 413)
check("quota remis par défaut", jpost(ADM, "/api/quotas/3", {"gb": None}).status_code == 200 and jpost(B, "/api/upload/start", {"parent": 0, "name": "y", "size": 2 * 1024 * 1024}).status_code == 200)

# déplacer, corbeille, restaurer
sub = jpost(A, "/api/folder", {"parent": folder, "name": "2026"}).get_json()["id"]
check("déplacement dans soi-même refusé", jpost(A, "/api/move", {"id": folder, "parent": sub}).status_code == 400)
check("déplacement ok", jpost(A, "/api/move", {"id": fid, "parent": sub}).status_code == 200)
check("chemin à 2 niveaux", [p["name"] for p in A.get(f"/api/list?parent={sub}").get_json()["path"]] == ["Photos", "2026"])
check("recherche", [i["name"] for i in A.get("/api/list?q=gros").get_json()["items"]][0].startswith("gros"))
jpost(A, "/api/trash", {"id": folder})
check("dossier à la corbeille inaccessible", A.get(f"/api/list?parent={sub}").status_code == 404)
check("quota inclut la corbeille", A.get("/api/list").get_json()["used"] >= len(blob))
check("corbeille listée", [i["name"] for i in A.get("/api/trash").get_json()["items"]] == ["Photos"])
check("restauration", jpost(A, "/api/restore", {"id": folder}).status_code == 200 and A.get(f"/api/list?parent={sub}").status_code == 200)

# partage avec mot de passe + dossier en zip
tok = jpost(A, "/api/share", {"id": fid, "days": 7, "password": "secret"}).get_json()["token"]
info = B.get(f"/api/shared/{tok}").get_json()
check("partage visible, verrouillé", info["name"] == "gros.bin" and info["locked"])
check("mauvais mot de passe", jpost(B, f"/api/shared/{tok}/unlock", {"password": "non"}).status_code == 403)
tk = jpost(B, f"/api/shared/{tok}/unlock", {"password": "secret"}).get_json()["ticket"]
check("téléchargement partagé", B.get(f"/api/shared/{tok}/download?ticket={tk}").data == blob)
check("ticket falsifié refusé", B.get(f"/api/shared/{tok}/download?ticket=1.abc").status_code == 403)
# invité : seulement entrer un code et recevoir le fichier
check("invité : champ de code sur sa page", b'id="g-code"' in G.get("/").data)
check("invité : voit le partage", G.get(f"/api/shared/{tok}").get_json()["name"] == "gros.bin")
check("invité : mot de passe exigé", jpost(G, f"/api/shared/{tok}/unlock", {"password": "non"}).status_code == 403)
tg = jpost(G, f"/api/shared/{tok}/unlock", {"password": "secret"}).get_json()["ticket"]
check("invité : reçoit le fichier", G.get(f"/api/shared/{tok}/download?ticket={tg}").data == blob)
check("invité : ticket falsifié refusé", G.get(f"/api/shared/{tok}/download?ticket=1.abc").status_code == 403)
check("invité : code inconnu", G.get("/api/shared/nimporte").status_code == 404)
for label, call in (("liste", lambda: G.get("/api/list")), ("fichier", lambda: G.get(f"/api/file/{fid}")), ("partages", lambda: G.get("/api/shares")),
                    ("envoi", lambda: jpost(G, "/api/upload/start", {"parent": 0, "name": "x", "size": 1})),
                    ("dossier", lambda: jpost(G, "/api/folder", {"parent": 0, "name": "x"})),
                    ("créer partage", lambda: jpost(G, "/api/share", {"id": fid})), ("quotas", lambda: G.get("/api/quotas"))):
    check("invité : " + label + " refusé", call().status_code == 403)
tok2 = jpost(A, "/api/share", {"id": folder, "days": 1}).get_json()["token"]
tk2 = jpost(B, f"/api/shared/{tok2}/unlock", {"password": ""}).get_json()["ticket"]
z = zipfile.ZipFile(io.BytesIO(B.get(f"/api/shared/{tok2}/download?ticket={tk2}").data))
check("zip du dossier", "Photos/2026/gros.bin" in z.namelist())
jpost(A, "/api/share/stop", {"token": tok2})
check("partage arrêté", B.get(f"/api/shared/{tok2}").status_code == 404)
check("zip direct", zipfile.ZipFile(io.BytesIO(A.get(f"/api/zip/{folder}").data)).testzip() is None)

# fichiers servis sans risque
upload(A, "page.html", b"<script>alert(1)</script>")
hid = [i for i in A.get("/api/list").get_json()["items"] if i["name"] == "page.html"][0]["id"]
rr = A.get(f"/api/file/{hid}?inline=1")
check("html toujours en téléchargement", "attachment" in rr.headers["Content-Disposition"] and rr.mimetype == "application/octet-stream")
check("texte en aperçu sûr", A.get(f"/api/text/{hid}").get_json()["text"].startswith("<script>"))

# suppression définitive
before = A.get("/api/list").get_json()["used"]
jpost(A, "/api/trash", {"id": folder})
jpost(A, "/api/trash/empty")
after = A.get("/api/list").get_json()["used"]
check("suppression libère le quota", after < before and A.get("/api/trash").get_json()["items"] == [])

# préférence d'affichage
jpost(A, "/api/view", {"view": "grid"})
check("vue grille mémorisée", A.get("/api/list").get_json()["view"] == "grid" and B.get("/api/list").get_json()["view"] == "list")
check("vue invalide refusée", jpost(A, "/api/view", {"view": "x"}).status_code == 400)

shutil.rmtree(tmp, ignore_errors=True)
print(f"{ok} vérifications réussies, {fail} échec(s)")
sys.exit(1 if fail else 0)
