# coding: utf-8
"""Test de core/git_push.py avec un faux « GitHub » local (dépôt bare). Lancer : python tests/test_git_push.py"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
KEY = os.path.join(tmp, "key")
os.makedirs(os.path.join(KEY, "site", "data", "themes"))
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(KEY, "site", "data"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40)
sys.path.insert(0, HOME)
from core import git_push  # noqa: E402

REMOTE = os.path.join(tmp, "remote.git")
subprocess.run(["git", "init", "--bare", "-q", REMOTE], check=True)
git_push.URL_RE = re.compile(r".+")                           # le test pousse vers un chemin local, pas vers github.com
TOKEN = "ghp_SECRETTOKEN123"
passed = 0


def check(name, cond, extra=""):
    global passed
    if not cond:
        print(f"ÉCHEC : {name} {extra}")
        sys.exit(1)
    passed += 1
    print(f"ok  {name}")


def write(rel, text="x\n"):
    path = os.path.join(KEY, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def remote_files():
    r = subprocess.run(["git", "--git-dir", REMOTE, "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True)
    return set(r.stdout.split()) if r.returncode == 0 else None


def commits():
    r = subprocess.run(["git", "--git-dir", REMOTE, "rev-list", "--count", "main"], capture_output=True, text=True)
    return int(r.stdout) if r.returncode == 0 else 0


def run_push():
    result = git_push.request(KEY)
    if result != "ok":
        return result
    for _ in range(300):
        if git_push.status()["state"] != "running":
            break
        time.sleep(0.1)
    return git_push.status()


# ── Pas configuré ───────────────────────────────────────────────────────
try:
    git_push.request(KEY)
    check("sans réglages : refusé", False)
except git_push.Unavailable as e:
    check("sans réglages : refusé", e.code == "unconfigured" and set(e.missing) == {"GIT_REPO_URL", "GIT_TOKEN"}, e.missing)
check("statut « unavailable » sans réglages", git_push.status()["state"] == "unavailable")

with open(os.environ["HOME_ENV_FILE"], "a", encoding="utf-8") as f:                 # relu à chaud, sans redémarrage
    f.write(f"\nGIT_REPO_URL={REMOTE}\nGIT_TOKEN={TOKEN}\nGIT_USER_NAME=Zevyk\n")

# ── Le site de test, avec le vrai .gitignore de l'utilisateur ────────────
shutil.copy(os.path.join(HERE, "_gitignore.sample"), os.path.join(KEY, ".gitignore")) if os.path.exists(os.path.join(HERE, "_gitignore.sample")) else write(
    ".gitignore", ".gitignore\n.env\n*.pyc\n__pycache__/\n__init__.py\npa/data/\nsite/data/*\n!site/data/themes/\n")
write("site-version", '{"site": {"version": "9.9.9"}}')
write("LICENSE", "All rights reserved\n")
write("site/start_server.py", "print('hi')\n")
write("site/core/a.py", "A = 1\n")
write("site/core/__init__.py")
write("site/core/__pycache__/a.pyc")
write("site/.env", f"GIT_TOKEN={TOKEN}\n")
write("pa/.env", "UPDATE_SECRET=zzz\n")
write("pa/app.py", "# pa\n")
write("pa/data/db.sqlite", "secret")
write("site/data/themes/01.json", "{}")
write("site/data/accounts.json", "private")
write("system/install.sh", "#!/bin/sh\n")
os.makedirs(os.path.join(KEY, "lost+found"))
write("lost+found/x", "junk")

# ── Premier envoi : dépôt vide ───────────────────────────────────────────
st = run_push()
check("1er envoi : ok", st["state"] == "ok", st)
files = remote_files()
check("fichiers du site présents", {"LICENSE", "site-version", "site/start_server.py", "site/core/a.py", "pa/app.py", "system/install.sh", "site/data/themes/01.json"} <= files, files)
check(".gitignore respecté (.env, __pycache__, __init__, data/, pa/data)", not any(
    p.endswith(".env") or "__pycache__" in p or p.endswith("__init__.py") or p.startswith("pa/data/") or p == "site/data/accounts.json" for p in files), files)
check("le dépôt local data/git et lost+found ne partent pas", not any(p.startswith(("site/data/git", "lost+found")) for p in files), files)
check("un seul commit", commits() == 1)
msg = subprocess.run(["git", "--git-dir", REMOTE, "log", "-1", "main", "--format=%an <%ae>|%s"], capture_output=True, text=True).stdout.strip()
check("auteur et message", msg.startswith("Zevyk <Zevyk@users.noreply.github.com>|Site 9.9.9 — "), msg)
check("rien d'écrit sur la clé hors data/ (pas de .git)", not os.path.exists(os.path.join(KEY, ".git")))

# ── Rien n'a changé ───────────────────────────────────────────────────────
st = run_push()
check("2e envoi sans changement : déjà à jour, pas de commit", st["state"] == "uptodate" and commits() == 1, st)

# ── Suppression + modification + nouveau ──────────────────────────────────
os.remove(os.path.join(KEY, "site/core/a.py"))
write("site/start_server.py", "print('v2')\n")
write("site/core/b.py")
st = run_push()
check("envoi après changements", st["state"] == "ok" and (st["added"], st["modified"], st["deleted"]) == (1, 1, 1), st)
files = remote_files()
check("fichier supprimé sur la clé = supprimé sur GitHub", "site/core/a.py" not in files and "site/core/b.py" in files, files)
check("historique conservé (2 commits)", commits() == 2)

# ── Un fichier déjà envoyé devient ignoré ─────────────────────────────────
with open(os.path.join(KEY, ".gitignore"), "a", encoding="utf-8") as f:
    f.write("pa/app.py\n")
st = run_push()
check("fichier devenu ignoré : retiré du dépôt", st["state"] == "ok" and "pa/app.py" not in remote_files(), st)

# ── Quelqu'un a poussé autre chose sur GitHub (ex. README créé sur le site) ──
clone = os.path.join(tmp, "clone")
subprocess.run(["git", "clone", "-q", "-b", "main", REMOTE, clone], check=True)
with open(os.path.join(clone, "README.md"), "w") as f:
    f.write("hello\n")
subprocess.run(["git", "-C", clone, "add", "."], check=True)
subprocess.run(["git", "-C", clone, "-c", "user.name=a", "-c", "user.email=a@a", "commit", "-qm", "readme"], check=True)
subprocess.run(["git", "-C", clone, "push", "-q", "origin", "HEAD:main"], check=True)
st = run_push()
check("commit extérieur : on se base dessus, snapshot propre", st["state"] == "ok" and "README.md" not in remote_files() and commits() == 5, (st, commits()))

# ── Dépôt GitHub supprimé puis recréé vide ────────────────────────────────
shutil.rmtree(REMOTE)
subprocess.run(["git", "init", "--bare", "-q", REMOTE], check=True)
st = run_push()
check("dépôt recréé vide : nouveau premier commit", st["state"] == "ok" and commits() == 1, st)

# ── Dépôt introuvable ─────────────────────────────────────────────────────
shutil.rmtree(REMOTE)
st = run_push()
check("dépôt introuvable : erreur claire, sans token", st["state"] == "error" and TOKEN not in str(st), st)

# ── Token masqué, occupation, redémarrage ─────────────────────────────────
cfg = git_push.settings()
import base64  # noqa: E402
basic = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
check("token masqué dans les messages", "ghp_" not in git_push._clean(f"fatal: {TOKEN} et {basic}", cfg))
check("classement des erreurs", git_push._classify("remote: Repository not found.") == "not_found"
      and git_push._classify("The requested URL returned error: 403") == "auth"
      and git_push._classify("Could not resolve host: github.com") == "network"
      and git_push._classify("remote: error: GH001: Large files detected") == "too_big"
      and git_push._classify("! [rejected] (fetch first)") == "rejected")
git_push._state.clear()
git_push._state.update(state="running", at=int(time.time()))
check("envoi déjà en cours : busy", git_push.request(KEY) == "busy")
git_push._state.update(at=int(time.time()) - 10_000)
check("« running » trop vieux : considéré interrompu", git_push.status()["code"] == "interrupted")
git_push._state.clear()
git_push._state.update(state="running", at=int(time.time()))
git_push._save()
git_push._state.clear()
git_push._load()
check("redémarrage pendant un envoi : « interrompu »", git_push._state.get("state") == "error" and git_push._state.get("code") == "interrupted")

# ── Réglages invalides ────────────────────────────────────────────────────
git_push.URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+?(?:\.git)?/?$")
check("adresse non GitHub refusée", git_push._problems(dict(cfg, url="https://evil.example/x/y.git")) == ("unconfigured", ["GIT_REPO_URL"]))
check("adresse GitHub acceptée", git_push._problems(dict(cfg, url="https://github.com/Zevyk/site.git")) is None)
check("branche invalide refusée", git_push._problems(dict(cfg, url="https://github.com/a/b", branch="-x"))[1] == ["GIT_BRANCH"])
check("adresse web du dépôt", git_push.web_url(dict(cfg, url="https://github.com/Zevyk/site.git")) == "https://github.com/Zevyk/site")

shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{passed} vérifications réussies")
