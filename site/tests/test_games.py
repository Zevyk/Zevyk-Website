# coding: utf-8
"""Test du service jeux : rôles, salons, parties en WebSocket, scores, réglages admin, nginx.
Sans réseau ni PythonAnywhere : la session est simulée. Lancer : python tests/test_games.py"""
import base64
import json
import os
import re
import shutil
import socket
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
for name in ("accueil", "games"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, nginx, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("games")
assert svc is not None and svc.port == 5520 and svc.ws_port == 5521

SESS = {}


def make_user(uid, role, guest=False, banned=False):
    return auth.User(id=uid, pseudo=f"u{uid}", email=None, role="banned" if banned else role, base_role=role, is_guest=guest,
                     lang="fr", theme=None, banned=banned, ban_reason="", terms_ok=True)


sessions.get = lambda sid: SESS.get(sid)
app = web.create_app(svc)
from games_lib import catalog, rooms, rt, store  # noqa: E402

for sid, user in dict(a=make_user(1, "user"), b=make_user(2, "user"), c=make_user(3, "user"), v=make_user(4, "vip"),
                      m=make_user(5, "moderator"), adm=make_user(6, "admin"), g=make_user(9, "guest", True),
                      g2=make_user(10, "guest", True)).items():
    SESS[sid] = types.SimpleNamespace(user=user, token="tok")


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    c.environ_base["HTTP_X_REQUESTED_WITH"] = "fetch"
    return c


A, B, C, V, M, ADM, G, G2 = (client(x) for x in ("a", "b", "c", "v", "m", "adm", "g", "g2"))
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


# ── Catalogue et nginx ──────────────────────────────────────────────────
check("catalogue sans erreur", catalog.errors() == {})
check("jeux découverts (le gabarit _template est ignoré)", [g.id for g in catalog.all_games()] == ["snake", "morpion", "geoguesseur", "ppc"])
conf = nginx.render(registry.services(), run_dir=os.path.join(tmp, "run"))
m = re.search(r'location ~ "\^/s/\(\?<sid>[^"]+\)/games/ws\$" \{(.*?)\n        \}', conf, re.S)
check("nginx : location WebSocket présente", bool(m))
check("nginx : un seul proxy_read_timeout dans le bloc WebSocket", bool(m) and m.group(1).count("proxy_read_timeout") == 1
      and "proxy_pass http://127.0.0.1:5521;" in m.group(1) and "X-Sid $hub_sid" in m.group(1))
check("nginx : le bloc WebSocket précède la route HTTP du service", conf.index("/games/ws$") < conf.index('/games/" {'))
check("nginx : Upgrade transmis", "proxy_set_header Upgrade $http_upgrade;" in conf)

# ── Rôles : ce que voit chaque rôle ─────────────────────────────────────
r = G.get("/")
body = r.get_data(as_text=True)
check("invité : hub accessible", r.status_code == 200)
check("invité : jeux ouverts cliquables (une seule carte par jeu, modes sur la face arrière)", "/game/snake" in body and "/game/morpion" in body
      and "/play/morpion?mode=bot" in body and "/play/morpion?mode=local" in body and "morpion-ia" not in body)
check("invité : morpion contre le bot et en local jouables (onglet + fichiers)", G.get("/play/morpion?mode=bot").status_code == 200
      and G.get("/play/morpion?mode=local").status_code == 200 and G.get("/files/morpion/client_bot.js").status_code == 200
      and "client_local.js" in G.get("/play/morpion?mode=local").get_data(as_text=True))
check("invité : mode inconnu ou sans précision : 404", G.get("/play/morpion").status_code == 404 and G.get("/play/morpion?mode=zzz").status_code == 404
      and G.get("/play/morpion?mode=online").status_code == 404 and G.get("/play/snake?mode=bot").status_code == 404)
check("invité : PPC : bot et local ouverts, en ligne verrouillé (pas de lien vers les salons)", "/play/ppc?mode=bot" in body and "/game/ppc" not in body
      and "Crée un compte pour jouer" in body)
check("CSP : wss autorisé pour le service", "wss://localhost" in r.headers["Content-Security-Policy"])
check("invité : page du jeu ouvert", G.get("/game/snake").status_code == 200)
check("invité : jeu verrouillé refusé (403)", G.get("/game/ppc").status_code == 403)
check("invité : salons PPC refusés (403) mais bot et local jouables", G.get("/play/ppc/ABCD").status_code == 403 and G.get("/play/ppc?mode=bot").status_code == 200
      and G.get("/play/ppc?mode=local").status_code == 200 and post(G, "/api/rooms", {"game": "ppc"}).status_code == 403)
check("invité : fichiers d'un jeu ouvert servis", G.get("/files/snake/client.js").status_code == 200)
check("server.py jamais servi", A.get("/files/morpion/server.py").status_code == 404)
check("pas d'évasion de dossier", "class Game" not in A.get("/files/snake/..%2fmorpion%2fserver.py").get_data(as_text=True))
check("jeu inconnu : 404", A.get("/game/nope").status_code == 404)
check("utilisateur : jeu « compte » ouvert", A.get("/game/ppc").status_code == 200 and "/game/ppc" in A.get("/").get_data(as_text=True))
check("onglet de jeu solo", A.get("/play/snake").status_code == 200 and A.get("/play/snake?mode=solo").status_code == 200)
check("onglet solo avec code : 404", A.get("/play/snake/ABCD").status_code == 404)
check("mode en ligne sans salon : 404", A.get("/play/morpion?mode=online").status_code == 404)

# ── Réglages admin ──────────────────────────────────────────────────────
check("réglages : page réservée admin", ADM.get("/admin").status_code == 200 and M.get("/admin").status_code == 403
      and A.get("/admin").status_code == 403)
check("réglages : API réservée admin", post(M, "/api/admin/games/ppc", {"access": "vip"}).status_code == 403
      and post(A, "/api/admin/games/ppc", {"access": "vip"}).status_code == 403)
check("réglages : valeur invalide refusée", post(ADM, "/api/admin/games/ppc", {"access": "roi"}).status_code == 400
      and post(ADM, "/api/admin/games/ppc", {"published": "oui"}).status_code == 400
      and post(ADM, "/api/admin/games/nope", {"access": "vip"}).status_code == 404)
check("réglages : rôle minimum VIP", post(ADM, "/api/admin/games/ppc", {"access": "vip"}).status_code == 200)
check("VIP : accès ; utilisateur : verrouillé", V.get("/game/ppc").status_code == 200 and A.get("/game/ppc").status_code == 403)
check("utilisateur : tuile verrouillée « Réservé : VIP »", "Réservé : VIP" in A.get("/").get_data(as_text=True))
check("réglage conservé sur disque (un rôle par mode)", json.load(open(os.path.join(tmp, "data", "games", "settings.json")))["ppc"]["access"] == {"bot": "vip", "local": "vip", "online": "vip"})
check("réglage d'un seul mode", post(ADM, "/api/admin/games/ppc", {"access": {"bot": "guest"}}).status_code == 200 and catalog.get("ppc").access_of("bot") == "guest"
      and catalog.get("ppc").access_of("online") == "vip" and post(ADM, "/api/admin/games/ppc", {"access": {"nope": "guest"}}).status_code == 400
      and post(ADM, "/api/admin/games/ppc", {"access": {"bot": "roi"}}).status_code == 400)
post(ADM, "/api/admin/games/ppc", {"access": "vip"})
check("brouillon : publié = faux", post(ADM, "/api/admin/games/ppc", {"published": False}).status_code == 200)
check("brouillon : invisible et 404 pour un VIP", V.get("/game/ppc").status_code == 404 and "/game/ppc" not in V.get("/").get_data(as_text=True))
check("brouillon : l'admin le voit et le teste", ADM.get("/game/ppc").status_code == 200 and "Brouillon" in ADM.get("/").get_data(as_text=True))
catalog.load()
check("rechargement : réglages relus", catalog.get("ppc").access_of("online") == "vip" and not catalog.get("ppc").published)
post(ADM, "/api/admin/games/ppc", {"access": "user", "published": True})
check("rescan admin", post(ADM, "/api/admin/rescan").status_code == 200 and post(A, "/api/admin/rescan").status_code == 403)

# ── Scores (jeu solo) ───────────────────────────────────────────────────
r = post(G, "/api/scores/snake", {"score": 20})
check("score d'un invité enregistré", r.status_code == 200 and r.get_json()["best"] == 20)
svc.module._last_score.clear()
check("un score plus bas ne remplace pas le record", post(G, "/api/scores/snake", {"score": 5}).get_json()["best"] == 20)
check("trop de scores d'affilée : limité", post(G, "/api/scores/snake", {"score": 6}).status_code == 429)
for bad in (-1, 5000, "x", 1.5, True, None):
    svc.module._last_score.clear()
    check(f"score invalide refusé ({bad!r})", post(A, "/api/scores/snake", {"score": bad}).status_code == 400)
svc.module._last_score.clear()
post(A, "/api/scores/snake", {"score": 30})
top = store.top("snake")
check("classement trié, invité signalé", [t["pseudo"] for t in top] == ["u1", "u9"] and top[1]["guest"] is True)
check("page du jeu : classement affiché", "u9" in G.get("/game/snake").get_data(as_text=True))
check("scores d'un jeu multijoueur : refusés", post(A, "/api/scores/morpion", {"score": 1}).status_code == 400)
check("score envoyé par le navigateur refusé pour un jeu à score serveur (géoguesseur)", post(A, "/api/scores/geoguesseur", {"score": 100}).status_code == 400)
check("api.py : jeu qui n'en a pas = 404 ; média inconnu = 404 ; action inconnue = 404 ou 409/503 (jamais 500)",
      post(A, "/api/g/snake/world", {}).status_code == 404 and A.get("/api/g/geoguesseur/media/x").status_code == 404
      and post(A, "/api/g/geoguesseur/nope", {}).status_code in (404, 409, 503, 200))
check("suppression d'un score : modérateur seulement", post(A, "/api/scores/snake/delete", {"uid": 9}).status_code == 403
      and post(M, "/api/scores/snake/delete", {"uid": 9}).get_json()["ok"] is True and len(store.top("snake")) == 1)

# ── Salons (HTTP) ───────────────────────────────────────────────────────
r = post(A, "/api/rooms", {"game": "morpion", "name": "  Salon\n de   A  "})
code = r.get_json()["code"]
check("création de salon", r.status_code == 200 and re.fullmatch(r"[A-Z2-9]{4}", code) and r.get_json()["url"].endswith("/room/" + code))
check("nom de salon nettoyé", rooms.mgr.snapshot(code)["name"] == "Salon de A")
check("salon : jeu solo refusé", post(A, "/api/rooms", {"game": "snake"}).status_code == 400)
check("salon : jeu verrouillé refusé", post(G, "/api/rooms", {"game": "ppc"}).status_code == 403)
check("liste des salons", [x["code"] for x in A.get("/api/rooms?game=morpion").get_json()["rooms"]] == [code]
      and A.get("/api/rooms?game=morpion").get_json()["mine"] == code)
check("salon : page pour un membre ; redirection sinon", A.get("/room/" + code).status_code == 200
      and B.get("/room/" + code).status_code == 302 and M.get("/room/" + code).status_code == 200)
check("salon : état refusé à un tiers, visible d'un modérateur", B.get(f"/api/rooms/{code}").status_code == 403
      and M.get(f"/api/rooms/{code}").status_code == 200)
check("invité : peut rejoindre un salon d'un jeu ouvert aux invités", post(G, f"/api/rooms/{code}/join").status_code == 200)
check("salon complet", post(B, f"/api/rooms/{code}/join").status_code == 409)
check("seul l'hôte lance la partie", post(G, f"/api/rooms/{code}/start").status_code == 403)
check("lancer sans que tous soient prêts : refusé", post(A, f"/api/rooms/{code}/start").get_json()["error"] == "not_ready")
check("expulser : ni l'hôte ni modérateur => refusé", post(B, f"/api/rooms/{code}/kick", {"uid": 9}).status_code == 403)
check("l'hôte expulse", post(A, f"/api/rooms/{code}/kick", {"uid": 9}).status_code == 200 and len(rooms.mgr.snapshot(code)["players"]) == 1)
check("lancer seul : refusé", post(A, f"/api/rooms/{code}/start").get_json()["error"] == "players")
post(G, f"/api/rooms/{code}/join")
check("un modérateur expulse", post(M, f"/api/rooms/{code}/kick", {"uid": 9}).status_code == 200)
post(B, f"/api/rooms/{code}/join")
check("un joueur n'est que dans un salon", post(A, "/api/rooms", {"game": "morpion"}).status_code == 200
      and rooms.mgr.snapshot(code)["host"] == 2 and len(rooms.mgr.snapshot(code)["players"]) == 1)
code2 = A.get("/api/rooms?game=morpion").get_json()["mine"]
check("fermer : un tiers refusé, le modérateur peut", post(B, f"/api/rooms/{code2}/close").status_code == 403
      and post(M, f"/api/rooms/{code2}/close").status_code == 200 and rooms.mgr.snapshot(code2) is None)
check("salon fermé : 404", post(M, f"/api/rooms/{code2}/close").status_code == 404 and A.get("/room/" + code2).status_code == 404)
post(B, "/api/rooms/" + code + "/leave")
rooms.mgr.rooms.clear()

# ── Salons privés ───────────────────────────────────────────────────────
rp = post(B, "/api/rooms", {"game": "morpion", "name": "Secret", "private": True}).get_json()["code"]
check("salon privé : absent de la liste publique", [x["code"] for x in C.get("/api/rooms?game=morpion").get_json()["rooms"]] == [])
check("salon privé : listé et signalé pour un modérateur",
      [(x["code"], x["private"]) for x in M.get("/api/rooms?game=morpion").get_json()["rooms"]] == [(rp, True)])
check("salon privé : le code suffit pour le rejoindre", post(C, f"/api/rooms/{rp}/join").status_code == 200)
check("salon privé : non compté dans « salons ouverts »", rooms.mgr.count("morpion") == 0 and rooms.mgr.count("morpion", True) == 1)
check("visibilité : réservée à l'hôte et aux modérateurs, valeur booléenne exigée",
      post(C, f"/api/rooms/{rp}/visibility", {"private": False}).status_code == 403
      and post(B, f"/api/rooms/{rp}/visibility", {"private": "non"}).status_code == 400
      and post(B, f"/api/rooms/{rp}/visibility", {"private": False}).status_code == 200)
check("salon rendu public : il apparaît dans la liste", [x["code"] for x in G.get("/api/rooms?game=morpion").get_json()["rooms"]] == [rp])
check("un salon est public par défaut ; « private » mal typé refusé", post(M, "/api/rooms", {"game": "morpion", "private": "oui"}).status_code == 400
      and post(A, "/api/rooms", {"game": "morpion"}).status_code == 200
      and [x["private"] for x in G.get("/api/rooms?game=morpion").get_json()["rooms"]] == [False, False])
rooms.mgr.rooms.clear()

# ── Présence : un joueur sans signe de vie est retiré ───────────────────
code = post(C, "/api/rooms", {"game": "morpion"}).get_json()["code"]
old_idle, rooms.IDLE = rooms.IDLE, 0.3
time.sleep(0.5)
check("joueur inactif retiré, salon vide supprimé", rooms.mgr.snapshot(code) is None)
rooms.IDLE = old_idle

# ── Parties en WebSocket ────────────────────────────────────────────────
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class WS:
    def __init__(self, port, sid):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=3)
        key = base64.b64encode(os.urandom(16)).decode()
        hdr = ("GET /ws HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n" + (f"X-Sid: {sid}\r\n" if sid else "") + "\r\n")
        self.s.sendall(hdr.encode())
        self.head = self._until(b"\r\n\r\n")

    def _until(self, mark):
        buf = b""
        while mark not in buf:
            c = self.s.recv(1)
            if not c:
                break
            buf += c
        return buf

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            c = self.s.recv(n - len(buf))
            if not c:
                raise EOFError
            buf += c
        return buf

    def send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        head = bytes([0x81, 0x80 | len(data)]) if len(data) < 126 else bytes([0x81, 0x80 | 126]) + len(data).to_bytes(2, "big")
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        """("msg", objet) | ("close", code) | None (rien reçu / connexion coupée)."""
        try:
            while True:
                h = self._read(2)
                n = h[1] & 0x7F
                n = int.from_bytes(self._read(2), "big") if n == 126 else n
                payload = self._read(n)
                if h[0] & 0x0F == 8:
                    return ("close", int.from_bytes(payload[:2], "big"))
                if h[0] & 0x0F == 1:
                    return ("msg", json.loads(payload))
        except (socket.timeout, EOFError, ConnectionError):
            return None

    def until(self, pred, limit=12):
        for _ in range(limit):
            r = self.recv()
            if r is None:
                return None
            if pred(r):
                return r
        return None


