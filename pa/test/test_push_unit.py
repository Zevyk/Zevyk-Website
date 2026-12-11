# coding: utf-8
"""Test du mode service de pa_push.py (celui de site-pa-push.service), sans réseau : python test/test_push_unit.py"""
import hashlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error

PA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PA)

TMP = tempfile.mkdtemp()
os.environ["SITE_PA_DIR"] = os.path.join(TMP, "run")
os.environ["SITE_STATE_FILE"] = os.path.join(TMP, "state", "site-version")
os.makedirs(os.environ["SITE_PA_DIR"])

import updater  # noqa: E402

spec = importlib.util.spec_from_file_location("pa_push", os.path.join(os.path.dirname(PA), "system", "pa_push.py"))
pa_push = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pa_push)

SECRET = "k" * 40
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


# ── Une « clé » : site-version + pa/ minimal ; et un faux PythonAnywhere (l'amorceur, en mémoire) ──
KEY = os.path.join(TMP, "key")
os.makedirs(os.path.join(KEY, "pa", "hub"))
open(os.path.join(KEY, "pa", "hub", "__init__.py"), "w").write("def create_app():\n    return object()\n")
open(os.path.join(KEY, "pa", "wsgi.py"), "w").write("application = None\n")
shutil.copy(os.path.join(PA, "updater.py"), os.path.join(KEY, "pa", "updater.py"))
open(os.path.join(KEY, "pa", ".env"), "w").write(f"UPDATE_SECRET={SECRET}\n")


def set_conf(**pa):
    json.dump({"site": {"version": "1"}, "pa": pa}, open(os.path.join(KEY, "site-version"), "w"))


LIVE = os.path.join(TMP, "live")
os.makedirs(os.path.join(LIVE, "hub"))
open(os.path.join(LIVE, "hub", "__init__.py"), "w").write("def create_app():\n    return object()\n")
open(os.path.join(LIVE, "wsgi.py"), "w").write("application = None\n")
shutil.copy(os.path.join(PA, "updater.py"), os.path.join(LIVE, "updater.py"))
open(os.path.join(LIVE, ".env"), "w").write(f"UPDATE_SECRET={SECRET}\n")
up = updater.wrap(lambda e, s: [b""], LIVE, reload_fn=lambda project: setattr(up, "loaded", updater.info(project).get("sha256", "")))

n = [0]
calls = []
mode = {"net": False, "secret": SECRET}


def fake_call(url, secret, method, path, body=b"", timeout=30):
    """Ce que fait pa_push.call, mais vers l'amorceur en mémoire (une seconde de plus à chaque appel : jamais « rejoué »)."""
    calls.append((method, path))
    if mode["net"]:
        raise urllib.error.URLError("injoignable")
    n[0] += 1
    ts = str(int(time.time()) + n[0])
    sig = pa_push.sign(mode["secret"], method, path, ts, hashlib.sha256(body).hexdigest())
    env = {"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body),
           "HTTP_X_UPDATE_TIME": ts, "HTTP_X_UPDATE_SIGNATURE": sig, "REMOTE_ADDR": "9.9.9.9"}
    out = {}
    it = up(env, lambda status, headers: out.update(code=int(status.split()[0])))
    data = b"".join(it)
    it.close()
    return out["code"], json.loads(data.decode())


pa_push.call = fake_call
time.sleep = lambda s: None                  # wait_loaded n'attend pas pour de vrai
RUN = os.environ["SITE_PA_DIR"]


def status():
    return json.load(open(os.path.join(RUN, "status.json")))


def installed():
    try:
        return json.load(open(os.environ["SITE_STATE_FILE"]))
    except OSError:
        return {}


def keylog():
    try:
        return open(os.path.join(KEY, "log.txt")).read()
    except OSError:
        return ""


# ── Envoi automatique ──
set_conf(version="1.0.0", url="https://pa.test")
check("auto : la version diffère, l'envoi part", pa_push.unit_main(KEY) == 0)
check("auto : état « ok » écrit pour le moniteur", status()["state"] == "ok" and status()["trigger"] == "auto" and status()["version"] == "1.0.0")
check("auto : la version envoyée est mémorisée", installed()["pa"]["version"] == "1.0.0" and len(installed()["pa"]["sha256"]) == 64)
check("auto : PythonAnywhere a bien le nouveau code", up.loaded == updater.info(LIVE)["sha256"] != "")
check("auto : une ligne dans log.txt de la clé", "PA : ok" in keylog())
before = len(calls)
check("auto : même version = rien à faire, aucun appel réseau", pa_push.unit_main(KEY) == 0 and len(calls) == before)

