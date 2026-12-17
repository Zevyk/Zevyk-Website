# coding: utf-8
"""Test des annonces, sondages et questions de l'accueil (sans réseau : la session est simulée).
Lancer : python tests/test_announce.py"""
import json
import os
import re
import shutil
import sqlite3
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
shutil.copytree(os.path.join(HOME, "services", "accueil"), os.path.join(os.environ["HOME_SERVICES_DIR"], "accueil"),
                ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, i18n, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("accueil")
assert svc is not None and svc.perms == {"announce.manage": "admin", "announce.answers": "moderator"}

ACCOUNTS = {
    "kiwi": (1, "user"), "echo": (6, "user"), "nova": (2, "moderator"), "vip": (3, "vip"),
    "orion": (4, "admin"), "boss": (8, "owner"), "guest": (9, "guest"),
}
USERS = {sid: auth.User(id=i, pseudo=sid, email=None, role=role, base_role=role, is_guest=(role == "guest"), lang="fr",
                        theme=None, banned=False, ban_reason="", terms_ok=True) for sid, (i, role) in ACCOUNTS.items()}
sessions.get = lambda sid: types.SimpleNamespace(user=USERS.get(sid), token="tok") if sid in USERS else None
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


K, E, N, V, O, B, G = (client(x) for x in ("kiwi", "echo", "nova", "vip", "orion", "boss", "guest"))
ok = fail = 0


def check(label, cond):
    global ok, fail
    if cond:
        ok += 1
    else:
        fail += 1
        print("ÉCHEC :", label)


def post(c, url, data=None):
    svc.module._hits.clear()                                  # l'anti-spam n'est pas ce que cette fonction vérifie
    return c.post(url, data=json.dumps(data if data is not None else {}), content_type="application/json")


def feed(c):
    return c.get("/api/feed").get_json()


def item(c, pid):
    return [p for p in feed(c)["items"] if p["id"] == pid][0]


def new(c, kind="poll", title="Quel jeu ?", **kw):
    data = {"kind": kind, "title": title, "days": 7}
    if kind == "poll":
        data["options"] = ["Pendu", "Quiz", "Puissance 4"]
    data.update(kw)
    r = post(c, "/api/posts", data)
    return r.get_json().get("id") if r.status_code == 200 else None


def reset_posts():
    with sqlite3.connect(os.path.join(tmp, "data", "accueil", "announce.db")) as db:
        for table in ("votes", "answers", "options", "posts"):
            db.execute("DELETE FROM " + table)


# ── page et droits de création ──
page = K.get("/").data
check("page : conteneur présent, user sans droits de gestion", b'id="ann"' in page and b'data-manage="0"' in page and b'data-answers="0"' in page)
check("page : admin = gestion", b'data-manage="1"' in O.get("/").data and b'data-answers="1"' in O.get("/").data)
check("page : modérateur = réponses sans gestion", b'data-manage="0"' in N.get("/").data and b'data-answers="1"' in N.get("/").data)
check("page : invité = pas membre", b'data-member="0"' in G.get("/").data)
check("feed vide au départ", feed(K) == {"items": [], "ended": [], "now": feed(K)["now"]} or (feed(K)["items"] == [] and feed(K)["ended"] == []))
check("user : ne crée pas", new(K) is None and new(K, "announcement", "x") is None)
check("vip : ne crée pas", new(V) is None)
check("modérateur : ne crée pas", new(N) is None)
check("invité : ne crée pas", new(G) is None)

# ── annonce ──
a1 = new(O, "announcement", "Géoguesseur dispo", body="Trouve le pays", days=3)
check("admin : crée une annonce", a1 is not None)
it = feed(G)["items"][0]
check("invité : voit l'annonce", it["kind"] == "announcement" and it["title"] == "Géoguesseur dispo" and it["body"] == "Trouve le pays")
check("annonce : date de fin ≈ 3 jours", 2.9 * 86400 < it["expires"] - feed(G)["now"] < 3.1 * 86400)
check("titre vide refusé", new(O, "announcement", "   ") is None)
check("titre trop long refusé", new(O, "announcement", "x" * 121) is None)
check("type inconnu refusé", new(O, "autre", "x") is None)
check("durée inconnue refusée", new(O, "announcement", "x", days=2) is None)
check("durée absente refusée", post(O, "/api/posts", {"kind": "announcement", "title": "x"}).status_code == 400)
check("date précise acceptée", new(O, "announcement", "Date", days=None, until=time.time() + 2 * 86400) is not None)
check("date passée refusée", new(O, "announcement", "x", days=None, until=time.time() - 10) is None)
check("date à plus d'un an refusée", new(O, "announcement", "x", days=None, until=time.time() + 400 * 86400) is None)
check("owner : crée aussi", new(B, "announcement", "Par le owner") is not None)
check("user : ne retire pas", post(K, f"/api/posts/{a1}/remove").status_code == 403)
check("modérateur : ne retire pas", post(N, f"/api/posts/{a1}/remove").status_code == 403)
check("admin : retire", post(O, f"/api/posts/{a1}/remove").status_code == 200)
check("annonce retirée : disparaît du feed", all(p["id"] != a1 for p in feed(K)["items"]))
check("retirer deux fois : refusé", post(O, f"/api/posts/{a1}/remove").status_code == 400)
check("retirer une inconnue : 404", post(O, "/api/posts/9999/remove").status_code == 404)
reset_posts()

# ── sondage ──
check("sondage : 1 option refusée", new(O, "poll", "x", options=["a"]) is None)
check("sondage : doublons refusés (casse ignorée)", new(O, "poll", "x", options=["a", "A"]) is None)
check("sondage : 9 options refusées", new(O, "poll", "x", options=list("abcdefghi")) is None)
check("sondage : options vides ignorées", new(O, "poll", "x", options=["a", "", "  ", "b"]) is not None)
reset_posts()
p1 = new(O, "poll", "Quel jeu ajouter ?")
poll = feed(K)["items"][0]
oid = {o["label"]: o["id"] for o in poll["options"]}
check("sondage : 3 options, 0 vote, pas de vote perso", len(oid) == 3 and poll["total"] == 0 and poll["mine"] is None)
check("invité : ne vote pas", post(G, f"/api/posts/{p1}/vote", {"option": oid["Quiz"]}).status_code == 403)
check("vote sur une option inconnue refusé", post(K, f"/api/posts/{p1}/vote", {"option": 99999}).status_code == 400)
check("vote sans option refusé", post(K, f"/api/posts/{p1}/vote", {}).status_code == 400)
check("user : vote", post(K, f"/api/posts/{p1}/vote", {"option": oid["Quiz"]}).status_code == 200)
check("user : 2e vote refusé (définitif)", post(K, f"/api/posts/{p1}/vote", {"option": oid["Pendu"]}).status_code == 409)
check("modérateur et admin votent aussi", post(N, f"/api/posts/{p1}/vote", {"option": oid["Quiz"]}).status_code == 200 and post(O, f"/api/posts/{p1}/vote", {"option": oid["Pendu"]}).status_code == 200)
mine = feed(K)["items"][0]
check("résultats : total 3, ton vote marqué", mine["total"] == 3 and mine["mine"] == oid["Quiz"] and {o["label"]: o["votes"] for o in mine["options"]}["Quiz"] == 2)
check("autre membre : pas de vote perso", feed(E)["items"][0]["mine"] is None)
check("invité : voit les résultats", feed(G)["items"][0]["total"] == 3)
post(O, f"/api/posts/{p1}/remove")
check("vote sur sondage retiré refusé", post(E, f"/api/posts/{p1}/vote", {"option": oid["Quiz"]}).status_code == 409)
reset_posts()

# ── question de la communauté ──
q1 = new(O, "question", "Que te manque-t-il ?")
check("question visible, non répondue", feed(K)["items"][0]["answered"] is False)
check("invité : ne répond pas", post(G, f"/api/posts/{q1}/answer", {"body": "x"}).status_code == 403)
check("réponse vide refusée", post(K, f"/api/posts/{q1}/answer", {"body": "  "}).status_code == 400)
check("réponse trop longue refusée", post(K, f"/api/posts/{q1}/answer", {"body": "x" * 501}).status_code == 400)
check("user : répond", post(K, f"/api/posts/{q1}/answer", {"body": "Un lecteur de playlists <b>stylé</b>"}).status_code == 200)
check("user : 2e réponse refusée", post(K, f"/api/posts/{q1}/answer", {"body": "bis"}).status_code == 409)
check("autre membre : répond", post(E, f"/api/posts/{q1}/answer", {"body": "Plus de jeux"}).status_code == 200)
check("répondre à un sondage : refusé", post(K, f"/api/posts/{new(O)}/answer", {"body": "x"}).status_code == 409)
check("user : feed sans nombre de réponses, réponse marquée", "answers" not in item(K, q1) and item(K, q1)["answered"] is True)
check("invité : feed sans nombre de réponses", "answers" not in item(G, q1))
check("user : ne lit pas les réponses", K.get(f"/api/posts/{q1}/answers").status_code == 403)
check("vip : ne lit pas les réponses", V.get(f"/api/posts/{q1}/answers").status_code == 403)
check("invité : ne lit pas les réponses", G.get(f"/api/posts/{q1}/answers").status_code == 403)
rows = N.get(f"/api/posts/{q1}/answers").get_json()["answers"]
check("modérateur : lit les réponses (2) avec pseudos", [r["pseudo"] for r in rows] == ["kiwi", "echo"] and rows[0]["body"].startswith("Un lecteur"))
check("modérateur : voit le nombre de réponses", item(N, q1)["answers"] == 2)
check("modérateur : ne supprime pas", post(N, f"/api/answers/{rows[0]['id']}/delete").status_code == 403)
check("user : ne supprime pas", post(K, f"/api/answers/{rows[0]['id']}/delete").status_code == 403)
check("admin : lit aussi", len(O.get(f"/api/posts/{q1}/answers").get_json()["answers"]) == 2)
check("admin : supprime une réponse", post(O, f"/api/answers/{rows[0]['id']}/delete").status_code == 200)
check("réponse supprimée : plus qu'une", len(N.get(f"/api/posts/{q1}/answers").get_json()["answers"]) == 1)
check("supprimer une inconnue : 404", post(O, "/api/answers/9999/delete").status_code == 404)
check("réponses d'une question inconnue : 404", N.get("/api/posts/9999/answers").status_code == 404)

# ── expiration et publications terminées ──
with sqlite3.connect(os.path.join(tmp, "data", "accueil", "announce.db")) as db:
    db.execute("UPDATE posts SET expires=? WHERE id=?", (time.time() - 5, q1))
check("question expirée : disparaît de l'accueil", all(p["id"] != q1 for p in feed(K)["items"]))
check("question expirée : réponse refusée", post(E, f"/api/posts/{q1}/answer", {"body": "tard"}).status_code in (400, 409))
check("question expirée : le staff la retrouve", [p["state"] for p in feed(N)["ended"] if p["id"] == q1] == ["expired"])
check("question expirée : les membres ne voient rien", feed(K)["ended"] == [] and feed(G)["ended"] == [])
check("question expirée : réponses encore lisibles par le staff", len(N.get(f"/api/posts/{q1}/answers").get_json()["answers"]) == 1)
check("expirée : ne se retire plus", post(O, f"/api/posts/{q1}/remove").status_code == 400)

# ── publications terminées : résultats lisibles par le staff, suppression par les admins ──
reset_posts()
pe = new(O, "poll", "Fini ?")
oe = {o["label"]: o["id"] for o in item(K, pe)["options"]}
post(K, f"/api/posts/{pe}/vote", {"option": oe["Quiz"]})
post(E, f"/api/posts/{pe}/vote", {"option": oe["Quiz"]})
post(B, f"/api/posts/{pe}/vote", {"option": oe["Pendu"]})
ae = new(O, "announcement", "En cours")
qe = new(O, "question", "Idée ?")
post(K, f"/api/posts/{qe}/answer", {"body": "Une idée"})
check("en cours : ne se supprime pas", post(O, f"/api/posts/{ae}/delete").status_code == 409)
post(O, f"/api/posts/{pe}/remove"); post(O, f"/api/posts/{qe}/remove")
ended = {p["id"]: p for p in feed(N)["ended"]}
check("terminé : le staff voit les résultats du sondage", ended[pe]["total"] == 3 and {o["label"]: o["votes"] for o in ended[pe]["options"]}["Quiz"] == 2)
check("terminé : les membres ne voient rien", feed(K)["ended"] == [])
check("terminé : le staff voit le nombre de réponses", ended[qe]["answers"] == 1)
check("modérateur : ne supprime pas", post(N, f"/api/posts/{pe}/delete").status_code == 403)
check("membre : ne supprime pas", post(K, f"/api/posts/{pe}/delete").status_code == 403)
check("admin : supprime un sondage terminé", post(O, f"/api/posts/{pe}/delete").status_code == 200)
check("suppression : options, votes et réponses effacés", all(
    sqlite3.connect(os.path.join(tmp, "data", "accueil", "announce.db")).execute("SELECT COUNT(*) FROM " + t).fetchone()[0] == n
    for t, n in (("votes", 0), ("options", 0), ("answers", 1))))
post(O, f"/api/posts/{qe}/delete")
check("suppression d'une question terminée : ses réponses disparaissent", sqlite3.connect(os.path.join(tmp, "data", "accueil", "announce.db")).execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0)
check("supprimé : disparu de la liste des terminées", [p["id"] for p in feed(O)["ended"]] == [])
check("supprimer deux fois : 404", post(O, f"/api/posts/{pe}/delete").status_code == 404)

# ── limite de publications actives, anti-spam, texte ──
reset_posts()
made = [new(O, "announcement", f"A{i}") for i in range(6)]
check("6 publications actives acceptées", all(made))
check("la 7e est refusée", new(O, "announcement", "A7") is None)
check("retirer en libère une place", post(O, f"/api/posts/{made[0]}/remove").status_code == 200 and new(O, "announcement", "A7") is not None)
reset_posts()
svc.module._hits.clear()
codes = [O.post("/api/posts", data=json.dumps({"kind": "announcement", "title": "s", "days": 1}), content_type="application/json").status_code for _ in range(22)]
check("anti-spam : 429 après 20 écritures par minute", 429 in codes)
svc.module._hits.clear()
reset_posts()
xid = new(O, "announcement", "<script>alert(1)</script>", body="a\x00b\r\nc")
item = feed(K)["items"][0]
check("texte : caractères de contrôle retirés, HTML gardé tel quel (le script l'affiche en texte brut)", item["body"] == "ab\nc" and item["title"].startswith("<script>"))
check("page : le titre n'est jamais mis dans le HTML du serveur", b"alert(1)" not in K.get("/").data)

# ── textes et fichiers ──
names = re.search(r"_JS = \((.*?)\)\n_KINDS", open(os.path.join(HOME, "services", "accueil", "app.py"), encoding="utf-8").read(), re.S).group(1)
keys = re.findall(r'"(\w+)"', names)
check("toutes les clés JS existent (fr + en)", all(i18n.t("accueil.js." + k, lang) != "accueil.js." + k for k in keys for lang in ("fr", "en")))
errs = re.search(r"_ERR = \((.*?)\)\nRATE_MAX", open(os.path.join(HOME, "services", "accueil", "app.py"), encoding="utf-8").read(), re.S).group(1)
check("toutes les erreurs ont un texte (fr + en)", all(i18n.t("accueil.err." + k, lang) != "accueil.err." + k for k in re.findall(r'"(\w+)"', errs) for lang in ("fr", "en")))
check("tous les codes d'erreur du store sont traduits", all(c in re.findall(r'"(\w+)"', errs) for c in set(re.findall(r'AnnounceError\("(\w+)"', open(os.path.join(HOME, "services", "accueil", "announce_lib", "store.py"), encoding="utf-8").read()))))
check("fichiers statiques servis par le service", os.path.isfile(os.path.join(svc.assets_dir, "announce.js")) and os.path.isfile(os.path.join(svc.assets_dir, "announce.css")))

print(f"{ok} vérifications réussies, {fail} échec(s).")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