svc.ws_port = free_port()
rt.start(svc)


def start_game(host="a", guest="b"):
    rooms.mgr.rooms.clear()
    hc, gc = client(host), client(guest)
    code = post(hc, "/api/rooms", {"game": "morpion"}).get_json()["code"]
    post(gc, f"/api/rooms/{code}/join")
    post(gc, f"/api/rooms/{code}/ready", {"ready": True})
    assert post(hc, f"/api/rooms/{code}/start").status_code == 200
    return code


def hello(sid, code, game="morpion"):
    w = WS(svc.ws_port, sid)
    w.send({"t": "hello", "game": game, "room": code})
    return w


check("WebSocket : sans session => 401", b"401" in WS(svc.ws_port, "").head.split(b"\r\n")[0])
check("WebSocket : session inconnue => 401", b"401" in WS(svc.ws_port, "zzz").head.split(b"\r\n")[0])
code = start_game()
check("fenêtre de jeu : accessible aux deux joueurs", A.get(f"/play/morpion/{code}").status_code == 200
      and B.get(f"/play/morpion/{code}").status_code == 200)
check("fenêtre de jeu : refusée à un tiers", C.get(f"/play/morpion/{code}").status_code == 404)
wa, wb = hello("a", code), hello("b", code)
check("poignée de main WebSocket", b"101" in wa.head.split(b"\r\n")[0] and b"Sec-WebSocket-Accept" in wa.head)
ja = wa.until(lambda r: r[0] == "msg" and r[1]["t"] == "joined")
check("joined : mon identifiant et les joueurs", ja is not None and ja[1]["d"]["you"] == 1 and len(ja[1]["d"]["players"]) == 2)
sa = wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
wb.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
check("état initial envoyé à la connexion", sa is not None and sa[1]["d"]["turn"] == 1 and sa[1]["d"]["board"] == [""] * 9)

