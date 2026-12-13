# coding: utf-8
"""Test d'intégration : le vrai serveur maison contre le vrai code de la coque PythonAnywhere
(appelée en mémoire, sans réseau). Lancer : python tests/test_home.py"""
import http.client
import json
import logging
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
PA_DIR = os.path.join(os.path.dirname(HOME), "pa")

tmp = tempfile.mkdtemp()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ── Environnement : coque PA ──
os.environ.update(HUB_DATA_DIR=os.path.join(tmp, "pa-data"), HUB_ENV_FILE=os.path.join(tmp, "pa.env"),
                  SECRET_KEY="k" * 40, SERVER_SECRET="s" * 40, TUNNEL_HOST_SUFFIXES=".trycloudflare.com")
# ── Environnement : serveur maison ──
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "hdata"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test",
                  PA_SERVER_SECRET="s" * 40, LOCAL_SECRET="l" * 40, DEFAULT_LANG="en")
os.makedirs(os.environ["HOME_DATA_DIR"])
shutil.copytree(os.path.join(HOME, "data", "themes"), os.path.join(os.environ["HOME_DATA_DIR"], "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
shutil.copytree(os.path.join(HOME, "services", "accueil"), os.path.join(os.environ["HOME_SERVICES_DIR"], "accueil"))
sys.path.insert(0, HOME)
sys.path.insert(0, PA_DIR)

from hub import accounts as pa_acc, create_app as create_pa  # noqa: E402
from core import config, devproxy, gateway, nginx, pa, registry, sessions, themes, web  # noqa: E402

ports = {n: free_port() for n in ("gateway", "front", "logs", "modo", "support", "hidden")}
config.GATEWAY_PORT, config.NGINX_PORT = ports["gateway"], ports["front"]

APP = '''
from flask import g
from core.web import can, require


def register(app, svc):
    @app.get("/")
    def index():
        return f"{svc.id} ok {g.user.pseudo}"

    @app.get("/can")
    def cancheck():
        return "yes" if can("logs.clear") else "no"

    @app.post("/clear")
    @require("logs.clear")
    def clear():
        return "cleared"
'''


def make_service(root, sid, port, access, order, **extra):
    d = os.path.join(root, sid)
    os.makedirs(d, exist_ok=True)
    manifest = {"id": sid, "port": port, "access": access, "order": order, "icon": "🧩", "color": "#112233",
                "name": {"en": sid.title(), "fr": sid.title() + " FR"}, "description": {"en": "desc " + sid}}
    manifest.update(extra)
    with open(os.path.join(d, "service.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f)
    with open(os.path.join(d, "app.py"), "w", encoding="utf-8") as f:
        f.write(APP)


root = os.environ["HOME_SERVICES_DIR"]
make_service(root, "logs", ports["logs"], "vip", 20, perms={"logs.clear": "admin"})
make_service(root, "modo", ports["modo"], "moderator", 30)
make_service(root, "support", ports["support"], "guest", 40, allow_banned=True)
make_service(root, "hidden", ports["hidden"], "user", 50, nav=False)

logging.getLogger("werkzeug").setLevel(logging.ERROR)
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


# ── Pont vers la vraie coque PA (en mémoire) ──
pa_app = create_pa()
pa_down = {"on": False}


def transport(method, path, headers, body, timeout):
    if pa_down["on"]:
        raise pa.PAUnavailable("coupé pour le test")
    r = pa_app.test_client().open(path, method=method, headers=headers, data=body, base_url="https://pa.test")
    return r.status_code, r.get_json(silent=True) or {}


pa.transport = transport

# ── Registre ──
services = registry.discover()
check("services triés par ordre", [s.id for s in services] == ["accueil", "logs", "modo", "support", "hidden"])
gw = gateway.create_app().test_client()
apps = {s.id: web.create_app(s) for s in services}


def mk_user(pseudo, role="user"):
    now = time.time()
    email = None if role == "guest" else f"{pseudo}@example.org"
    cur = pa_acc.db.run("INSERT INTO users(email,pseudo,pseudo_key,password_hash,role,terms_version,terms_at,created_at,last_seen)"
                        " VALUES(?,?,?,?,?,?,?,?,?)",
                        (email, pseudo, pseudo.lower(), "x", role, pa_acc.config.TERMS_VERSION, now, now, now))
    return cur.lastrowid


def enter(uid, go="/accueil/"):
    code = pa_acc.issue_exchange_code(uid)
    r = gw.get(f"/_pa/enter?code={code}&go={go}")
    return r


def login(uid):
    r = enter(uid)
    return re.match(r"/s/([^/]+)/", r.headers["Location"]).group(1)


def call(svc, sid, method="GET", path="/", **kw):
    headers = {"X-Sid": sid, "X-Script-Name": f"/s/{sid}/{svc}"}
    headers.update(kw.pop("headers", {}))
    return apps[svc].test_client().open(path, method=method, headers=headers, **kw)


def csrf(sid):
    return {"X-CSRF-Token": web.csrf_token(sid)}


def stale(sid):
    sessions._store[sid].fetched = 0


# ── Registre : manifestes invalides ──
def bad_dir(name, manifest, code=APP):
    d = os.path.join(tmp, "bad-" + name, "svc")
    os.makedirs(d)
    with open(os.path.join(d, "service.json"), "w") as f:
        json.dump(manifest, f)
    with open(os.path.join(d, "app.py"), "w") as f:
        f.write(code)
    return os.path.dirname(d)


def rejects(name, manifest, code=APP):
    try:
        registry.discover(bad_dir(name, manifest, code))
    except registry.RegistryError:
        return True
    return False


ok_manifest = {"id": "svc", "port": free_port(), "access": "user", "name": {"en": "S"}}
check("manifeste valide accepté", not rejects("ok", ok_manifest))
check("id différent du dossier refusé", rejects("id", dict(ok_manifest, id="autre")))
check("port déjà pris refusé", rejects("port", dict(ok_manifest, port=ports["gateway"])))
check("rôle d'accès inconnu refusé", rejects("access", dict(ok_manifest, access="root")))
check("couleur invalide refusée", rejects("color", dict(ok_manifest, color="red; x")))
check("droit avec rôle inconnu refusé", rejects("perm", dict(ok_manifest, perms={"a.b": "dieu"})))
check("app.py sans register refusé", rejects("reg", ok_manifest, "x = 1"))
registry.discover()

# ── Porte d'entrée ──
r = gw.get("/_pa/enter?code=nope")
check("code invalide => 401", r.status_code == 401 and "sign you in" in r.get_data(as_text=True))
alice_id = mk_user("alice")
r = enter(alice_id)
check("code valide => redirection vers la session", r.status_code == 302 and re.match(r"^/s/[\w-]{20,}/accueil/$", r.headers["Location"]))
sid = re.match(r"/s/([^/]+)/", r.headers["Location"]).group(1)
code = pa_acc.issue_exchange_code(alice_id)
gw.get(f"/_pa/enter?code={code}")
check("code rejoué => 401", gw.get(f"/_pa/enter?code={code}").status_code == 401)
check("go vers un service connu", enter(alice_id, "/logs/?x=1").headers["Location"].endswith("/logs/?x=1"))
check("go externe ignoré", enter(alice_id, "//evil.com").headers["Location"].endswith("/accueil/"))
check("go inconnu ignoré", enter(alice_id, "/inconnu/").headers["Location"].endswith("/accueil/"))
check("go avec .. ignoré", enter(alice_id, "/logs/../x").headers["Location"].endswith("/accueil/"))
_h = gw.get("/_pa/health")
check("santé du tunnel lisible par la page de vérification de PA (CORS)", _h.headers.get("Access-Control-Allow-Origin") == "https://pa.test" and _h.json["ok"] is True)
check("CSP de la porte d'entrée", "frame-ancestors https://pa.test" in gw.get("/_pa/health").headers["Content-Security-Policy"])
pa_down["on"] = True
check("PA injoignable => 503", gw.get(f"/_pa/enter?code={pa_acc.issue_exchange_code(alice_id)}").status_code == 503)
pa_down["on"] = False

# ── Pages d'un service ──
r = call("accueil", sid)
html = r.get_data(as_text=True)
check("accueil 200, anglais par défaut", r.status_code == 200 and "Hello, alice" in html)
check("tuiles : support visible", f"/s/{sid}/support/" in html)
check("tuiles : logs (vip) et modo masqués, service caché masqué",
      f"/s/{sid}/logs/" not in html.split("<main")[1] and "/modo/" not in html.split("<main")[1] and "/hidden/" not in html)
check("liens préfixés par la session", f'action="/s/{sid}/accueil/_core/prefs"' in html)
check("CSP : nonce + frame-ancestors", "frame-ancestors https://pa.test" in r.headers["Content-Security-Policy"]
      and "'nonce-" in r.headers["Content-Security-Policy"])
check("aucun style ni script inline", " style=" not in html and "<script>" not in html)
r = call("accueil", "x" * 30)
check("session inconnue => page d'expiration", r.status_code == 401 and 'data-expired="1"' in r.get_data(as_text=True))
check("session inconnue en JSON", call("accueil", "x" * 30, headers={"X-Requested-With": "fetch"}).get_json() == {"error": "session"})
check("identifiant malformé refusé", call("accueil", "../etc").status_code == 401)
check("404 dans un service", "Page not found" in call("accueil", sid, path="/nope").get_data(as_text=True))

# ── Rôles ──
check("user ne peut pas ouvrir un service vip", call("logs", sid).status_code == 403)
vip_id, mod_id, admin_id = mk_user("victor", "vip"), mk_user("mona", "moderator"), mk_user("root", "admin")
vip, mod, adm = login(vip_id), login(mod_id), login(admin_id)
check("vip ouvre logs", call("logs", vip).get_data(as_text=True) == "logs ok victor")
check("vip ne peut pas ouvrir modo", call("modo", vip).status_code == 403)
check("modérateur ouvre modo et logs", call("modo", mod).status_code == 200 and call("logs", mod).status_code == 200)
check("tuiles du vip : logs oui, modo non", f"/s/{vip}/logs/" in call("accueil", vip).get_data(as_text=True)
      and f"/s/{vip}/modo/" not in call("accueil", vip).get_data(as_text=True))
check("droit fin : vip non", call("logs", vip, path="/can").get_data(as_text=True) == "no")
check("droit fin : admin oui", call("logs", adm, path="/can").get_data(as_text=True) == "yes")
check("POST sans CSRF refusé", call("logs", adm, "POST", "/clear").status_code == 400)
check("@require : vip refusé", call("logs", vip, "POST", "/clear", headers=csrf(vip)).status_code == 403)
check("@require : admin accepté", call("logs", adm, "POST", "/clear", headers=csrf(adm)).get_data(as_text=True) == "cleared")
check("CSRF d'une autre session refusé", call("logs", adm, "POST", "/clear", headers=csrf(vip)).status_code == 400)
guest_id = mk_user("Guest-ab12", "guest")
guest = login(guest_id)
gh = call("accueil", guest).get_data(as_text=True)
check("invité : appel à créer un compte", 'href="https://pa.test/register"' in gh and "Create your account" in gh)
check("invité : « Log in » à la place de la déconnexion", 'href="https://pa.test/login"' in gh and "js-logout" not in gh)
check("compte : bouton de déconnexion", "js-logout" in call("accueil", sid).get_data(as_text=True))
r = call("accueil", guest, "POST", "/_core/logout", headers=csrf(guest))
check("déconnexion d'un invité : sans effet", r.status_code == 200 and call("accueil", guest).status_code == 200)

# ── Thème et langue (enregistrés sur le compte PA) ──
r = call("accueil", sid, "POST", "/_core/prefs", data={"theme": "sombre", "next": f"/s/{sid}/accueil/"}, headers=csrf(sid))
check("changement de thème => redirection", r.status_code == 302 and r.headers["Location"] == f"/s/{sid}/accueil/")
check("thème enregistré sur le compte PA", pa_acc.get_user(alice_id)["theme"] == "sombre")
check("thème appliqué à la page", themes.get("sombre")["vars"]["--bg"] in call("accueil", sid).get_data(as_text=True))
call("accueil", sid, "POST", "/_core/prefs", data={"theme": "inexistant"}, headers=csrf(sid))
check("thème inexistant ignoré", pa_acc.get_user(alice_id)["theme"] == "sombre")
r = call("accueil", sid, "POST", "/_core/prefs", data={"lang": "fr", "next": "https://evil.com"}, headers=csrf(sid))
check("next externe ignoré", r.headers["Location"] == f"/s/{sid}/accueil/")
check("langue enregistrée + page en français", pa_acc.get_user(alice_id)["lang"] == "fr"
      and "Salut, alice" in call("accueil", sid).get_data(as_text=True))
call("accueil", sid, "POST", "/_core/prefs", data={"lang": "xx"}, headers=csrf(sid))
check("langue inconnue ignorée", pa_acc.get_user(alice_id)["lang"] == "fr")
call("accueil", sid, "POST", "/_core/prefs", data={"theme": ""}, headers=csrf(sid))
check("thème réinitialisé", pa_acc.get_user(alice_id)["theme"] is None)
check("prefs en JSON", call("accueil", sid, "POST", "/_core/prefs", data={"lang": "en"},
                            headers=dict(csrf(sid), **{"X-Requested-With": "fetch"})).get_json() == {"ok": True})
check("thème saisonnier hors période absent",
      all(t["id"] not in ("halloween", "noel") for t in themes.selectable(date(2026, 6, 1))))
check("thème d'événement par défaut pendant sa période", themes.default(date(2026, 10, 25))["id"] == "halloween")
check("thème par défaut hors période", themes.default(date(2026, 6, 1))["id"] == "default")

# ── Thèmes saisonniers : vip et plus voient tout ; invités = thème par défaut ──
off = next(t for t in themes.selectable(all_seasons=True) if not themes.is_available(t))
check("thème hors saison : absent par défaut", not themes.exists(off["id"]))
check("thème hors saison : présent avec all_seasons", themes.exists(off["id"], all_seasons=True))
call("accueil", sid, "POST", "/_core/prefs", data={"theme": off["id"]}, headers=csrf(sid))
check("user : thème hors saison refusé", pa_acc.get_user(alice_id)["theme"] is None)
check("user : sélecteur sans le thème hors saison", f'value="{off["id"]}"' not in call("accueil", sid).get_data(as_text=True))
for who, uid, label in ((vip, vip_id, "vip"), (mod, mod_id, "modérateur"), (adm, admin_id, "admin")):
    call("accueil", who, "POST", "/_core/prefs", data={"theme": off["id"]}, headers=csrf(who))
    check(f"{label} : thème hors saison accepté", pa_acc.get_user(uid)["theme"] == off["id"])
    html = call("accueil", who).get_data(as_text=True)
    check(f"{label} : thème hors saison appliqué + dans le sélecteur",
          off["vars"]["--bg"] in html and f'value="{off["id"]}"' in html)
    check(f"{label} : fond animé du thème saisonnier", f'class="fx fx-{off["background"]}"' in html and "fx.css" in html)
call("accueil", guest, "POST", "/_core/prefs", data={"theme": "sombre"}, headers=csrf(guest))
check("invité : choix de thème ignoré", pa_acc.get_user(guest_id)["theme"] is None)
gh = call("accueil", guest).get_data(as_text=True)
check("invité : thème par défaut appliqué, sans sélecteur",
      themes.default()["vars"]["--bg"] in gh and 'name="theme"' not in gh)
check("invité : menu du pseudo avec la langue (et les animations seulement si son thème en a)", 'id="usermenu"' in gh and 'name="lang"' in gh
      and ('id="fx-device"' in gh) == ('name="fx"' in gh))

# ── Animations de fond : réglage auto / forcées / désactivées (sur le compte PA) ──
from core import fxprefs
def fxof(uid):
    return pa_acc.get_user(uid)["fx"]
check("fx : jamais réglé sur PA au départ", fxof(vip_id) is None)
html = call("accueil", vip).get_data(as_text=True)      # le vip a un thème saisonnier avec fond (voir plus haut)
check("fx auto : couches + stockage + script de test + sélecteur",
      '<i></i>' in html and "fxstore.js" in html and "fx.js" in html and 'name="fx"' in html)
check("menu du pseudo : déroulant avec flèche, réglages dedans, bouton de l'appareil",
      'id="usermenu"' in html and 'class="chev"' in html and 'id="fx-device"' in html and "usermenu.js" in html
      and html.index('id="usermenu"') < html.index('name="theme"') < html.index('name="lang"') < html.index('class="side-links"'))
call("accueil", vip, "POST", "/_core/prefs", data={"fx": "on"}, headers=csrf(vip))
html = call("accueil", vip).get_data(as_text=True)
check("fx forcées : couches, données « on » (le script ne teste pas)", fxof(vip_id) == "on" and '<i></i>' in html
      and 'data-mode="on"' in html)
call("accueil", vip, "POST", "/_core/prefs", data={"fx": "off"}, headers=csrf(vip))
html = call("accueil", vip).get_data(as_text=True)
check("fx désactivées : plus de particules, ni script", fxof(vip_id) == "off" and '<i></i>' not in html
      and "fx.js" not in html)
call("accueil", vip, "POST", "/_core/prefs", data={"fx": "nimporte"}, headers=csrf(vip))
check("fx : valeur inconnue ignorée", fxof(vip_id) == "off")
call("accueil", vip, "POST", "/_core/prefs", data={"fx": "auto"}, headers=csrf(vip))
check("fx : retour à auto (écrit explicitement)", fxof(vip_id) == "auto")
call("accueil", guest, "POST", "/_core/prefs", data={"fx": "off"}, headers=csrf(guest))
check("fx : un invité peut désactiver les animations", fxof(guest_id) == "off")
call("accueil", guest, "POST", "/_core/prefs", data={"fx": "nimporte"}, headers=csrf(guest))
check("fx : invité, valeur inconnue ignorée", fxof(guest_id) == "off")
call("accueil", guest, "POST", "/_core/prefs", data={"fx": "auto"}, headers=csrf(guest))
check("fx : l'invité peut revenir à auto", fxof(guest_id) == "auto")

# ── Ban et rôle : propagation depuis PA ──
admin_token = sessions.get(adm).token
pa.admin(admin_token, "POST", f"/users/{alice_id}/ban", {"reason": "spam"})
check("avant rafraîchissement, l'état en cache est conservé", call("accueil", sid).status_code == 200)
stale(sid)
r = call("accueil", sid)
check("après rafraîchissement : page bannie avec motif", r.status_code == 403 and "spam" in r.get_data(as_text=True)
      and f"/s/{sid}/support/" in r.get_data(as_text=True))
check("banni : service support accessible", call("support", sid).status_code == 200)
check("banni : autre service refusé en JSON", call("logs", sid, headers={"X-Requested-With": "fetch"}).get_json() == {"error": "banned"})
check("banni : pas de tuile ailleurs", call("support", sid).status_code == 200)
pa.admin(admin_token, "POST", f"/users/{alice_id}/unban")
stale(sid)
check("débanni : accès rétabli", call("accueil", sid).status_code == 200)
pa.admin(admin_token, "POST", f"/users/{alice_id}/role", {"role": "vip"})
stale(sid)
check("promotion vip prise en compte", call("logs", sid).status_code == 200)
pa.admin(admin_token, "POST", f"/users/{alice_id}/role", {"role": "user"})

# ── Conditions d'utilisation ──
old_terms = pa_acc.config.TERMS_VERSION
pa_acc.config.TERMS_VERSION = "999"
stale(sid)
r = call("accueil", sid)
check("nouvelles conditions => rechargement demandé", r.status_code == 401 and "terms of use have changed" in r.get_data(as_text=True))
pa_acc.config.TERMS_VERSION = old_terms
stale(sid)
check("conditions revenues à la normale => accès rétabli", call("accueil", sid).status_code == 200)

# ── PA injoignable ──
sessions._store[sid].fetched = time.time() - 200      # état un peu ancien mais encore toléré
sessions._store[sid].next_try = 0
pa_down["on"] = True
check("PA coupé : l'état connu est gardé un moment", call("accueil", sid).status_code == 200)
sessions._store[sid].fetched = time.time() - 1000
sessions._store[sid].next_try = 0
check("PA coupé trop longtemps : session fermée", call("accueil", sid).status_code == 401)
pa_down["on"] = False

# ── Révocation et déconnexion ──
sid2 = login(alice_id)
pa_acc.logout_everywhere(alice_id)
stale(sid2)
check("« me déconnecter partout » sur PA ferme la session ici", call("accueil", sid2).status_code == 401)
sid3 = login(alice_id)
check("déconnexion", call("accueil", sid3, "POST", "/_core/logout", headers=csrf(sid3)).get_json() == {"ok": True}
      and call("accueil", sid3).status_code == 401)

# ── nginx ──
conf = nginx.render(registry.services(), os.path.join(tmp, "run"))
check("nginx : accolades équilibrées", conf.count("{") == conf.count("}"))
check("nginx : réécriture et en-têtes par service",
      "rewrite ^/s/[^/]+/logs(/.*)$ $1 break;" in conf and f"proxy_pass http://127.0.0.1:{ports['logs']};" in conf
      and "proxy_set_header X-Sid $hub_sid;" in conf and "proxy_set_header X-Script-Name /s/$hub_sid/logs;" in conf)
check("nginx : pas de journal d'accès, statiques publics", "access_log off;" in conf and "location /_assets/core/" in conf)
check("nginx : images de fond des thèmes (data/themes, images seulement)", "/_assets/themes/" in conf and "webp|svg" in conf and ".json" not in conf.split("/_assets/themes/")[1].split("\n")[0])
check("nginx : porte d'entrée", f"proxy_pass http://127.0.0.1:{ports['gateway']};" in conf and "location /_pa/ {" in conf)

# ── De bout en bout avec de vrais sockets : proxy de secours + serveurs HTTP ──
from werkzeug.serving import make_server  # noqa: E402


def serve(app, port):
    srv = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


serve(gateway.create_app(), ports["gateway"])
for s in registry.services():
    serve(apps[s.id], s.port)
front = devproxy.start(ports["front"])


def http_get(path, method="GET", body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", ports["front"], timeout=10)
    c.request(method, path, body, headers or {})
    r = c.getresponse()
    data = r.read().decode("utf-8", "replace")
    out = (r.status, dict((k.lower(), v) for k, v in r.getheaders()), data)
    c.close()
    return out


bob_id = mk_user("bob")
st, hd, _ = http_get(f"/_pa/enter?code={pa_acc.issue_exchange_code(bob_id)}&go=/accueil/")
bsid = re.match(r"/s/([^/]+)/accueil/$", hd.get("location", "")).group(1) if st == 302 else None
check("proxy : porte d'entrée", st == 302 and bsid)
st, hd, body = http_get(f"/s/{bsid}/accueil/")
check("proxy : page du service", st == 200 and "Hello, bob" in body and "/_assets/core/core.css" in body)
check("proxy : redirection sans slash", http_get(f"/s/{bsid}/accueil")[0] == 302)
check("proxy : racine de session => service par défaut", http_get(f"/s/{bsid}/")[1].get("location") == f"/s/{bsid}/accueil/")
st, hd, body = http_get("/_assets/core/core.css")
check("proxy : fichier statique", st == 200 and hd["content-type"].startswith("text/css") and "--sidebar-width" in body)
st, hd, body = http_get("/_assets/themes/halloween.svg")
check("proxy : image de fond d'un thème (data/themes)", st == 200 and hd["content-type"].startswith("image/svg"))
check("proxy : data/themes ne sert que des images", http_get("/_assets/themes/05_halloween.json")[0] == 404
      and http_get("/_assets/themes/%2e%2e/%2e%2e/config.py")[0] == 404)
check("proxy : pas de sortie du dossier statique", http_get("/_assets/core/../../.env")[0] == 404
      and http_get("/_assets/core/%2e%2e/config.py")[0] == 404)
st, hd, body = http_get(f"/s/{bsid}/accueil/", headers={"X-Sid": sid, "X-Script-Name": "/s/x/x"})
check("proxy : en-têtes de session falsifiés ignorés", st == 200 and "Hello, bob" in body)
st, hd, body = http_get(f"/s/{bsid}/accueil/_core/prefs", "POST", "lang=fr&next=/s/%s/accueil/" % bsid,
                        {"Content-Type": "application/x-www-form-urlencoded", "X-CSRF-Token": web.csrf_token(bsid)})
check("proxy : POST de préférences", st == 302 and pa_acc.get_user(bob_id)["lang"] == "fr")
check("proxy : session inconnue", http_get("/s/" + "z" * 30 + "/accueil/")[0] == 401)
check("proxy : chemin inconnu", http_get("/nope")[0] == 404 and http_get(f"/s/{bsid}/inconnu/")[0] == 404)

print(f"\n{passed} vérifications passées")