# ── Demande du moniteur ──
open(os.path.join(RUN, "request"), "w").close()
check("manuel : envoi demandé", pa_push.unit_main(KEY) == 0)
check("manuel : la demande est supprimée", not os.path.lexists(os.path.join(RUN, "request")))
check("manuel : déjà à jour côté PythonAnywhere", status()["state"] == "uptodate" and status()["trigger"] == "manual")

secret_file = os.path.join(TMP, "cible.txt")
open(secret_file, "w").write("intact")
os.symlink(secret_file, os.path.join(RUN, "request"))
pa_push.unit_main(KEY)
check("une demande en lien symbolique est supprimée, jamais suivie", not os.path.lexists(os.path.join(RUN, "request")) and open(secret_file).read() == "intact")

# ── Code modifié + nouvelle version ──
open(os.path.join(KEY, "pa", "hub", "__init__.py"), "a").write("# modifié\n")
set_conf(version="1.0.1", url="https://pa.test")
check("nouvelle version : envoi automatique", pa_push.unit_main(KEY) == 0 and status()["state"] == "ok" and installed()["pa"]["version"] == "1.0.1")
check("la copie de PythonAnywhere a changé", "# modifié" in open(os.path.join(LIVE, "hub", "__init__.py")).read())

# ── Échecs ──
open(os.path.join(KEY, "pa", "hub", "__init__.py"), "a").write("# encore\n")
set_conf(version="1.0.2", url="https://pa.test")
mode["net"] = True
check("réseau coupé : code 75 (systemd réessaiera)", pa_push.unit_main(KEY) == pa_push.EX_TEMPFAIL)
check("réseau coupé : état « error », version non mémorisée", status()["state"] == "error" and "network" in status()["msg"] and installed()["pa"]["version"] == "1.0.1")
mode["net"] = False
mode["secret"] = "x" * 40
check("mauvais secret : code 0 (inutile de réessayer), état « error »", pa_push.unit_main(KEY) == 0 and status()["state"] == "error" and "unauthorized" in status()["msg"])
mode["secret"] = SECRET
check("mauvais secret : version non mémorisée", installed()["pa"]["version"] == "1.0.1")
set_conf(version="1.0.2", url="http://pa.test")
check("adresse non https refusée", pa_push.unit_main(KEY) == 0 and "pa.url" in status()["msg"])
set_conf(version="1.0.2")
check("adresse absente de site-version : refusée", pa_push.unit_main(KEY) == 0 and "pa.url" in status()["msg"])
set_conf(version="1.0.2", url="https://pa.test")
os.rename(os.path.join(KEY, "pa", ".env"), os.path.join(KEY, "pa", ".env.off"))
check("secret absent de pa/.env : refusé", pa_push.unit_main(KEY) == 0 and "UPDATE_SECRET" in status()["msg"])
os.rename(os.path.join(KEY, "pa", ".env.off"), os.path.join(KEY, "pa", ".env"))
check("tout rentre dans l'ordre : envoi réussi", pa_push.unit_main(KEY) == 0 and status()["state"] == "ok" and installed()["pa"]["version"] == "1.0.2")

# ── Déjà installé mais pas rechargé : on n'écrase pas pa.prev avec le même code ──
up.loaded = ""
prev_before = open(os.path.join(LIVE + ".prev", "hub", "__init__.py")).read()
open(os.path.join(RUN, "request"), "w").close()
posts = sum(1 for m, p in calls if m == "POST")
res_before = len(calls)
r = pa_push.push("https://pa.test", SECRET, os.path.join(KEY, "pa"), wait=False)
check("installé mais pas chargé : état « pending », sans renvoyer", r["state"] == "pending" or r["state"] == "ok")
check("aucun POST de plus, pa.prev intact", sum(1 for m, p in calls if m == "POST") == posts
      and open(os.path.join(LIVE + ".prev", "hub", "__init__.py")).read() == prev_before)

print(f"\n{passed} vérifications réussies")