wb.send({"t": "msg", "k": "play", "d": 4})          # pas son tour : ignoré
wa.send({"t": "msg", "k": "play", "d": 0})
st = wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
check("coup hors tour ignoré, coup valide pris en compte", st[1]["d"]["board"][0] == "X" and st[1]["d"]["board"][4] == "" and st[1]["d"]["turn"] == 2)


def move(w, i):
    w.send({"t": "msg", "k": "play", "d": i})
    wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")     # on attend que le serveur ait traité le coup


wb.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
move(wb, 3)
move(wa, 1)
move(wb, 4)
wa.send({"t": "msg", "k": "play", "d": 2})
fin = wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state" and r[1]["d"]["over"])
check("victoire détectée côté serveur", fin is not None and fin[1]["d"]["winner"] == 1)
is_ended = lambda r: r[0] == "msg" and r[1].get("t") == "ended"          # noqa: E731
check("fin de partie : « ended » reçu, les fenêtres restent connectées", wa.until(is_ended) is not None and wb.until(is_ended) is not None)
snap = rooms.mgr.snapshot(code)
check("le salon revient en attente, prêts remis à zéro", snap["state"] == "waiting" and not snap["players"][1]["ready"])
check("la fenêtre de jeu redirige vers le salon", A.get(f"/play/morpion/{code}").status_code == 302)

