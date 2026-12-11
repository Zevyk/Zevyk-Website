# coding: utf-8
"""Test du service YouTube (sans réseau, sans yt-dlp ni ffmpeg : yt-dlp est simulé, la session aussi).
Lancer : python tests/test_youtube.py"""
import json
import os
import re
import shutil
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40,
                  LOCAL_SECRET="l" * 40, DEFAULT_LANG="fr")
os.makedirs(os.path.join(tmp, "data", "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
for name in ("accueil", "youtube"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)


# ── faux yt-dlp : écrit un petit fichier, appelle les rappels de progression, échoue sur un lien « fail » ──
class _YDL:
    def __init__(self, opts):
        self.o = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=True):
        if "fail" in url:
            raise Exception("ERROR: [youtube] abc: Private video. Sign in if you've been granted access")
        mp3 = any(p["key"] == "FFmpegExtractAudio" for p in self.o["postprocessors"])
        out = os.path.join(os.path.dirname(self.o["outtmpl"]), "abc123." + ("mp3" if mp3 else "mp4"))
        for i in range(3):
            for h in self.o["progress_hooks"]:
                h({"status": "downloading", "downloaded_bytes": i * 50, "total_bytes": 100, "speed": 2.4e6, "eta": 3 - i,
                   "info_dict": {"title": "Titre test"}})
            time.sleep(0.15)
        for h in self.o["progress_hooks"]:
            h({"status": "finished", "info_dict": {"title": "Titre test"}})
        with open(out, "wb") as f:
            f.write(b"x" * 2048)
        return {"title": "Titre test", "id": "abc123"}


sys.modules["yt_dlp"] = types.SimpleNamespace(YoutubeDL=_YDL)

from core import auth, i18n, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("youtube")
assert svc is not None and svc.port == 5510

USERS = {}
ACCOUNTS = [
    {"id": 1, "pseudo": "kiwi", "role": "user", "base_role": "user", "banned": False},
    {"id": 2, "pseudo": "vic", "role": "vip", "base_role": "vip", "banned": False},
    {"id": 3, "pseudo": "nova", "role": "moderator", "base_role": "moderator", "banned": False},
    {"id": 4, "pseudo": "orion", "role": "admin", "base_role": "admin", "banned": False},
    {"id": 6, "pseudo": "echo", "role": "user", "base_role": "user", "banned": False},
]


def make_user(a, guest=False):
    return auth.User(id=a["id"], pseudo=a["pseudo"], email=None, role=a["role"], base_role=a["base_role"], is_guest=guest,
                     lang="fr", theme=None, banned=a["banned"], ban_reason="", terms_ok=True)


sessions.get = lambda sid: types.SimpleNamespace(user=USERS.get(sid), token="tok") if sid in USERS else None
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


for sid, i in (("kiwi", 0), ("vic", 1), ("nova", 2), ("orion", 3), ("echo", 4)):
    USERS[sid] = make_user(ACCOUNTS[i])
USERS["guest"] = make_user({"id": 9, "pseudo": "inv", "role": "guest", "base_role": "guest", "banned": False}, guest=True)
K, V, N, O, E, G = (client(x) for x in ("kiwi", "vic", "nova", "orion", "echo", "guest"))
ok = fail = 0


def check(label, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("ÉCHEC :", label)


def post(c, url, data=None):
    return c.post(url, data=json.dumps(data if data is not None else {}), content_type="application/json")


def start(c, url="https://youtu.be/abc", fmt="mp3", q="128", **kw):
    r = post(c, url_jobs, dict(url=url, format=fmt, quality=q, **kw))
    return r, (r.get_json()["jobs"][0]["id"] if r.status_code == 202 else None)


def wait(c, jid):
    for _ in range(100):
        st = c.get("/api/state").get_json()
        j = next(j for j in st["jobs"] if j["id"] == jid)
        if j["status"] not in ("queued", "running"):
            return j, st
        time.sleep(0.1)
    raise SystemExit("délai dépassé")


url_jobs = "/api/jobs"
check("l'invité voit la page d'invitation", G.get("/").status_code == 200 and "pa.test/register" in G.get("/").get_data(as_text=True))
check("l'invité n'a pas accès à l'API", G.get("/api/state").status_code == 403)
page = K.get("/").get_data(as_text=True)
check("la page du membre s'affiche", K.get("/").status_code == 200 and 'id="yt"' in page and 'href="admin"' not in page)
check("l'admin voit le lien Administration", 'href="admin"' in O.get("/").get_data(as_text=True))
check("page Administration réservée à l'admin", O.get("/admin").status_code == 200 and K.get("/admin").status_code == 403 and N.get("/admin").status_code == 403)
check("API admin interdite aux autres", K.get("/api/admin/info").status_code == 403 and post(N, "/api/admin/limits", {}).status_code == 403)
check("lien invalide refusé", post(K, url_jobs, {"url": "https://evil.com/x", "format": "mp4", "quality": "720p"}).get_json()["error"] == "bad_url")
check("qualité incompatible avec le format refusée", post(K, url_jobs, {"url": "https://youtu.be/a", "format": "mp3", "quality": "720p"}).get_json()["error"] == "bad_format")

r, jid = start(K, "https://www.youtube.com/watch?v=abc", "mp4", "720p", cover=False)
check("création acceptée", r.status_code == 202)
j, st = wait(K, jid)
check("téléchargement terminé", j["status"] == "done" and j["size"] == 2048 and j["title"] == "Titre test")
f = K.get(f"/api/jobs/{jid}/file")
check("le fichier se récupère", f.status_code == 200 and len(f.data) == 2048 and ".mp4" in f.headers["Content-Disposition"])
check("l'autre utilisateur ne voit ni ne récupère le fichier", E.get(f"/api/jobs/{jid}/file").status_code == 404 and E.get("/api/state").get_json()["jobs"] == [])
r, j2id = start(K)
j2, st = wait(K, j2id)
check("MP3 terminé", j2["status"] == "done" and st["quota"]["used"] == 2)
r, j3id = start(K, "https://youtu.be/fail", "mp4", "480p")
j3, st = wait(K, j3id)
check("erreur : motif court, et ne compte pas dans la limite", j3["status"] == "error" and j3["reason"] == "private" and st["quota"]["used"] == 2)

check("limites par rôle : 5 / 10 / 10 / 15",
      [c.get("/api/state").get_json()["quota"]["limit"] for c in (K, V, N, O)] == [5, 10, 10, 15])
ids = []
for _ in range(3):
    r, i = start(K)
    ids.append(i)
check("les 3 derniers de la journée passent", all(ids))
check("limite atteinte (téléchargements en cours compris)", post(K, url_jobs, {"url": "https://youtu.be/a", "format": "mp3", "quality": "128"}).get_json()["error"] == "limit")
for i in ids:
    wait(K, i)
check("limite atteinte après coup", K.get("/api/state").get_json()["quota"] == {"limit": 5, "used": 5, "remaining": 0})

r, cj = start(V, "https://youtu.be/abc", "mp4", "360p")
time.sleep(0.2)
post(V, f"/api/jobs/{cj}/cancel")
jc, st = wait(V, cj)
check("annulation : rien n'est compté", jc["status"] == "cancelled" and st["quota"]["used"] == 0)

check("l'admin règle les limites", post(O, "/api/admin/limits", {"user": 7, "vip": 10, "moderator": 10, "admin": 15}).status_code == 200
      and K.get("/api/state").get_json()["quota"]["limit"] == 7)
check("valeurs invalides refusées", post(O, "/api/admin/limits", {"user": "x", "vip": 1, "moderator": 1, "admin": 1}).status_code == 400)
check("info yt-dlp pour l'admin", "ytdlp" in O.get("/api/admin/info").get_json())

missing = [k for lang in ("fr", "en") for k in ("youtube.guest.title", "youtube.js.err.limit", "youtube.js.reason.private", "youtube.js.a_update") if i18n.t(k, lang) == k]
check("traductions présentes en fr et en", not missing)
keys = re.search(r"_JS = \((.*?)\)\n_ERR", open(os.path.join(HOME, "services", "youtube", "app.py"), encoding="utf-8").read(), re.S).group(1)
names = re.findall(r'"(\w+)"', keys)
check("toutes les clés JS existent (fr + en)", all(i18n.t("youtube.js." + k, lang) != "youtube.js." + k for k in names for lang in ("fr", "en")))

print(f"{ok} vérifications réussies, {fail} échec(s).")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
