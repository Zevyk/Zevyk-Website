# coding: utf-8
"""Test d'intégration du moniteur : vrai serveur maison + vraie coque PythonAnywhere (en mémoire, sans réseau).
Lancer : python tests/test_monitor.py"""
import http.client
import io
import json
import logging
import os
import re
import shutil
import socket
import sys
import tempfile
import urllib.parse
import threading
import time
import zipfile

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


os.environ.update(HUB_DATA_DIR=os.path.join(tmp, "pa-data"), HUB_ENV_FILE=os.path.join(tmp, "pa.env"),
                  SECRET_KEY="k" * 40, SERVER_SECRET="s" * 40, TUNNEL_HOST_SUFFIXES=".trycloudflare.com")
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "hdata"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test",
                  PA_SERVER_SECRET="s" * 40, LOCAL_SECRET="l" * 40, DEFAULT_LANG="fr")
os.makedirs(os.path.join(os.environ["HOME_DATA_DIR"], "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
for name in ("accueil", "monitor"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)
sys.path.insert(0, PA_DIR)

from hub import accounts as pa_acc, create_app as create_pa  # noqa: E402
from core import config, control, devproxy, gateway, nginx, pa, registry, sessions, termtickets, web  # noqa: E402

ports = {n: free_port() for n in ("gateway", "front", "accueil", "monitor")}
config.GATEWAY_PORT, config.NGINX_PORT = ports["gateway"], ports["front"]
logging.getLogger("werkzeug").setLevel(logging.ERROR)
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


# manifestes : ports libres
ports.update(term_admin=free_port(), term_mod=free_port())
for sid in ("accueil", "monitor"):
    path = os.path.join(os.environ["HOME_SERVICES_DIR"], sid, "service.json")
    data = json.load(open(path, encoding="utf-8"))
    data["port"] = ports[sid]
    if sid == "monitor":
        data["ws_routes"] = {"term-admin": ports["term_admin"], "term-mod": ports["term_mod"]}
    json.dump(data, open(path, "w", encoding="utf-8"))

pa_app = create_pa()


GUEST_API = {"on": False}


def transport(method, path, headers, body, timeout):
    if path.startswith("/api/admin/guests") and GUEST_API["on"]:             # contrat attendu de PythonAnywhere (voir docs/doc-pa.md)
        days = int((urllib.parse.parse_qs(urllib.parse.urlsplit(path).query).get("days") or [json.loads(body or b"{}").get("days", 1)])[0])
        limit = time.time() - days * 86400
        where = "role='guest' AND email IS NULL"
        if method == "GET":
            return 200, {"total": pa_acc.db.one(f"SELECT COUNT(*) FROM users WHERE {where}")[0],
                         "inactive": pa_acc.db.one(f"SELECT COUNT(*) FROM users WHERE {where} AND last_seen<?", (limit,))[0]}
        cur = pa_acc.db.run(f"DELETE FROM users WHERE {where} AND last_seen<?", (limit,))
        return 200, {"deleted": cur.rowcount}
    r = pa_app.test_client().open(path, method=method, headers=headers, data=body, base_url="https://pa.test")
    return r.status_code, r.get_json(silent=True) or {}


pa.transport = transport

services = registry.discover()
mon = registry.get("monitor")
check("le moniteur est découvert, avec son rôle de secours et sa taille max", mon and mon.rescue == "moderator" and mon.max_body_mb == 100)

# racine factice pour les fichiers (on ne touche jamais au vrai dossier)
SITE = os.path.join(tmp, "site")
os.makedirs(os.path.join(SITE, "core", "__pycache__"))
os.makedirs(os.path.join(SITE, "data", "_run"))
open(os.path.join(SITE, "start_server.py"), "w").write("print('hello')\n")
open(os.path.join(SITE, "core", "a.py"), "w").write("A = 1\n")
open(os.path.join(SITE, "core", "__pycache__", "a.pyc"), "wb").write(b"\0")
open(os.path.join(SITE, "data", "_run", "nginx.pid"), "w").write("1")
open(os.path.join(SITE, "binary.bin"), "wb").write(b"\xff\xfe\x00\x01")
open(os.path.join(SITE, ".gitignore"), "w").write(".env\nsecrets/\n__pycache__/\n*.pyc\ndata/_run/\n")
from monitor_lib import fs, journal, stats  # noqa: E402
fs.ROOT = os.path.realpath(SITE)

# ── Comptes et sessions ──
gw = gateway.create_app().test_client()
apps = {s.id: web.create_app(s) for s in services}


def mk_user(pseudo, role="user", email=True, seen=None):
    now = time.time()
    cur = pa_acc.db.run("INSERT INTO users(email,pseudo,pseudo_key,password_hash,role,terms_version,terms_at,created_at,last_seen)"
                        " VALUES(?,?,?,?,?,?,?,?,?)",
                        (f"{pseudo}@example.org" if email else None, pseudo, pseudo.lower(), "x", role, pa_acc.config.TERMS_VERSION, now, now, seen or now))
    return cur.lastrowid


def login(uid):
    code = pa_acc.issue_exchange_code(uid)
    r = gw.get(f"/_pa/enter?code={code}&go=/monitor/")
    return re.match(r"/s/([^/]+)/", r.headers["Location"]).group(1)


ids = {r: mk_user(r, r) for r in ("user", "vip", "moderator", "admin")}
ids["modo2"] = mk_user("modo2", "moderator")
sid = {k: login(v) for k, v in ids.items()}


def call(who, method, path, json_body=None, **kw):
    s = sid[who]
    headers = {"X-Sid": s, "X-Script-Name": f"/s/{s}/monitor", "X-Requested-With": "fetch", "X-CSRF-Token": web.csrf_token(s)}
    if json_body is not None:
        kw["json"] = json_body
    return apps["monitor"].test_client().open(path, method=method, headers=headers, **kw)


def code(who, method, path, body=None, **kw):
    return call(who, method, path, body, **kw).status_code


# ── Page et onglets ──
def tabs_of(who):
    html = call(who, "GET", "/").get_data(as_text=True)
    return set(re.findall(r'data-tab="(\w+)"', html))


check("onglets : user", tabs_of("user") == {"overview"})
check("onglets : vip", tabs_of("vip") == {"overview", "logs"})
check("onglets : modérateur (terminal à la place des commandes)", tabs_of("moderator") == {"overview", "logs", "terminal", "accounts"})
check("onglets : admin", tabs_of("admin") == {"overview", "logs", "terminal", "accounts", "services", "files"})
html = call("admin", "GET", "/").get_data(as_text=True)
check("onglet Services placé juste avant Fichiers", html.index('data-tab="services"') < html.index('data-tab="files"')
      and html.index('data-tab="accounts"') < html.index('data-tab="services"'))
check("terminal : une zone xterm pour admin et modérateur, aucune ancienne zone « commandes »",
      'id="term-box"' in html and 'id="term-box"' in call("moderator", "GET", "/").get_data(as_text=True)
      and 'id="term-box"' not in call("vip", "GET", "/").get_data(as_text=True) and "cmd-list" not in html and "term-input" not in html)
check("page du moniteur : styles en ligne autorisés (xterm.js), ni nonce ni script en ligne",
      "style-src 'self' 'unsafe-inline'" in call("admin", "GET", "/").headers["Content-Security-Policy"]
      and "nonce-" not in call("admin", "GET", "/").headers["Content-Security-Policy"].split("style-src")[1].split(";")[0])
check("les autres services gardent le nonce", "style-src 'self' 'nonce-" in apps["accueil"].test_client().get("/", headers={"X-Sid": sid["admin"], "X-Script-Name": "/x"}).headers["Content-Security-Policy"])
check("la page n'a ni script ni style en ligne",
      not re.search(r"<script(?![^>]*src=)[^>]*>", html) and " style=\"" not in html)
data_strings = re.search(r'data-strings="([^"]+)"', html).group(1)
import html as htmlmod  # noqa: E402
check("textes JS : JSON valide", json.loads(htmlmod.unescape(data_strings))["status"]["running"] == "Actif")

# ── Statistiques en direct ──
stats.start()
d = call("user", "GET", "/api/stats").get_json()
check("stats : cpu, ram, température, charge", d["psutil"] and "cpu" in d and d["ram"]["total"] > 0 and "temp" in d and "load" in d)
t1 = d["ts"]
time.sleep(1.3)
check("stats : se met à jour toutes les secondes", call("user", "GET", "/api/stats").get_json()["ts"] > t1)
check("ping : répond", call("user", "GET", "/api/ping").get_json()["ok"] is True)

# ── Unités (services démarrés pour de vrai) ──
control.add("gateway", gateway.create_app(), ports["gateway"], kind="infra", stoppable=False)
for s in registry.services():
    control.add(s.id, apps[s.id], s.port)
control.state.update(front="proxy", front_port=ports["front"])
front = devproxy.start(ports["front"])
time.sleep(1.2)
d = call("user", "GET", "/api/stats").get_json()
by = {u["id"]: u for u in d["units"]}
check("services : tous actifs, porte d'entrée comprise", {"gateway", "accueil", "monitor", "front"} <= set(by)
      and all(u["state"] == "running" for u in by.values()))
check("services : noms traduits", by["accueil"]["name"] == "Accueil FR" or by["accueil"]["name"] in ("Accueil", "Home") or by["monitor"]["name"] == "Moniteur")

# ── Logs du serveur : lecteur de journal (system/log_bridge.py) avec un faux journalctl ──
import subprocess  # noqa: E402

SYSTEM = os.path.join(os.path.dirname(HOME), "system")
fakebin = os.path.join(tmp, "fakebin")
os.makedirs(fakebin)
shutil.copy(os.path.join(HERE, "fake_journalctl.py"), os.path.join(fakebin, "journalctl"))
os.chmod(os.path.join(fakebin, "journalctl"), 0o755)
t0, seq = time.time() - 60, [0]


def jl(msg, unit="site-server.service", ident=None, ts=None, prio="6"):
    seq[0] += 1
    rec = {"__REALTIME_TIMESTAMP": str(int((ts or t0 + seq[0]) * 1e6)), "__CURSOR": f"c{seq[0]}", "MESSAGE": msg, "PRIORITY": prio}
    rec["SYSLOG_IDENTIFIER" if ident else "_SYSTEMD_UNIT"] = ident or unit
    return json.dumps(rec, ensure_ascii=False)


def write_lines(name, lines):
    path = os.path.join(tmp, name)
    open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return path


uid = {"admin": ids["admin"], "moderator": ids["moderator"], "modo2": ids["modo2"]}
srv_lines = write_lines("srv.jsonl", [
    jl("INFO hub: 6 service(s) chargés"), jl("WARNING auth: 3 tentatives échouées"), jl("ERROR games: erreur de partie"),
    jl("Traceback (most recent call last):"), jl("[site] clé montée sur /srv/site", "site-mount.service"),
    jl("INFO term-admin: Theo : open", "site-term-admin.service"), jl("bruit binaire", prio="4")])
cmd_lines = write_lines("cmd.jsonl", [
    jl(f"webid={uid['admin']} web=admin unix=admin event=open", ident="site-term-cmd"),
    jl(f"webid={uid['admin']} web=admin unix=admin cmd=sudo apt update", ident="site-term-cmd"),
    jl(f"webid={uid['moderator']} web=moderator unix=moderateur event=open", ident="site-term-cmd"),
    jl(f"webid={uid['moderator']} web=moderator unix=moderateur cmd=df -h /", ident="site-term-cmd"),
    jl(f"webid={uid['moderator']} web=moderator unix=moderateur cmd=free -h", ident="site-term-cmd"),
    jl(f"webid={uid['modo2']} web=modo2 unix=moderateur cmd=uptime", ident="site-term-cmd"),
    jl("ligne qui n'est pas au format attendu", ident="site-term-cmd")])
late_lines = write_lines("late.jsonl", [jl("INFO hub: nouvelle ligne", ts=time.time())])
args_log = os.path.join(tmp, "journalctl-args.log")
env = dict(os.environ, PATH=fakebin + os.pathsep + os.environ["PATH"], FAKE_SERVER_LINES=srv_lines, FAKE_CMD_LINES=cmd_lines,
           FAKE_LATE_LINES=late_lines, FAKE_ARGS_LOG=args_log)
sock_path = os.path.join(tmp, "run", "logs.sock")
lb = subprocess.Popen([sys.executable, os.path.join(SYSTEM, "log_bridge.py"), "--socket", sock_path, "--group", "root"],
                      env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(80):
    if os.path.exists(sock_path):
        break
    time.sleep(0.1)
journal.SOCKET = sock_path
time.sleep(0.8)

check("logs : réservés aux vip", code("user", "GET", "/api/logs") == 403 and code("vip", "GET", "/api/logs") == 200)
r = call("vip", "GET", "/api/logs").get_json()
by_msg = {e["message"]: e for e in r["entries"]}
check("logs : les lignes Python « NIVEAU logger: message » sont décodées (le logger devient la source)",
      by_msg["6 service(s) chargés"]["source"] == "hub" and by_msg["3 tentatives échouées"]["level"] == "WARNING")
check("logs : une suite de message (traceback) garde le niveau et la source du message d'avant",
      by_msg["Traceback (most recent call last):"]["level"] == "ERROR" and by_msg["Traceback (most recent call last):"]["source"] == "games")
check("logs : les autres unités gardent leur nom ; la priorité journald donne le niveau",
      by_msg["[site] clé montée sur /srv/site"]["source"] == "site-mount" and by_msg["bruit binaire"]["level"] == "WARNING")
check("logs : sources disponibles pour le filtre", {"hub", "auth", "games", "site-mount"} <= set(r["sources"]))
check("logs : les lignes des terminaux (site-term-*, term-...) ne sont pas dans le journal du serveur",
      not any(s.startswith("term") or s.startswith("site-term") for s in r["sources"]) and not any("Theo : open" in e["message"] for e in r["entries"]))
check("logs : filtre par service", {e["source"] for e in call("vip", "GET", "/api/logs?source=auth").get_json()["entries"]} == {"auth"})
check("logs : recherche (sans tenir compte de la casse)",
      [e["message"] for e in call("vip", "GET", "/api/logs?q=TENTATIVES").get_json()["entries"]] == ["3 tentatives échouées"])
last, epoch = r["last"], r["epoch"]
time.sleep(2.5)                                                          # le faux journalctl émet une ligne 2 s après son début
r2 = call("vip", "GET", f"/api/logs?after={last}").get_json()
check("logs : une ligne arrivée après coup est servie en direct, seule, avec le même epoch",
      [e["message"] for e in r2["entries"]] == ["nouvelle ligne"] and r2["last"] > last and r2["epoch"] == epoch)
check("logs : modérateur et admin y ont aussi accès", code("moderator", "GET", "/api/logs") == 200 and code("admin", "GET", "/api/logs") == 200)
args = open(args_log).read()
check("journalctl : suivi en direct JSON pour les unités du site et pour les lignes de terminal",
      "-f -o json" in args and "-u site-server" in args and "-u site-logs" in args and "-u site-term-admin" not in args
      and "SYSLOG_IDENTIFIER=site-term-cmd" in args)

adm = call("admin", "GET", "/api/cmdlogs").get_json()
check("commandes tapées : l'admin voit tout le monde, sauf les lignes illisibles",
      {e["web"] for e in adm["entries"]} == {"admin", "moderator", "modo2"} and len(adm["entries"]) == 6)
mine = call("moderator", "GET", "/api/cmdlogs").get_json()["entries"]
check("commandes tapées : un modérateur ne voit que ses propres lignes", {e["web"] for e in mine} == {"moderator"}
      and [e["cmd"] for e in mine if e["cmd"]] == ["df -h /", "free -h"])
check("commandes tapées : un autre modérateur (même compte Unix) ne voit rien de celles du premier",
      {e["web"] for e in call("modo2", "GET", "/api/cmdlogs").get_json()["entries"]} == {"modo2"})
check("commandes tapées : les ouvertures de session sont des événements", any(e["event"] == "open" for e in mine))
check("commandes tapées : vip refusé", code("vip", "GET", "/api/cmdlogs") == 403)
check("commandes tapées : recherche", [e["cmd"] for e in call("admin", "GET", "/api/cmdlogs?q=apt").get_json()["entries"]] == ["sudo apt update"])
journal.SOCKET = os.path.join(tmp, "absent.sock")
r = call("vip", "GET", "/api/logs").get_json()
check("logs : lecteur injoignable -> réponse propre (pas d'erreur 500)", r["error"] == "unreachable" and r["entries"] == [])
journal.SOCKET = sock_path

# ── Terminal : tickets, vérification par la passerelle, pont WebSocket ──
check("ticket : réservé aux modérateurs et plus", code("user", "POST", "/api/terminal/ticket", {}) == 403 and code("vip", "POST", "/api/terminal/ticket", {}) == 403)
tm, ta = call("moderator", "POST", "/api/terminal/ticket", {}).get_json(), call("admin", "POST", "/api/terminal/ticket", {}).get_json()
check("ticket : le modérateur vise le terminal modérateur, l'admin le terminal admin",
      tm["role"] == "moderator" and tm["path"] == "ws/term-mod" and ta["role"] == "admin" and ta["path"] == "ws/term-admin" and tm["ticket"] != ta["ticket"])


def verify(ticket, role, **headers):
    return gw.post("/_pa/term/verify", json={"ticket": ticket, "role": role}, headers=headers)


check("passerelle : refuse un ticket pour un autre rôle (et le détruit)", verify(ta["ticket"], "moderator").status_code == 403 and verify(ta["ticket"], "admin").status_code == 403)
t_ok = call("admin", "POST", "/api/terminal/ticket", {}).get_json()["ticket"]
r = verify(t_ok, "admin")
check("passerelle : accepte un ticket valide et dit qui c'est", r.status_code == 200 and r.get_json() == {"id": ids["admin"], "pseudo": "admin", "role": "admin"})
check("passerelle : un ticket ne sert qu'une fois", verify(t_ok, "admin").status_code == 403)
t_proxy = call("admin", "POST", "/api/terminal/ticket", {}).get_json()["ticket"]
check("passerelle : refuse tout appel venu de nginx ou du tunnel (en-têtes de proxy)",
      verify(t_proxy, "admin", **{"X-Forwarded-For": "1.2.3.4"}).status_code == 404 and verify(t_proxy, "admin", **{"X-Sid": sid["admin"]}).status_code == 404
      and verify(t_proxy, "admin").status_code == 200)
t_old = call("admin", "POST", "/api/terminal/ticket", {}).get_json()["ticket"]
with termtickets._lock:
    termtickets._store[t_old]["exp"] = time.time() - 1
check("passerelle : un ticket expiré est refusé", verify(t_old, "admin").status_code == 403)
check("passerelle : sans ticket ou ticket absurde", verify("", "admin").status_code == 403 and gw.post("/_pa/term/verify", data="pas du json").status_code == 403)

conf = nginx.render(registry.services())
check("nginx : un WebSocket par terminal, derrière l'adresse du moniteur (pas de /terminal)",
      "/monitor/ws/term-admin$" in conf and f"proxy_pass http://127.0.0.1:{ports['term_admin']};" in conf
      and "/monitor/ws/term-mod$" in conf and f"proxy_pass http://127.0.0.1:{ports['term_mod']};" in conf and "/terminal" not in conf)
check("nginx : le WebSocket du terminal efface X-Sid (le pont n'en a pas besoin) et garde une longue durée",
      conf.index("monitor/ws/term-admin$") < conf.index("proxy_set_header X-Script-Name /s/$hub_sid/monitor") and "proxy_read_timeout 3600s;" in conf)

node_ws = subprocess.run(["node", "-e", "process.exit(typeof WebSocket==='function'?0:1)"], capture_output=True).returncode == 0 if shutil.which("node") else False
if not node_ws:
    print("ATTENTION : Node 22+ introuvable, tests WebSocket du terminal ignorés")
else:
    rc = os.path.join(SYSTEM, "term_rc.sh")
    gwurl = f"http://127.0.0.1:{ports['gateway']}"
    bridges = [subprocess.Popen([sys.executable, os.path.join(SYSTEM, "term_bridge.py"), "--role", role, "--port", str(ports[key]), "--gateway", gwurl,
                                 "--allow-root", "--rc", rc, "--detach-ttl", "3"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
               for role, key in (("admin", "term_admin"), ("moderator", "term_mod"))]
    for key in ("term_admin", "term_mod"):
        for _ in range(80):
            if control.port_open(ports[key]):
                break
            time.sleep(0.1)

    def term(who, key, steps, ticket=None, wait=True):
        t = ticket or call(who, "POST", "/api/terminal/ticket", {}).get_json()["ticket"]
        cmd = ["node", os.path.join(HERE, "term_client.mjs"), f"ws://127.0.0.1:{ports[key]}/ws?t={t}", json.dumps(steps)]
        if not wait:
            return subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True)
        return json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=40).stdout)

    r = term("admin", "term_admin", [{"resize": [100, 30]}, {"wait": 500}, {"send": "echo web=$SITE_WEB_USER id=$SITE_WEB_ID; stty size\n"},
                                     {"wait": 700}, {"send": "exit\n"}, {"wait": 1500}])
    hello = r["ctrl"][0]
    check("terminal : un vrai shell, qui connaît le pseudo et l'identifiant du site", hello["type"] == "hello" and not hello["reattached"]
          and f"web=admin id={ids['admin']}" in r["out"])
    check("terminal : la taille de la fenêtre est transmise (stty size)", "30 100" in r["out"])
    check("terminal : « exit » est annoncé puis la connexion se ferme proprement", {"type": "exit", "code": 0} in r["ctrl"] and r["code"] == 1000)
    check("terminal : un ticket déjà utilisé est refusé (4401)", term("admin", "term_admin", [], ticket=ta["ticket"])["code"] == 4401)
    check("terminal : un ticket modérateur ne passe pas sur le pont admin, ni l'inverse (4401)",
          term("moderator", "term_admin", [])["code"] == 4401 and term("admin", "term_mod", [])["code"] == 4401)
    check("terminal : sans ticket (4401)", json.loads(subprocess.run(["node", os.path.join(HERE, "term_client.mjs"), f"ws://127.0.0.1:{ports['term_admin']}/ws", "[]"],
                                                                      capture_output=True, text=True, timeout=40).stdout)["code"] == 4401)

    r1 = term("moderator", "term_mod", [{"wait": 400}, {"send": "echo persiste-$((40+2))\n"}, {"wait": 700}, {"close": True}])
    check("terminal : la première connexion ouvre un shell", "persiste-42" in r1["out"] and not r1["ctrl"][0]["reattached"])
    r2 = term("moderator", "term_mod", [{"wait": 900}, {"send": "echo suite-$((1+1))\n"}, {"wait": 600}, {"close": True}])
    check("terminal : la session survit à la déconnexion, se rattache et rejoue les dernières sorties",
          r2["ctrl"][0]["reattached"] and "persiste-42" in r2["out"] and "suite-2" in r2["out"])
    a = term("moderator", "term_mod", [{"wait": 4000}], wait=False)
    time.sleep(1.5)
    r3 = term("moderator", "term_mod", [{"wait": 500}, {"close": True}])
    out_a = json.loads(a.communicate(timeout=30)[0])
    check("terminal : ouvert ailleurs, l'ancien navigateur est fermé (4001) et le nouveau reprend la session",
          out_a["code"] == 4001 and r3["ctrl"][0]["reattached"])
    time.sleep(9)                                                    # --detach-ttl 3 : le shell oublié est fermé par le pont
    r4 = term("moderator", "term_mod", [{"wait": 300}, {"send": "exit\n"}, {"wait": 800}])
    check("terminal : un shell abandonné est fermé au bout du délai (la session suivante repart de zéro)", not r4["ctrl"][0]["reattached"])
    for b in bridges:
        b.terminate()
    for b in bridges:
        b.wait(timeout=10)

    # journal des commandes : la ligne de profil envoie chaque commande à `logger` avec le pseudo du site
    import pty  # noqa: E402
    fake_logger = os.path.join(fakebin, "logger")
    open(fake_logger, "w").write("#!/bin/sh\necho \"$@\" >> \"$LOGGER_LOG\"\n")
    os.chmod(fake_logger, 0o755)
    logger_log = os.path.join(tmp, "logger.log")
    master, slave = pty.openpty()
    shell = subprocess.Popen(["bash", "--rcfile", rc, "-i"], stdin=slave, stdout=slave, stderr=slave, close_fds=True, start_new_session=True,
                             env={"PATH": fakebin + os.pathsep + "/usr/bin:/bin", "HOME": tmp, "USER": "tester", "SITE_WEB_USER": "Theo",
                                  "SITE_WEB_ID": "7", "LOGGER_LOG": logger_log, "TERM": "dumb"})
    os.close(slave)
    os.write(master, b"echo un\necho un\nls /nonexistent\nexit\n")
    shell.wait(timeout=20)
    os.close(master)
    lines = open(logger_log).read().splitlines()
    check("journal des commandes : chaque ligne tapée part au journal avec le pseudo du site et le compte Unix (doublons compris)",
          [ln for ln in lines if "cmd=echo un" in ln].__len__() == 2 and any("webid=7 web=Theo unix=tester cmd=ls /nonexistent" in ln for ln in lines)
          and all(ln.startswith("-t site-term-cmd -p local5.info --") for ln in lines))

# ── xterm.js : téléchargement vérifié (faux registre npm) ──
import base64, hashlib, http.server, io as _io, tarfile  # noqa: E402,E401

sys.path.insert(0, SYSTEM)
import fetch_xterm  # noqa: E402


def npm_tar(files):
    buf = _io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo("package/" + name)
            info.size = len(data)
            tar.addfile(info, _io.BytesIO(data))
    return buf.getvalue()


TARS = {"@xterm%2Fxterm/5.5.0": npm_tar({"lib/xterm.js": b"/*xterm*/", "css/xterm.css": b".xterm{}", "LICENSE": b"MIT xterm", "lib/xterm.js.map": b"{}"}),
        "@xterm%2Faddon-fit/0.10.0": npm_tar({"lib/addon-fit.js": b"/*fit*/", "lib/addon-fit.mjs": b"no", "LICENSE": b"MIT fit"})}
BAD = {"flip": False}


class Registry(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        key = self.path.lstrip("/")
        if key.endswith(".tgz"):
            body = TARS[key[:-4]]
        else:
            blob = TARS[key]
            digest = hashlib.sha512(blob).digest() if not BAD["flip"] else b"\0" * 64
            body = json.dumps({"dist": {"tarball": f"http://127.0.0.1:{reg.server_port}/{key}.tgz",
                                        "integrity": "sha512-" + base64.b64encode(digest).decode()}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


reg = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Registry)
threading.Thread(target=reg.serve_forever, daemon=True).start()
fetch_xterm.REGISTRY = f"http://127.0.0.1:{reg.server_port}"
vendor = os.path.join(tmp, "vendor")
sys.argv = ["fetch_xterm.py", "--dest", vendor]
check("xterm : téléchargement, vérification de l'empreinte et extraction des seuls fichiers utiles", fetch_xterm.main() == 0
      and sorted(os.listdir(vendor)) == ["LICENSE-addon-fit.txt", "LICENSE-xterm.txt", "VERSIONS.txt", "addon-fit.js", "xterm.css", "xterm.js"]
      and open(os.path.join(vendor, "xterm.js")).read() == "/*xterm*/")
check("xterm : déjà présent -> rien à refaire", fetch_xterm.main() == 0)
shutil.rmtree(vendor)
BAD["flip"] = True
check("xterm : une archive dont l'empreinte ne correspond pas est refusée, rien n'est écrit", fetch_xterm.main() == 1 and not os.path.exists(os.path.join(vendor, "xterm.js")))
reg.shutdown()

lb.terminate()
lb.wait(timeout=10)


# ── Comptes, propriétaire, invités ──
import dataclasses  # noqa: E402

ids["owner"] = mk_user("owner", "admin")                     # le propriétaire n'existe pas encore côté PythonAnywhere : on le simule côté site
sid["owner"] = login(ids["owner"])


def as_owner():
    s = sessions.get(sid["owner"])
    s.user = dataclasses.replace(s.user, role="owner", base_role="owner")


as_owner()
check("niveaux : owner est au-dessus d'admin, les autres services le reconnaissent",
      __import__("core.auth", fromlist=["x"]).LEVELS["owner"] > __import__("core.auth", fromlist=["x"]).LEVELS["admin"]
      and sessions.get(sid["owner"]).user.at_least("admin") and not sessions.get(sid["admin"]).user.at_least("owner"))
check("comptes : user refusé", code("user", "GET", "/api/accounts") == 403)
r = call("moderator", "GET", "/api/accounts").get_json()
check("comptes : le modérateur voit la liste, sans pouvoir modifier", len(r["users"]) >= 5 and not any(u["editable"] for u in r["users"]))
r = call("admin", "GET", "/api/accounts").get_json()
check("comptes : un simple admin ne modifie plus aucun rôle (réservé au propriétaire)", not any(u["editable"] for u in r["users"])
      and code("admin", "POST", f"/api/accounts/{ids['user']}/role", {"role": "vip"}) == 403)
as_owner()
r = call("owner", "GET", "/api/accounts").get_json()
ed = {u["pseudo"]: u["editable"] for u in r["users"]}
check("comptes : le propriétaire peut modifier tous les autres, admins compris, mais pas lui-même",
      ed["user"] and ed["vip"] and ed["moderator"] and ed["admin"] and not ed["owner"])
check("comptes : le modérateur ne peut pas changer un rôle", code("moderator", "POST", f"/api/accounts/{ids['user']}/role", {"role": "vip"}) == 403)
as_owner()
check("comptes : le propriétaire change un rôle (côté PythonAnywhere)", code("owner", "POST", f"/api/accounts/{ids['user']}/role", {"role": "vip"}) == 200
      and pa_acc.get_user(ids["user"])["role"] == "vip")
as_owner()
check("comptes : rôle invalide refusé, « owner » ne se donne pas", code("owner", "POST", f"/api/accounts/{ids['user']}/role", {"role": "dieu"}) == 400
      and code("owner", "POST", f"/api/accounts/{ids['user']}/role", {"role": "owner"}) == 400)
as_owner()
check("comptes : on ne change pas son propre rôle", code("owner", "POST", f"/api/accounts/{ids['owner']}/role", {"role": "user"}) == 403)
as_owner()
check("comptes : recherche", [u["pseudo"] for u in call("owner", "GET", "/api/accounts?q=modo2").get_json()["users"]] == ["modo2"])
check("comptes : le rôle « Propriétaire » a son libellé", "Propriétaire" in call("admin", "GET", "/").get_data(as_text=True))

# invités : masqués dans la liste, comptés à part (sans e-mail), suppression des inactifs
now_ = time.time()
mk_user("Guest-aaa1", "guest", email=False, seen=now_ - 3 * 86400)
mk_user("Guest-bbb2", "guest", email=False, seen=now_ - 2 * 86400)
mk_user("Guest-ccc3", "guest", email=False, seen=now_)
check("invités : absents de la liste des comptes", not [u for u in call("moderator", "GET", "/api/accounts").get_json()["users"] if u["pseudo"].startswith("Guest-")]
      and not [u for u in call("moderator", "GET", "/api/accounts?q=Guest").get_json()["users"] if u["base_role"] == "guest"])
check("invités : réservés aux modérateurs et plus", code("vip", "GET", "/api/guests") == 403 and code("moderator", "GET", "/api/guests") == 200)
check("invités : PythonAnywhere pas encore à jour -> « indisponible » sans erreur", call("moderator", "GET", "/api/guests").get_json() == {"available": False})
_c = call("admin", "POST", "/api/guests/purge", {})
check(f"invités : la suppression dit clairement que PythonAnywhere n'est pas à jour (501) [reçu {_c.status_code} {_c.get_data(as_text=True)[:80]}]", _c.status_code == 501)
GUEST_API["on"] = True
g1 = call("moderator", "GET", "/api/guests")
check("invités : compteur total / inactifs, uniquement des chiffres (aucun e-mail)", g1.get_json() == {"available": True, "total": 3, "inactive": 2, "days": 1}
      and "@" not in g1.get_data(as_text=True))
check("invités : le modérateur ne peut pas supprimer", code("moderator", "POST", "/api/guests/purge", {}) == 403)
check("invités : l'admin supprime les inactifs (un invité récent est gardé)", call("admin", "POST", "/api/guests/purge", {}).get_json() == {"ok": True, "deleted": 2}
      and call("moderator", "GET", "/api/guests").get_json()["total"] == 1)
mk_user("Guest-avec-email", "guest", email=True, seen=now_ - 9 * 86400)
check("invités : un compte « invité » qui a un e-mail n'est jamais supprimé ni compté", call("moderator", "GET", "/api/guests").get_json()["inactive"] == 0
      and call("admin", "POST", "/api/guests/purge", {}).get_json()["deleted"] == 0)


# ── Services et serveur ──
check("services : réservés à l'admin", code("moderator", "POST", "/api/services/accueil/stop", {}) == 403)
check("services : la passerelle ne peut pas être arrêtée", code("admin", "POST", "/api/services/gateway/stop", {}) == 400)
check("services : inconnu / action inconnue", code("admin", "POST", "/api/services/nope/stop", {}) == 404 and code("admin", "POST", "/api/services/accueil/explose", {}) == 404)
check("services : arrêt", code("admin", "POST", "/api/services/accueil/stop", {}) == 200 and control.get("accueil").status == "stopped" and not control.port_open(ports["accueil"]))
time.sleep(1.2)
by = {u["id"]: u for u in call("admin", "GET", "/api/stats").get_json()["units"]}
check("services : l'état « arrêté » est visible", by["accueil"]["state"] == "stopped" and by["monitor"]["state"] == "running")
check("services : démarrage", code("admin", "POST", "/api/services/accueil/start", {}) == 200 and control.get("accueil").status == "running")
check("services : redémarrage", code("admin", "POST", "/api/services/accueil/restart", {}) == 200 and control.get("accueil").status == "running"
      and control.port_open(ports["accueil"]))
control.get("accueil").stop()
control.get("accueil").desired = True                # simule un plantage : il devrait tourner mais ne répond plus
check("services : un service planté est détecté", control.get("accueil").status == "crashed")
control.get("accueil").start()
control._signal_main = lambda: None                  # on ne veut pas vraiment tuer le test
check("serveur : redémarrage demandé", code("admin", "POST", "/api/server/restart", {}) == 200 and control.exit_mode() == "restart")
check("serveur : refusé au modérateur", code("moderator", "POST", "/api/server/stop", {}) == 403)
control._exit["mode"] = None

# ── Fichiers ──
check("fichiers : réservés à l'admin", code("moderator", "GET", "/api/files") == 403 and code("moderator", "GET", "/api/archive") == 403)
r = call("admin", "GET", "/api/files").get_json()
check("fichiers : liste depuis la racine (start_server.py)", "start_server.py" in [e["name"] for e in r["entries"]] and r["entries"][0]["dir"])
check("fichiers : lecture", call("admin", "GET", "/api/file?path=core/a.py").get_json()["content"] == "A = 1\n")
check("fichiers : binaire et dossier refusés", code("admin", "GET", "/api/file?path=binary.bin") == 415 and code("admin", "GET", "/api/file?path=core") == 404)
check("fichiers : modification", code("admin", "PUT", "/api/file?path=core/a.py", {"content": "A = 2\r\n"}) == 200
      and open(os.path.join(SITE, "core", "a.py")).read() == "A = 2\n")
check("fichiers : création dans un nouveau dossier", code("admin", "PUT", "/api/file?path=new/dir/x.txt", {"content": "x"}) == 200
      and os.path.isfile(os.path.join(SITE, "new", "dir", "x.txt")))
for bad in ("../x", "..%2F..%2Fetc%2Fpasswd", "core/../../outside"):
    check(f"fichiers : sortie de la racine refusée ({bad})", code("admin", "GET", f"/api/file?path={bad}") == 400)
os.symlink("/etc", os.path.join(SITE, "lien"))
check("fichiers : un lien vers l'extérieur ne permet pas d'en sortir", code("admin", "GET", "/api/file?path=lien/hostname") == 400
      and code("admin", "PUT", "/api/file?path=lien/evil", {"content": "x"}) == 400)
check("fichiers : supprimer un lien supprime le lien, pas sa cible", code("admin", "DELETE", "/api/file?path=lien") == 200
      and not os.path.lexists(os.path.join(SITE, "lien")) and os.path.isdir("/etc"))
check("fichiers : la racine ne se supprime pas", code("admin", "DELETE", "/api/file?path=") == 400 and os.path.isdir(SITE))
check("fichiers : suppression d'un dossier", code("admin", "DELETE", "/api/file?path=new") == 200 and not os.path.exists(os.path.join(SITE, "new")))
check("fichiers : téléchargement d'un fichier", call("admin", "GET", "/api/download?path=start_server.py").data == b"print('hello')\n")

r = call("admin", "POST", "/api/upload", data={"mode": "file", "dir": "core", "file": (io.BytesIO(b"B = 1\n"), "b.py")}, content_type="multipart/form-data")
check("envoi d'un seul fichier dans le dossier ouvert", r.status_code == 200 and open(os.path.join(SITE, "core", "b.py")).read() == "B = 1\n")
r = call("admin", "POST", "/api/upload", data={"mode": "file", "dir": "core", "file": (io.BytesIO(b"x"), "../../evil.py")}, content_type="multipart/form-data")
check("envoi : le nom de fichier est nettoyé (pas de ../)", r.status_code == 200 and os.path.isfile(os.path.join(SITE, "core", "evil.py"))
      and not os.path.exists(os.path.join(tmp, "evil.py")))

zips = lambda: {f for f in os.listdir(tempfile.gettempdir()) if f.startswith("site-") and f.endswith(".zip")}  # noqa: E731
before_zips = zips()
r = call("admin", "GET", "/api/archive")
zf = zipfile.ZipFile(io.BytesIO(r.data))
names = set(zf.namelist())
check("archive : tous les fichiers du site", r.status_code == 200 and {"start_server.py", "core/a.py", "core/b.py", "binary.bin"} <= names)
check("archive : sans caches Python ni fichiers temporaires nginx", not any("__pycache__" in n or n.startswith("data/_run") for n in names))
r.close()
check("archive : fichier temporaire supprimé après l'envoi", zips() == before_zips)

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("start_server.py", "print('depuis le zip')\n")
    z.writestr("pages/index.txt", "page")
buf.seek(0)
r = call("admin", "POST", "/api/upload", data={"mode": "zip", "file": (buf, "site.zip")}, content_type="multipart/form-data")
check("dépôt d'un .zip : tout est extrait à la racine, l'existant est remplacé", r.get_json()["count"] == 2
      and open(os.path.join(SITE, "start_server.py")).read() == "print('depuis le zip')\n" and os.path.isfile(os.path.join(SITE, "pages", "index.txt")))
for evil in ("../evil.txt", "/tmp/evil.txt", "a/../../evil.txt"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ok.txt", "ok")
        z.writestr(evil, "mal")
    buf.seek(0)
    r = call("admin", "POST", "/api/upload", data={"mode": "zip", "file": (buf, "evil.zip")}, content_type="multipart/form-data")
    check(f"dépôt d'un .zip : chemin dangereux refusé sans rien écrire ({evil})", r.status_code == 400 and not os.path.exists(os.path.join(SITE, "ok.txt"))
          and not os.path.exists(os.path.join(tmp, "evil.txt")))
r = call("admin", "POST", "/api/upload", data={"mode": "zip", "file": (io.BytesIO(b"pas un zip"), "x.zip")}, content_type="multipart/form-data")
check("dépôt d'un .zip : fichier invalide refusé", r.status_code == 400 and r.get_json()["error"] == "bad_zip")
check("requêtes sans jeton CSRF refusées", apps["monitor"].test_client().open("/api/file?path=core/a.py", method="PUT", json={"content": "x"},
      headers={"X-Sid": sid["admin"], "X-Script-Name": "/x", "X-Requested-With": "fetch"}).status_code == 400)

# ── Fichiers : .gitignore, racine de la clé, lecture seule ──
open(os.path.join(SITE, ".env"), "w").write("SECRET=1\n")
os.makedirs(os.path.join(SITE, "secrets"), exist_ok=True)
open(os.path.join(SITE, "secrets", "key.txt"), "w").write("k")
open(os.path.join(SITE, "core", ".gitignore"), "w").write("local.py\n")
open(os.path.join(SITE, "core", "local.py"), "w").write("L = 1\n")
names = [e["name"] for e in call("admin", "GET", "/api/files").get_json()["entries"]]
check("gitignore : les fichiers et dossiers exclus sont invisibles (le .gitignore lui-même reste visible)",
      ".env" not in names and "secrets" not in names and ".gitignore" in names and "start_server.py" in names)
check("gitignore : un .gitignore de sous-dossier ne vaut que pour son dossier", "local.py" not in [e["name"] for e in call("admin", "GET", "/api/files?path=core").get_json()["entries"]]
      and "a.py" in [e["name"] for e in call("admin", "GET", "/api/files?path=core").get_json()["entries"]])
check("gitignore : lecture, écriture, suppression, téléchargement d'un fichier exclu refusés (404)",
      code("admin", "GET", "/api/file?path=.env") == 404 and code("admin", "PUT", "/api/file?path=.env", {"content": "x"}) == 404
      and code("admin", "DELETE", "/api/file?path=.env") == 404 and code("admin", "GET", "/api/download?path=.env") == 404
      and code("admin", "GET", "/api/file?path=secrets/key.txt") == 404 and code("admin", "GET", "/api/files?path=secrets") == 404)
check("gitignore : le fichier exclu n'a pas été touché", open(os.path.join(SITE, ".env")).read() == "SECRET=1\n")
r = call("admin", "POST", "/api/upload", data={"mode": "file", "dir": "", "file": (io.BytesIO(b"x"), ".env")}, content_type="multipart/form-data")
check("gitignore : l'envoi d'un fichier exclu est refusé", r.status_code == 404 and open(os.path.join(SITE, ".env")).read() == "SECRET=1\n")
zf = zipfile.ZipFile(io.BytesIO(call("admin", "GET", "/api/archive").data))
check("gitignore : l'archive suit les mêmes règles", ".env" not in zf.namelist() and "secrets/key.txt" not in zf.namelist() and "core/local.py" not in zf.namelist()
      and "core/__pycache__/a.pyc" not in zf.namelist() and ".gitignore" in zf.namelist() and "core/a.py" in zf.namelist())
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr(".env", "PIRATE=1")
    z.writestr("secrets/new.txt", "x")
    z.writestr("core/depuis_zip.py", "Z = 1\n")
buf.seek(0)
r = call("admin", "POST", "/api/upload", data={"mode": "zip", "file": (buf, "s.zip")}, content_type="multipart/form-data").get_json()
check("gitignore : dans un .zip déposé, les fichiers exclus sont sautés et comptés, le reste est extrait",
      r["count"] == 1 and r["skipped"] == 2 and open(os.path.join(SITE, ".env")).read() == "SECRET=1\n"
      and not os.path.exists(os.path.join(SITE, "secrets", "new.txt")) and os.path.isfile(os.path.join(SITE, "core", "depuis_zip.py")))

# racine de la clé : « site-version » et « system/ » appartiennent à root -> visibles mais en lecture seule
os.makedirs(os.path.join(SITE, "system"), exist_ok=True)
open(os.path.join(SITE, "site-version"), "w").write("{}\n")
open(os.path.join(SITE, "system", "check_usb.py"), "w").write("# root\n")
real_writable = fs._writable
RO_DIRS = {fs.ROOT, os.path.join(fs.ROOT, "system")}
fs._writable = lambda p: p not in RO_DIRS and real_writable(p)
root_list = call("admin", "GET", "/api/files").get_json()
ro = {e["name"]: e["ro"] for e in root_list["entries"]}
check("lecture seule : la racine n'est pas inscriptible, ses fichiers sont marqués, le dossier du site reste modifiable",
      root_list["writable"] is False and ro["site-version"] and ro["system"] and not ro["core"])
check("lecture seule : un fichier de system/ se lit mais ne s'enregistre pas",
      call("admin", "GET", "/api/file?path=system/check_usb.py").get_json() == {"content": "# root\n", "readonly": True}
      and code("admin", "PUT", "/api/file?path=system/check_usb.py", {"content": "x"}) == 403
      and open(os.path.join(SITE, "system", "check_usb.py")).read() == "# root\n")
check("lecture seule : suppression et envoi à la racine refusés (403)", code("admin", "DELETE", "/api/file?path=site-version") == 403
      and call("admin", "POST", "/api/upload", data={"mode": "file", "dir": "", "file": (io.BytesIO(b"x"), "nouveau.txt")}, content_type="multipart/form-data").status_code == 403
      and not os.path.exists(os.path.join(SITE, "nouveau.txt")))
check("lecture seule : un fichier modifiable se lit avec readonly = false", call("admin", "GET", "/api/file?path=core/a.py").get_json()["readonly"] is False)
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("site-version", "{\"pirate\": 1}")
    z.writestr("system/check_usb.py", "# pirate\n")
    z.writestr("core/restaure.py", "R = 1\n")
buf.seek(0)
r = call("admin", "POST", "/api/upload", data={"mode": "zip", "file": (buf, "restaure.zip")}, content_type="multipart/form-data").get_json()
check("lecture seule : un .zip qui contient system/ et site-version est extrait pour le reste, ces fichiers-là sont sautés",
      r["count"] == 1 and r["skipped"] == 2 and open(os.path.join(SITE, "site-version")).read() == "{}\n"
      and open(os.path.join(SITE, "system", "check_usb.py")).read() == "# root\n" and os.path.isfile(os.path.join(SITE, "core", "restaure.py")))
fs._writable = real_writable
check("racine : sans « site-version » au-dessus de start_server.py, on reste dans le dossier du site (et SITE_FILES_ROOT prime)",
      fs._default_root() == os.path.realpath(config.ROOT) or os.path.isfile(os.path.join(os.path.dirname(os.path.realpath(config.ROOT)), "site-version")))

# vue d'ensemble : pas de ports pour un simple membre ; Services (admin) : ports, actions, tunnel en premier
units_user = call("user", "GET", "/api/stats").get_json()["units"]
units_admin = call("admin", "GET", "/api/stats").get_json()["units"]
check("vue d'ensemble : ni ports ni boutons dans les données d'un membre, mais l'état reste",
      all("port" not in u and "managed" not in u and u["state"] in ("running", "stopped", "crashed") for u in units_user))
check("services (admin) : ports et actions possibles présents", all("port" in u for u in units_admin) and any(u.get("managed") for u in units_admin))
control.state.update(tunnel_enabled=True, tunnel_url="https://x.trycloudflare.com")
time.sleep(1.4)
units_admin = call("admin", "GET", "/api/stats").get_json()["units"]
check("services : le tunnel Cloudflare est en premier, suivi de la porte d'entrée", [u["id"] for u in units_admin][:2] == ["tunnel", "front"]
      and units_admin[0]["state"] == "running")
control.state.update(tunnel_enabled=False, tunnel_url=None)

def accueil_html(who):
    s = sid[who]
    return apps["accueil"].test_client().get("/", headers={"X-Sid": s, "X-Script-Name": f"/s/{s}/accueil"}).get_data(as_text=True)


# ── Route de secours (de bout en bout, avec de vrais sockets) ──
def http_req(path, method="GET", body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", ports["front"], timeout=10)
    c.request(method, path, body, headers or {})
    r = c.getresponse()
    out = (r.status, r.read().decode("utf-8", "replace"))
    c.close()
    return out


conf = nginx.render(registry.services())
check("nginx : taille max de 100 Mo pour le moniteur seulement", "client_max_body_size 100m;" in conf and conf.count("client_max_body_size 8m;") >= 2)
check("nginx : page de secours branchée sur les erreurs 502/503/504", "error_page 502 503 504 = @down_monitor;" in conf and "location @down_monitor {" in conf
      and "proxy_set_header X-Rescue 1;" in conf)
check("nginx : /_pa/ efface les en-têtes de session et de secours", 'proxy_set_header X-Rescue "";' in conf)

ms = sid["moderator"]
st, body = http_req(f"/s/{ms}/monitor/")
check("monitor actif : la vraie page", st == 200 and "Moniteur" in body and 'id="mon"' in body)
control.get("monitor").stop()
st, body = http_req(f"/s/{ms}/monitor/")
check("monitor arrêté : page de secours (503) avec bouton pour le modérateur", st == 503 and 'id="rescue-restart"' in body and "est arrêté" in body)
check("monitor arrêté : la page propose « Retour à l'accueil » (vers l'accueil de cette session)", 'id="rescue-home"' in body and f'/s/{ms}/accueil/' in body)
check("monitor arrêté : l'accueil montre le moniteur comme « arrêté » (grisé)", 'tile tile-monitor down' in accueil_html("user") and "arrêté" in accueil_html("user"))
st, body = http_req(f"/s/{sid['vip']}/monitor/")
check("monitor arrêté : un vip voit la page sans bouton", st == 503 and 'id="rescue-restart"' not in body and "modérateurs et les administrateurs" in body)
st, body = http_req(f"/s/{ms}/monitor/api/stats", headers={"X-Requested-With": "fetch"})
check("monitor arrêté : les appels de l'API reçoivent un 503 JSON « unavailable »", st == 503 and json.loads(body)["error"] == "unavailable")
st, body = http_req("/s/" + "z" * 30 + "/monitor/")
check("monitor arrêté : sans session valide, pas de page de secours", st == 401)
control.get("monitor").desired = True
st, body = http_req(f"/s/{ms}/monitor/")
check("monitor planté : le message le dit", st == 503 and "ne répond plus" in body)
control.get("monitor").desired = False
hdr = {"Content-Type": "application/json"}
st, _ = http_req("/_pa/rescue/restart", "POST", json.dumps({"sid": ms, "service": "monitor"}), hdr)
check("secours : sans jeton CSRF refusé", st == 400)
st, _ = http_req("/_pa/rescue/restart", "POST", json.dumps({"sid": sid["vip"], "service": "monitor"}), dict(hdr, **{"X-CSRF-Token": web.csrf_token(sid["vip"])}))
check("secours : un vip ne peut pas redémarrer le moniteur", st == 403 and control.get("monitor").status == "stopped")
st, _ = http_req("/_pa/rescue/restart", "POST", json.dumps({"sid": ms, "service": "accueil"}), dict(hdr, **{"X-CSRF-Token": web.csrf_token(ms)}))
check("secours : pas de bouton pour un service sans « rescue »", st == 403)
st, _ = http_req("/_pa/rescue/restart", "POST", json.dumps({"sid": ms, "service": "monitor"}), dict(hdr, **{"X-CSRF-Token": web.csrf_token(ms)}))
check("secours : un modérateur redémarre le moniteur", st == 200 and control.get("monitor").status == "running")
st, body = http_req(f"/s/{ms}/monitor/")
check("secours : le moniteur répond de nouveau", st == 200 and 'id="mon"' in body)
control.get("monitor").stop()
st, _ = http_req("/_pa/rescue/restart", "POST", json.dumps({"sid": sid["admin"], "service": "monitor"}), dict(hdr, **{"X-CSRF-Token": web.csrf_token(sid["admin"])}))
check("secours : un admin aussi", st == 200 and control.get("monitor").status == "running")
control.get("accueil").stop()
st, body = http_req(f"/s/{sid['admin']}/accueil/")
check("service arrêté sans secours : page claire, sans bouton", st == 503 and 'id="rescue-restart"' not in body)
check("accueil arrêté : pas de lien d'accueil mort, mais les autres services restent accessibles depuis la page",
      'id="rescue-home"' not in body and f'/s/{sid["admin"]}/monitor/' in body)
control.get("accueil").start()
st, _ = http_req("/_pa/anything", headers={"X-Rescue": "1", "X-Sid": ms, "X-Script-Name": f"/s/{ms}/monitor"})
check("la page de secours ne s'obtient pas en forgeant des en-têtes", st == 404)

# ── Restauration complète d'un monitor arrêté depuis le moniteur lui-même ──
check("le moniteur peut se redémarrer lui-même (après sa réponse)", code("admin", "POST", "/api/services/monitor/restart", {}) == 200)
time.sleep(2.5)
check("... et revient", control.get("monitor").status == "running")
st, body = http_req(f"/s/{ms}/monitor/")
check("... et sert de nouveau la page", st == 200)

control.clear()
front.shutdown()
shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{passed} vérifications passées")