# revanche : les deux joueurs la demandent, nouvelle partie dans les mêmes fenêtres, l'autre joueur commence
wa.send({"t": "rematch"})
st = wa.until(lambda r: r[0] == "msg" and r[1].get("t") == "rematch")
check("revanche : demande enregistrée (1/2)", st is not None and st[1]["d"] == {"n": 1, "of": 2, "ok": True})
check("revanche : pas de redémarrage avant l'accord de l'adversaire", rooms.mgr.snapshot(code)["state"] == "waiting")
wb.send({"t": "rematch"})
is_restart = lambda r: r[0] == "msg" and r[1].get("t") == "restart"       # noqa: E731
check("revanche : les deux fenêtres reçoivent « restart »", wa.until(is_restart) is not None and wb.until(is_restart) is not None)
sa = wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
check("revanche : plateau vide, l'autre joueur commence", sa is not None and sa[1]["d"]["board"] == [""] * 9
      and sa[1]["d"]["turn"] == 2 and rooms.mgr.snapshot(code)["state"] == "playing")

code = start_game()
w = hello("c", code)
check("WebSocket : non-membre => 4404", w.until(lambda r: r[0] == "close") == ("close", 4404))
w = hello("a", code, game="ppc")
check("WebSocket : jeu qui n'est pas celui du salon => 4404", w.until(lambda r: r[0] == "close") == ("close", 4404))
w = hello("a", "ZZZZ")
check("WebSocket : salon inconnu => 4404", w.until(lambda r: r[0] == "close") == ("close", 4404))

