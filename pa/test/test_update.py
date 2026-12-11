# coding: utf-8
"""Test de la mise à jour, sans réseau : python test/test_update.py"""
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import zipfile

PA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PA)

import updater  # noqa: E402

spec = importlib.util.spec_from_file_location("pa_push", os.path.join(os.path.dirname(PA), "system", "pa_push.py"))
pa_push = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pa_push)

SECRET = "u" * 40
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


def make_site(tmp, version="v1", env=True):
    """Un faux dossier pa/ minimal mais importable (create_app existe)."""
    root = os.path.join(tmp, "pa")
    os.makedirs(os.path.join(root, "hub"))
    open(os.path.join(root, "hub", "__init__.py"), "w").write(f"VERSION = {version!r}\ndef create_app():\n    return object()\n")
    open(os.path.join(root, "wsgi.py"), "w").write("application = None\n")
    shutil.copy(os.path.join(PA, "updater.py"), os.path.join(root, "updater.py"))
    if env:
        open(os.path.join(root, ".env"), "w").write(f"UPDATE_SECRET={SECRET}\nX=1\n")
    return root


def zip_of(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def good_zip(version="v2", extra=None):
    files = {"hub/__init__.py": f"VERSION = {version!r}\ndef create_app():\n    return object()\n",
             "wsgi.py": "application = None\n",
             "updater.py": open(os.path.join(PA, "updater.py")).read(),
             ".env": f"UPDATE_SECRET={SECRET}\nX=2\n"}
    files.update(extra or {})
    return zip_of(files)


class Req:
    n = 0                                    # commun à tous les clients de test (la mémoire anti-rejeu l'est aussi)

    def __init__(self, app):
        self.app = app

    def call(self, method, path, body=b"", secret=SECRET, ts=None, sig=None):
        if ts is None:
            Req.n += 1                      # une seconde de plus à chaque appel : deux appels identiques ne sont jamais « rejoués »
            ts = int(time.time()) + Req.n
        ts = str(ts)
        sig = sig or pa_push.sign(secret, method, path, ts, hashlib.sha256(body).hexdigest())
        env = {"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
               "HTTP_X_UPDATE_TIME": ts, "HTTP_X_UPDATE_SIGNATURE": sig, "REMOTE_ADDR": "1.2.3.4"}
        out = {}

        def start(status, headers):
            out["status"] = int(status.split()[0])

        it = self.app(env, start)
        data = b"".join(it)
        if hasattr(it, "close"):
            it.close()
        return out["status"], json.loads(data.decode())


tmp = tempfile.mkdtemp()
root = make_site(tmp)
os.makedirs(os.path.join(root, "data"))
db = sqlite3.connect(os.path.join(root, "data", "hub.sqlite"))
db.execute("CREATE TABLE t(x)")
db.execute("INSERT INTO t VALUES (42)")
db.commit()
db.close()
reloads = []
inner_called = []
up = updater.wrap(lambda env, sr: inner_called.append(env["PATH_INFO"]) or (sr("200 OK", []), [b"x"])[1], root,
                  reload_fn=lambda project: reloads.append(project))
r = Req(up)

# ── Accès ──
st, d = r.call("GET", "/api/update/status")
check("status signé accepté", st == 200 and d["updater"] == updater.__version__ and d["loaded"] == "")
check("mauvaise signature refusée", r.call("GET", "/api/update/status", sig="0" * 64)[0] == 401)
check("secret différent refusé", r.call("GET", "/api/update/status", secret="z" * 40)[0] == 401)
check("horloge trop décalée refusée", r.call("GET", "/api/update/status", ts=int(time.time()) - 4000)[0] == 401)
ts0 = str(int(time.time()) + 7)      # ≠ de la seconde d'avant : sinon la signature serait identique (donc rejouée)
body0 = b""
sig0 = pa_push.sign(SECRET, "GET", "/api/update/status", ts0, hashlib.sha256(body0).hexdigest())
check("première utilisation de la signature ok", r.call("GET", "/api/update/status", ts=ts0, sig=sig0)[0] == 200)
check("rejeu de la même signature refusé", r.call("GET", "/api/update/status", ts=ts0, sig=sig0)[0] == 401)
check("méthode inconnue refusée", r.call("DELETE", "/api/update")[0] == 405)
sans = updater.wrap(lambda e, s: [b""], make_site(tempfile.mkdtemp(), env=False))
check("sans UPDATE_SECRET tout est désactivé", Req(sans).call("GET", "/api/update/status")[0] == 503)
env = {"REQUEST_METHOD": "GET", "PATH_INFO": "/login", "wsgi.input": io.BytesIO()}
up(env, lambda *a: None)
check("les autres routes passent à l'application", inner_called == ["/login"])

# ── Mises à jour refusées (rien ne doit changer) ──
def dirs():
    return sorted(n for n in os.listdir(tmp) if not n.endswith(".update.log"))   # le journal des refus, lui, grossit


before = dirs()
bad = {
    "pas un zip": b"nope",
    "fichier indispensable manquant": zip_of({"hub/__init__.py": "def create_app(): pass\n", "wsgi.py": "x=1\n"}),
    "chemin qui sort du dossier": good_zip(extra={"../evil.py": "x=1"}),
    "chemin absolu": good_zip(extra={"/tmp/evil.py": "x=1"}),
    "erreur de syntaxe": good_zip(extra={"hub/casse.py": "def (:\n"}),
    "l'application n'importe plus": zip_of({"hub/__init__.py": "raise RuntimeError('boum')\n", "wsgi.py": "x=1\n",
                                              "updater.py": open(os.path.join(PA, "updater.py")).read(),
                                              ".env": f"UPDATE_SECRET={SECRET}\n"}),
    ".env du zip sans UPDATE_SECRET": good_zip(extra={".env": "X=1\n"}),
    "la base ne s'ouvre pas avec le nouveau code (migration en échec)": good_zip(extra={
        "hub/db.py": "def connect():\n    raise RuntimeError('migration impossible')\n"}),
}
for name, payload in bad.items():
    st, d = r.call("POST", "/api/update", payload)
    check(f"refusé : {name} ({d.get('error')})", st >= 400)
check("rien n'a changé après les refus", dirs() == before and open(os.path.join(root, "hub", "__init__.py")).read().startswith("VERSION = 'v1'"))
check("aucun rechargement après un refus", reloads == [])

# ── Mise à jour réussie ──
zdata = good_zip("v2", extra={"data/hub.sqlite": "ÉCRASE LA BASE", "hub/__pycache__/x.pyc": "junk", "doc/lisez.md": "ok"})
st, d = r.call("POST", "/api/update", zdata)
check("mise à jour acceptée", st == 200 and d["ok"] and d["sha256"] == hashlib.sha256(zdata).hexdigest())
check("la réponse annonce l'import à blanc et la sauvegarde", d["smoke_test"] is True and d["backup"] is True)
check("data/ et __pycache__ du zip ignorés", set(d["skipped"]) == {"data/hub.sqlite", "hub/__pycache__/x.pyc"})
check("nouveau code en place", open(os.path.join(root, "hub", "__init__.py")).read().startswith("VERSION = 'v2'")
      and os.path.isfile(os.path.join(root, "doc", "lisez.md")))
check(".env du zip appliqué", "X=2" in open(os.path.join(root, ".env")).read())
check("ancienne version gardée dans pa.prev", open(os.path.join(root + ".prev", "hub", "__init__.py")).read().startswith("VERSION = 'v1'"))
con = sqlite3.connect(os.path.join(root, "data", "hub.sqlite"))
check("la base a suivi la nouvelle version, intacte", con.execute("SELECT x FROM t").fetchone()[0] == 42)
con.close()
check("sauvegarde de la base faite", len(os.listdir(root + ".backups")) == 1)
check("pas de pa.new qui traîne", not os.path.exists(root + ".new"))
check("le rechargement part (après la réponse)", reloads == [root])
st, d2 = r.call("GET", "/api/update/status")
check("status : sur le disque ≠ chargé tant qu'on n'a pas rechargé", d2["disk"] == d["sha256"] and d2["loaded"] == "" and d2["has_previous"])
up2 = updater.wrap(lambda e, s: [b""], root, reload_fn=lambda p: None)
check("après rechargement : chargé = sur le disque", Req(up2).call("GET", "/api/update/status")[1]["loaded"] == d["sha256"])

# ── Zip avec un dossier racine « pa/ » (accepté) et .env absent (l'actuel est gardé) ──
files = {"pa/" + k: v for k, v in {"hub/__init__.py": "VERSION='v3'\ndef create_app():\n    return object()\n",
                                   "wsgi.py": "application=None\n", "updater.py": open(os.path.join(PA, "updater.py")).read()}.items()}
st, d = r.call("POST", "/api/update", zip_of(files))
check("dossier racine pa/ retiré, .env actuel conservé", st == 200 and "X=2" in open(os.path.join(root, ".env")).read()
      and open(os.path.join(root, "hub", "__init__.py")).read().startswith("VERSION='v3'"))

# ── Retour arrière ──
reloads.clear()
st, d = r.call("POST", "/api/update/rollback")
check("rollback accepté et rechargement demandé", st == 200 and reloads == [root])
check("version précédente (v2) revenue, base conservée", open(os.path.join(root, "hub", "__init__.py")).read().startswith("VERSION = 'v2'")
      and os.path.isfile(os.path.join(root, "data", "hub.sqlite")))
check("deuxième rollback impossible (plus de version précédente)", r.call("POST", "/api/update/rollback")[0] == 409)

# ── Retour automatique (fichier WSGI) ──
root2 = make_site(tempfile.mkdtemp())
os.makedirs(os.path.join(root2, "data"))
open(os.path.join(root2, "data", "hub.sqlite"), "w").write("db")
os.rename(root2, root2 + ".prev")
shutil.rmtree(root2 + ".prev/data")                  # comme après une vraie mise à jour : les données ont suivi la version active
os.makedirs(os.path.join(root2, "hub"))
open(os.path.join(root2, "hub", "__init__.py"), "w").write("raise RuntimeError('cassé')\n")
os.makedirs(os.path.join(root2, "data"))
open(os.path.join(root2, "data", "hub.sqlite"), "w").write("db-récente")
check("rollback() direct : ok", updater.rollback(root2, "test"))
check("rollback() direct : ancien code, données récentes", "create_app" in open(os.path.join(root2, "hub", "__init__.py")).read()
      and open(os.path.join(root2, "data", "hub.sqlite")).read() == "db-récente")

# ── Zip reproductible côté envoi ──
a, names = pa_push.build_zip(PA)
time.sleep(1.1)
b, _ = pa_push.build_zip(PA)
check("zip d'envoi reproductible (même empreinte)", a == b)
check("zip d'envoi sans data/, .pyc ni __pycache__", not any(n.startswith("data/") or n.endswith(".pyc") or "__pycache__" in n for n in names)
      and "updater.py" in names and "hub/__init__.py" in names)
check("le zip d'envoi passe la validation de l'amorceur", updater._extract(a, os.path.join(tempfile.mkdtemp(), "x"))[0] == len(names))

print(f"\n{passed} vérifications réussies")
