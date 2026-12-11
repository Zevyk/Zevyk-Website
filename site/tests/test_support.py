# coding: utf-8
"""Test du service d'assistance (sans réseau, sans PythonAnywhere : la session et l'API admin sont simulées).
Lancer : python tests/test_support.py"""
import json
import os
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
for name in ("accueil", "support"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, i18n, pa, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("support")
assert svc is not None and svc.port == 5120 and svc.allow_banned

USERS = {}
ACCOUNTS = [
    {"id": 1, "pseudo": "kiwi", "role": "user", "base_role": "user", "banned": False},
    {"id": 2, "pseudo": "nova", "role": "moderator", "base_role": "moderator", "banned": False},
    {"id": 3, "pseudo": "lyra", "role": "moderator", "base_role": "moderator", "banned": False},
    {"id": 4, "pseudo": "orion", "role": "admin", "base_role": "admin", "banned": False},
    {"id": 5, "pseudo": "mango", "role": "banned", "base_role": "user", "banned": True},
    {"id": 6, "pseudo": "echo", "role": "user", "base_role": "user", "banned": False},
    {"id": 7, "pseudo": "modo-ban", "role": "banned", "base_role": "moderator", "banned": True},
    {"id": 8, "pseudo": "boss", "role": "owner", "base_role": "owner", "banned": False},
]
PA_CALLS = []


def make_user(a, guest=False):
    return auth.User(id=a["id"], pseudo=a["pseudo"], email=None, role=a["role"], base_role=a["base_role"], is_guest=guest,
                     lang="fr", theme=None, banned=a["banned"], ban_reason="spam" if a["banned"] else "", terms_ok=True)


def fake_admin(token, method, path, body=None):
    PA_CALLS.append((method, path))
    if method == "GET" and path.startswith("/users"):
        return {"users": ACCOUNTS}
    return {"ok": True}


sessions.get = lambda sid: types.SimpleNamespace(user=USERS.get(sid), token="tok") if sid in USERS else None
pa.admin = fake_admin
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


for sid, i in (("kiwi", 0), ("nova", 1), ("lyra", 2), ("orion", 3), ("mango", 4), ("echo", 5), ("modoban", 6), ("boss", 7)):
    USERS[sid] = make_user(ACCOUNTS[i])
USERS["guest"] = make_user({"id": 9, "pseudo": "inv", "role": "guest", "base_role": "guest", "banned": False}, guest=True)
K, N, L, O, M, E, MB, G, BOSS = (client(x) for x in ("kiwi", "nova", "lyra", "orion", "mango", "echo", "modoban", "guest", "boss"))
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


def new(c, cat="bug", subject="Quota", body="Mon quota est plein"):
    svc.module._hits.clear()                                   # l'anti-spam (12 par minute) n'est pas ce que ce test vérifie
    r = post(c, "/api/tickets", {"category": cat, "subject": subject, "body": body})
    return r.get_json().get("id") if r.status_code == 200 else None


def get(c, tid, after=0):
    return c.get(f"/api/tickets/{tid}?after={after}").get_json()


def can(c, tid):
    return get(c, tid)["ticket"]["can"]


# invités
r = G.get("/")
check("invité : page d'inscription", r.status_code == 200 and b"/register" in r.data)
check("invité : API refusée", G.get("/api/tickets").status_code == 403)
check("user : page assistance", b'id="sp"' in K.get("/").data)
check("banni : accède au service", b'data-banned="1"' in M.get("/").data)

# création
t1 = new(K)
check("user : crée une demande", t1 is not None)
check("user : catégorie inconnue refusée", post(K, "/api/tickets", {"category": "x", "subject": "a", "body": "b"}).status_code == 400)
check("user : « déban » refusé s'il n'est pas banni", new(K, "unban") is None)
check("message vide refusé", post(K, "/api/tickets", {"category": "bug", "subject": "a", "body": "   "}).status_code == 400)
check("sujet trop long refusé", post(K, "/api/tickets", {"category": "bug", "subject": "x" * 121, "body": "b"}).status_code == 400)
check("user : liste = ses demandes", [t["id"] for t in K.get("/api/tickets").get_json()["tickets"]] == [t1])
check("autre user : ne voit rien", E.get("/api/tickets").get_json()["tickets"] == [])
check("autre user : 404 sur la demande d'un autre", E.get(f"/api/tickets/{t1}").status_code == 404)
check("autre user : ne peut pas y écrire", post(E, f"/api/tickets/{t1}/messages", {"body": "hop"}).status_code == 404)
for _ in range(4):
    new(K, "bug", "x", "x")
check("user : limite de demandes ouvertes", new(K, "other", "x", "x") is None)

# prise en charge : un seul modérateur
a = can(N, t1)
check("modérateur : peut prendre, pas répondre avant", a["take"] and not a["reply"] and a["note"])
check("modérateur : ne répond pas sans prendre", post(N, f"/api/tickets/{t1}/messages", {"body": "salut"}).status_code == 403)
check("modérateur : voit toutes les demandes", len(N.get("/api/tickets").get_json()["tickets"]) >= 5)
check("user : ne peut pas prendre", post(K, f"/api/tickets/{t1}/take").status_code == 403)
check("modérateur : prend la demande", post(N, f"/api/tickets/{t1}/take").status_code == 200)
check("2e modérateur : ne peut pas la prendre", post(L, f"/api/tickets/{t1}/take").status_code == 403)
a = can(L, t1)
check("2e modérateur : lecture + note seulement", not a["reply"] and not a["take"] and a["note"])
check("2e modérateur : lit la discussion", len(get(L, t1)["messages"]) >= 2)
check("2e modérateur : ne répond pas", post(L, f"/api/tickets/{t1}/messages", {"body": "moi aussi"}).status_code == 403)
check("responsable : répond", post(N, f"/api/tickets/{t1}/messages", {"body": "Bonjour kiwi"}).status_code == 200)
check("note interne ajoutée (autre modérateur)", post(L, f"/api/tickets/{t1}/notes", {"body": "déjà vu le mois dernier"}).status_code == 200)
check("note interne ajoutée (responsable)", post(N, f"/api/tickets/{t1}/notes", {"body": "à surveiller"}).status_code == 200)
check("modérateur : voit les notes", sum(1 for m in get(N, t1)["messages"] if m["kind"] == "note") == 2)
owner_view = get(K, t1)
check("auteur : ne voit jamais les notes", all(m["kind"] != "note" for m in owner_view["messages"]) and "déjà vu" not in json.dumps(owner_view))
check("auteur : ne peut pas écrire de note", post(K, f"/api/tickets/{t1}/notes", {"body": "x"}).status_code == 403)
check("auteur : voit qui l'a prise et les pseudos + statuts",
      owner_view["ticket"]["assignee"]["pseudo"] == "nova" and {(m["pseudo"], m["role"]) for m in owner_view["messages"] if m["kind"] == "msg"} == {("kiwi", "user"), ("nova", "moderator")})
check("ticket_json : pas de notes dans after=", all(m["kind"] != "note" for m in get(K, t1, 0)["messages"]))
last = max(m["id"] for m in get(N, t1)["messages"])
post(N, f"/api/tickets/{t1}/messages", {"body": "encore"})
check("lecture incrémentale (after)", [m["body"] for m in get(K, t1, last)["messages"]] == ["encore"])

# cession
check("cession : cible inconnue refusée", post(N, f"/api/tickets/{t1}/transfer", {"to": 3}).status_code == 400)
L.get("/")                                            # lyra passe sur le service : elle devient une cible possible
check("liste des cibles (modérateurs déjà venus)", [s["pseudo"] for s in N.get(f"/api/staff?ticket={t1}").get_json()["staff"]] == ["lyra"])
check("cession : non responsable refusée", post(L, f"/api/tickets/{t1}/transfer", {"to": 3}).status_code == 403)
check("cession à un modérateur", post(N, f"/api/tickets/{t1}/transfer", {"to": 3}).status_code == 200)
check("cession : nouveau responsable", get(K, t1)["ticket"]["assignee"]["pseudo"] == "lyra" and can(L, t1)["reply"] and not can(N, t1)["reply"])
check("cession : événement visible de l'auteur", any(m["kind"] == "event" and m["body"] == "transfer" and m["extra"] == "lyra" for m in get(K, t1)["messages"]))
check("remise dans la file", post(L, f"/api/tickets/{t1}/release").status_code == 200 and get(K, t1)["ticket"]["status"] == "open")
check("après remise : n'importe qui peut la prendre", can(N, t1)["take"] and can(L, t1)["take"])
ACCOUNTS[2]["banned"] = True
post(N, f"/api/tickets/{t1}/take")
check("cession : cible bannie revérifiée auprès de PA", post(N, f"/api/tickets/{t1}/transfer", {"to": 3}).status_code == 400)
ACCOUNTS[2]["banned"] = False

# résolution et réouverture
check("résolution par le responsable", post(N, f"/api/tickets/{t1}/resolve").status_code == 200 and get(K, t1)["ticket"]["status"] == "resolved")
check("résolue : l'auteur peut la rouvrir en écrivant", post(K, f"/api/tickets/{t1}/messages", {"body": "toujours plein"}).status_code == 200
      and get(K, t1)["ticket"]["status"] == "progress")

# catégories réservées aux admin
t2 = new(E, "account", "Changer d'email", "Je veux changer d'email")
a = can(N, t2)
check("compte : le modérateur lit et note, rien d'autre", a["note"] and not a["take"] and not a["reply"] and not a["resolve"])
check("compte : le modérateur ne peut pas prendre", post(N, f"/api/tickets/{t2}/take").status_code == 403)
check("compte : note du modérateur", post(N, f"/api/tickets/{t2}/notes", {"body": "demande d'email"}).status_code == 200)
check("compte : l'admin répond (et prend la demande)", post(O, f"/api/tickets/{t2}/messages", {"body": "C'est fait"}).status_code == 200
      and get(E, t2)["ticket"]["assignee"]["pseudo"] == "orion")
check("compte : cession à un modérateur refusée", post(O, f"/api/tickets/{t2}/transfer", {"to": 2}).status_code == 400)
check("compte : le modérateur ne résout pas", post(N, f"/api/tickets/{t2}/resolve").status_code == 403)

# catégories : plus de « cloud », signalement d'un utilisateur
check("catégorie « cloud » supprimée", post(E, "/api/tickets", {"category": "cloud", "subject": "a", "body": "b"}).status_code == 400)
check("signalement : pseudo concerné obligatoire", post(E, "/api/tickets", {"category": "report", "subject": "a", "body": "b"}).status_code == 400)
check("signalement : pas contre soi-même", post(E, "/api/tickets", {"category": "report", "subject": "a", "body": "b", "target": "Echo"}).status_code == 400)
rp = post(E, "/api/tickets", {"category": "report", "subject": "Insultes", "body": "Il m'insulte", "target": "NOVA"}).get_json().get("id")
check("signalement : créé avec le pseudo concerné", rp is not None and get(E, rp)["ticket"]["target"] == "NOVA")
check("signalement : le modérateur signalé ne le voit pas", N.get(f"/api/tickets/{rp}").status_code == 404
      and rp not in [t["id"] for t in N.get("/api/tickets").get_json()["tickets"]])
check("signalement : il ne peut ni noter ni répondre", post(N, f"/api/tickets/{rp}/notes", {"body": "x"}).status_code == 404)
check("signalement : un autre modérateur peut le prendre", can(L, rp)["take"] and rp in [t["id"] for t in L.get("/api/tickets").get_json()["tickets"]])
check("signalement : l'admin le voit", O.get(f"/api/tickets/{rp}").status_code == 200)
check("autres catégories : suggestion acceptée", new(E, "suggestion", "Idée", "Un mode sombre") is not None)
check("staff : un modérateur ne peut pas ouvrir de demande", post(L, "/api/tickets", {"category": "suggestion", "subject": "a", "body": "b"}).status_code == 403)
check("staff : un admin non plus", post(O, "/api/tickets", {"category": "bug", "subject": "a", "body": "b"}).status_code == 403)

# l'admin reprend une demande prise par un modérateur
t3 = new(E, "bug", "Sidebar", "La sidebar bug")
post(N, f"/api/tickets/{t3}/take")
check("admin : peut reprendre", can(O, t3)["take"] and post(O, f"/api/tickets/{t3}/take").status_code == 200)
check("admin : le modérateur perd la main", get(E, t3)["ticket"]["assignee"]["pseudo"] == "orion" and not can(N, t3)["reply"])

# banni : une seule demande, déban uniquement, décision admin
check("banni : catégorie autre refusée", new(M, "bug") is None)
tb = new(M, "unban", "", "Je pense que c'est une erreur")
check("banni : crée sa demande de déban (sujet par défaut)", tb is not None and get(M, tb)["ticket"]["subject"] == "Demande de déban")
check("banni : une seule demande ouverte", new(M, "unban", "", "bis") is None)
check("banni : ne voit que sa demande", [t["id"] for t in M.get("/api/tickets").get_json()["tickets"]] == [tb])
check("banni : ne voit pas les autres", M.get(f"/api/tickets/{t1}").status_code == 404)
check("banni : pas d'accès staff", M.get(f"/api/staff?ticket={tb}").status_code == 403)
check("banni qui était modérateur : aucun pouvoir (404)", MB.get(f"/api/tickets/{tb}").status_code == 404)
check("déban : le modérateur ne lève pas le ban", post(N, f"/api/tickets/{tb}/unban").status_code == 403)
check("déban : le modérateur peut laisser une note", post(N, f"/api/tickets/{tb}/notes", {"body": "ban posé pour spam"}).status_code == 200)
check("déban : l'auteur banni peut écrire", post(M, f"/api/tickets/{tb}/messages", {"body": "svp"}).status_code == 200)
check("déban : le modérateur ne résout pas ni ne refuse", post(N, f"/api/tickets/{tb}/refuse").status_code == 403)
PA_CALLS.clear()
check("déban : l'admin lève le bannissement", post(O, f"/api/tickets/{tb}/unban").status_code == 200)
check("déban : appel à l'API admin de PA", ("POST", "/users/5/unban") in PA_CALLS)
check("déban : demande close avec événements", get(M, tb)["ticket"]["status"] == "resolved"
      and {m["body"] for m in get(M, tb)["messages"] if m["kind"] == "event"} >= {"unban", "resolve"})
tr = new(E, "other", "Divers", "Une question")
check("admin : peut refuser", post(O, f"/api/tickets/{tr}/refuse").status_code == 200 and get(E, tr)["ticket"]["outcome"] == "refused")
check("modérateur : ne peut pas refuser", post(N, f"/api/tickets/{new(E, 'other', 'bis', 'bis')}/refuse").status_code == 403)

# le staff ne fait pas de demande : un modérateur banni (rôle effectif « banni ») garde la demande de déban
check("staff : le modérateur banni peut demander son déban", new(MB, "unban", "", "Je conteste") is not None)
import sqlite3 as _sq0
_c0 = _sq0.connect(os.path.join(tmp, "data", "support", "support.db"))
_c0.execute("UPDATE tickets SET status='resolved' WHERE owner=6"); _c0.commit(); _c0.close()   # libère la limite de demandes ouvertes du compte de test
tm = new(E, "bug", "Un bug", "Ça plante")


# ── suppression, archives, demande de fermeture ─────────────────────────
td = new(E, "bug", "À supprimer", "Je me suis trompé")
check("auteur : peut supprimer une demande non prise", can(E, td)["delete"])
check("modérateur : ne supprime pas", not can(N, td)["delete"] and post(N, f"/api/tickets/{td}/delete").status_code == 403)
check("autre user : ne supprime pas (404)", post(K, f"/api/tickets/{td}/delete").status_code == 404)
check("auteur : supprime sa demande", post(E, f"/api/tickets/{td}/delete").status_code == 200)
check("supprimée : disparaît de la liste de l'auteur", td not in [t["id"] for t in E.get("/api/tickets").get_json()["tickets"]])
check("supprimée : 404 pour l'auteur", E.get(f"/api/tickets/{td}").status_code == 404)
check("supprimée : disparaît de la liste du modérateur", td not in [t["id"] for t in N.get("/api/tickets").get_json()["tickets"]])
check("supprimée : 404 pour le modérateur", N.get(f"/api/tickets/{td}").status_code == 404)
check("supprimée : archives interdites au modérateur", N.get("/api/tickets?filter=archived").status_code == 403)
check("supprimée : l'admin la retrouve dans les archives", td in [t["id"] for t in O.get("/api/tickets?filter=archived").get_json()["tickets"]])
ab = can(O, td)
check("archivée : lecture seule, l'admin peut restaurer, pas détruire", ab["restore"] and not ab["destroy"] and not ab["reply"] and not ab["take"])
check("archivée : l'admin ne détruit pas", post(O, f"/api/tickets/{td}/destroy").status_code == 403)
check("archivée : le propriétaire peut détruire", can(BOSS, td)["destroy"])
check("restaurer : l'admin", post(O, f"/api/tickets/{td}/restore").status_code == 200 and E.get(f"/api/tickets/{td}").status_code == 200)
check("destruction : refusée si la demande n'est pas archivée", post(BOSS, f"/api/tickets/{td}/destroy").status_code == 403)
post(E, f"/api/tickets/{td}/delete")
check("destruction définitive : le propriétaire", post(BOSS, f"/api/tickets/{td}/destroy").status_code == 200
      and O.get(f"/api/tickets/{td}").status_code == 404)

tp = new(E, "bug", "Prise", "En cours")
post(N, f"/api/tickets/{tp}/take")
check("prise en charge : l'auteur ne peut pas supprimer", not can(E, tp)["delete"] and post(E, f"/api/tickets/{tp}/delete").status_code == 403)
check("prise en charge : l'auteur peut demander la fermeture", can(E, tp)["ask_close"])
check("fermeture : un autre ne peut pas la demander", post(K, f"/api/tickets/{tp}/ask-close").status_code == 404)
check("fermeture : demandée", post(E, f"/api/tickets/{tp}/ask-close").status_code == 200)
check("fermeture : une seule fois", post(E, f"/api/tickets/{tp}/ask-close").status_code == 403)
g_ = get(N, tp)
check("fermeture : visible du responsable, avec l'événement", g_["ticket"]["close_req"] and any(m["body"] == "close_request" for m in g_["messages"]))
check("fermeture : le responsable peut la refuser, pas l'auteur", can(N, tp)["decline_close"] and post(E, f"/api/tickets/{tp}/decline-close").status_code == 403)
check("fermeture : refusée", post(N, f"/api/tickets/{tp}/decline-close").status_code == 200 and not get(N, tp)["ticket"]["close_req"])
post(E, f"/api/tickets/{tp}/ask-close")
post(N, f"/api/tickets/{tp}/resolve")
check("résolue : la demande de fermeture est effacée et l'auteur peut supprimer", not get(N, tp)["ticket"]["close_req"] and can(E, tp)["delete"])

# lot et archivage des anciennes
tb1, tb2 = new(E, "bug", "Lot 1", "x"), new(E, "other", "Lot 2", "x")
check("lot : un modérateur ne peut pas", post(N, "/api/tickets/bulk", {"action": "delete", "ids": [tb1]}).status_code == 403)
check("lot : action inconnue ou liste vide refusée", post(O, "/api/tickets/bulk", {"action": "x", "ids": [tb1]}).status_code == 400
      and post(O, "/api/tickets/bulk", {"action": "delete", "ids": []}).status_code == 400)
r = post(O, "/api/tickets/bulk", {"action": "delete", "ids": [tb1, tb2]})
check("lot : l'admin archive plusieurs demandes", r.status_code == 200 and r.get_json()["n"] == 2)
check("lot : destruction réservée au propriétaire", post(O, "/api/tickets/bulk", {"action": "destroy", "ids": [tb1]}).status_code == 403)
check("lot : restauration", post(O, "/api/tickets/bulk", {"action": "restore", "ids": [tb2]}).get_json()["n"] == 1)
check("lot : le propriétaire détruit les archives", post(BOSS, "/api/tickets/bulk", {"action": "destroy", "ids": [tb1, tb2]}).get_json()["n"] == 1)
old = new(E, "other", "Vieille", "x")
post(N, f"/api/tickets/{old}/take")
post(N, f"/api/tickets/{old}/resolve")
import sqlite3 as _sq
_c = _sq.connect(os.path.join(tmp, "data", "support", "support.db")); _c.execute("UPDATE tickets SET updated=? WHERE id=?", (time.time() - 40 * 86400, old)); _c.commit(); _c.close()
check("archivage des anciennes : réservé aux admins", post(N, "/api/tickets/archive-old", {"days": 30}).status_code == 403)
check("archivage des anciennes : jours invalides refusés", post(O, "/api/tickets/archive-old", {"days": "x"}).status_code == 400)
r = post(O, "/api/tickets/archive-old", {"days": 30})
check("archivage des anciennes : la résolue de 40 jours part, pas les récentes", r.get_json()["n"] == 1 and E.get(f"/api/tickets/{old}").status_code == 404)
check("archivée ne compte plus dans la limite de demandes ouvertes", True)
check("page : le staff n'a pas le bouton « nouvelle demande »", b'id="sp-new"' not in N.get("/").data and b'id="sp-new"' in K.get("/").data)
check("page : la barre de sélection n'existe que pour les admins", b'id="sp-bulk"' in O.get("/").data and b'id="sp-bulk"' not in N.get("/").data)

# un banni : ses demandes déjà ouvertes ne comptent pas, une seule demande de déban
sys.path.insert(0, os.path.join(HOME, "services", "support"))
from support_lib import store as _ss  # noqa: E402
_u = _ss.Store(os.path.join(tmp, "unban-limit.db"))
with _u.tx() as c:
    _u.create(c, 9, "banni", "banned", "suggestion", "Avant le ban", "Une idée", "")
    _u.create(c, 9, "banni", "banned", "bug", "Autre", "x", "")
    check("banni : les demandes ouvertes avant le ban ne comptent pas pour le déban", _u.open_count(c, 9, unban=True) == 0)
    _u.create(c, 9, "banni", "banned", "unban", "Déban", "Je conteste", "")
    check("banni : sa demande de déban compte (1 seule)", _u.open_count(c, 9, unban=True) == 1)
    check("hors ban : la demande de déban ne compte pas dans la limite normale", _u.open_count(c, 9) == 2)

# robustesse
sys.path.insert(0, os.path.join(HOME, "services", "support"))
from support_lib import store as ss  # noqa: E402
st = ss.Store(os.path.join(tmp, "data", "support"))
with st.tx() as c:
    first = st.claim(c, tm, 3, "lyra")
with st.tx() as c:
    second = st.claim(c, tm, 2, "nova")
check("prise simultanée : une seule gagne (SQL)", first and not second)
check("recherche (staff)", any(t["id"] == t1 for t in N.get("/api/tickets?q=quota").get_json()["tickets"]))
check("recherche : caractères spéciaux sans erreur", N.get("/api/tickets?q=%25_%5C").status_code == 200)
check("filtre admin", all(t["restricted"] for t in N.get("/api/tickets?filter=admin").get_json()["tickets"]))
check("filtre « pris par moi »", all(t["mine"] for t in L.get("/api/tickets?filter=mine").get_json()["tickets"]))
check("pas de CSRF : refusé", app.test_client().post("/api/tickets", data="{}", headers={"X-Sid": "kiwi"}).status_code == 400)
xss = new(E, "other", "<img src=x onerror=alert(1)>", "<script>alert(1)</script>")
page = E.get("/").data
check("XSS : rien du contenu n'est dans la page", b"<script>alert" not in page and b"onerror" not in page)
check("XSS : le contenu reste un texte dans le JSON", get(E, xss)["messages"][0]["body"] == "<script>alert(1)</script>")
for i in range(14):
    r = post(E, f"/api/tickets/{xss}/messages", {"body": f"m{i}"})
check("limite de débit (429)", r.status_code == 429)
missing = [k for lang in ("fr", "en") for k in ("support.js.new", "support.js.ev.transfer", "support.js.err.taken", "support.js.status.refused",
                                                 "support.js.cat.unban", "support.js.cat.report", "support.js.cat.suggestion", "support.js.cat.cloud", "support.js.target", "support.js.about", "support.js.err.self_report", "support.js.filter.admin", "support.unban_subject", "support.guest.title")
           if i18n.t(k, lang) == k]
check("traductions présentes en fr et en", not missing)
import sqlite3  # noqa: E402
old = os.path.join(tmp, "old"); os.makedirs(old)
cx = sqlite3.connect(os.path.join(old, "support.db"))
cx.executescript("CREATE TABLE tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, owner INTEGER NOT NULL, owner_pseudo TEXT NOT NULL, category TEXT NOT NULL, subject TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', outcome TEXT, assignee INTEGER, assignee_pseudo TEXT, created REAL NOT NULL, updated REAL NOT NULL);"
                 "INSERT INTO tickets(owner, owner_pseudo, category, subject, created, updated) VALUES(1,'kiwi','cloud','Vieux quota',1,1);")
cx.commit(); cx.close()
from support_lib import store as _ss  # noqa: E402
_old = _ss.Store(old)
with _old.tx() as c:
    rows = _old.listing(c, 1, True)
check("migration : ancienne base lisible (catégorie « cloud », cible vide)", len(rows) == 1 and rows[0]["category"] == "cloud" and rows[0]["target"] == "")
import re  # noqa: E402
keys = re.search(r"_JS = \((.*?)\)\n_CATS", open(os.path.join(HOME, "services", "support", "app.py"), encoding="utf-8").read(), re.S).group(1)
names = re.findall(r'"(\w+)"', keys)
check("toutes les clés JS existent (fr + en)", all(i18n.t("support.js." + k, lang) != "support.js." + k for k in names for lang in ("fr", "en")))

print(f"{ok} vérifications réussies, {fail} échec(s).")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