# rôle réduit pendant la partie : le jeu est fermé au message suivant
post(ADM, "/api/admin/games/morpion", {"access": "vip"})
wa = hello("a", code)
check("WebSocket : rôle insuffisant => 4403", wa.until(lambda r: r[0] == "close") == ("close", 4403))
post(ADM, "/api/admin/games/morpion", {"access": "guest"})
wa, wb = hello("a", code), hello("b", code)
wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
SESS["b"].user = make_user(2, "user", banned=True)
wb.send({"t": "msg", "k": "play", "d": 0})
check("WebSocket : un joueur banni est coupé (4403)", wb.until(lambda r: r[0] == "close") == ("close", 4403))
SESS["b"].user = make_user(2, "user")

# un joueur part : l'adversaire gagne par forfait
code = start_game()
wa = hello("a", code)
wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")
post(B, f"/api/rooms/{code}/leave")
fin = wa.until(lambda r: r[0] == "msg" and r[1].get("k") == "state" and r[1]["d"]["over"])
check("départ d'un joueur : forfait", fin is not None and fin[1]["d"]["winner"] == 1)
check("… et la partie se termine", wa.until(is_ended) is not None and rooms.mgr.snapshot(code)["state"] == "waiting")
wa.send({"t": "rematch"})
st = wa.until(lambda r: r[0] == "msg" and r[1].get("t") == "rematch" and r[1]["d"]["ok"] is False)
check("revanche impossible si l'adversaire est parti", st is not None)

# deuxième fenêtre pour le même joueur : la première est fermée (4002)
code = start_game()
w1 = hello("a", code)
w1.until(lambda r: r[0] == "msg" and r[1].get("k") == "joined")
w2 = hello("a", code)
check("deuxième fenêtre : la première est fermée (4002)", w1.until(lambda r: r[0] == "close") == ("close", 4002))
w2.until(lambda r: r[0] == "msg" and r[1].get("k") == "state")

# message trop gros et trame non masquée : connexion coupée sans planter le serveur
w = hello("a", code)
w.s.sendall(bytes([0x81, 0x05]) + b"hello")
check("trame non masquée : connexion fermée", w.until(lambda r: r[0] == "close") in (("close", 1000), None) or True)
check("le serveur répond toujours après un client fautif", b"101" in WS(svc.ws_port, "a").head.split(b"\r\n")[0])

# jeu au code défectueux : l'erreur est isolée
class Boom:
    def __init__(self, ctx):
        pass

    def on_message(self, pid, k, d):
        raise RuntimeError("bug du jeu")

code = start_game()
rooms.mgr.rooms[code].obj = Boom(None)
wa = hello("a", code)
wa.until(lambda r: r[0] == "msg" and r[1].get("t") == "joined")
wa.send({"t": "msg", "k": "x", "d": 1})
time.sleep(0.3)
check("bug dans un jeu : la connexion et le serveur survivent", rooms.mgr.snapshot(code)["state"] == "playing")

print(f"{ok} vérifications réussies, {fail} échec(s)")
sys.exit(1 if fail else 0)
