#!/usr/bin/env python3
# coding: utf-8
"""Accès de secours : mot de passe, code par mail (web seulement), blocage par canal, sessions sans PythonAnywhere."""
import os
import re
import sys
import tempfile

SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp()
ENV = os.path.join(TMP, ".env")
with open(ENV, "w") as f:
    f.write("PA_URL=https://exemple.invalid\nPA_SERVER_SECRET=" + "x" * 40 + "\nRESCUE_PASSWORD=motdepasse-tres-long\n"
            "RESCUE_OWNER_ID=1\nRESCUE_EMAIL=moi@exemple.invalid\nSMTP_HOST=smtp.invalid\nMAIL_SECURITY=security@exemple.invalid\n")
os.environ.update(HOME_ENV_FILE=ENV, HOME_DATA_DIR=os.path.join(TMP, "data"))
sys.path.insert(0, SITE)

from core import config, gateway, mailer, nginx, pa, registry, rescue, sessions, web  # noqa: E402

sent = []
mailer.send = lambda to, subject, body: sent.append((to, body)) or True
pa.transport = lambda *a, **k: (_ for _ in ()).throw(AssertionError("PythonAnywhere appelé en mode secours"))
fails = []


def check(name, ok):
    print(("ok  " if ok else "ÉCHEC :"), name)
    if not ok:
        fails.append(name)


rescue.setup()
env = open(ENV).read()
check("le mot de passe en clair est remplacé par son empreinte", "motdepasse-tres-long" not in env and "RESCUE_PASSWORD_HASH=scrypt$" in env)
registry.discover()
gw = gateway.create_app().test_client()
lan, webch = {"X-Channel": "lan"}, {"X-Channel": "web"}
good = {"password": "motdepasse-tres-long"}

check("sans canal (hors nginx) : rien", gw.get("/_pa/rescue").status_code == 404)
check("page affichée", gw.get("/_pa/rescue", headers=lan).status_code == 200)
r = gw.post("/_pa/rescue", data=good, headers=lan)
check("local : le mot de passe suffit, sans mail", r.status_code == 303 and "/monitor/" in r.headers["Location"] and not sent)
sid = r.headers["Location"].split("/")[2]
app = web.create_app(registry.get("monitor")).test_client()
head = {"X-Sid": sid, "X-Script-Name": f"/s/{sid}/monitor", "X-Channel": "lan"}
page = app.get("/", headers=head)
html = page.get_data(as_text=True)
check("moniteur : services, fichiers, terminal ; pas de comptes", page.status_code == 200 and all(f'data-tab="{t}"' in html for t in ("services", "files", "terminal", "logs")) and 'data-tab="accounts"' not in html)
check("WebSocket en ws:// sur le réseau local", " ws://" in page.headers["Content-Security-Policy"])
check("la session locale ne vaut rien par internet", app.get("/", headers=dict(head, **{"X-Channel": "web"})).status_code == 401)

r = gw.post("/_pa/rescue", data=good, headers=webch)
body = r.get_data(as_text=True)
ticket = re.search(r'name="ticket" value="([^"]+)"', body)
check("internet : un code est envoyé, pas de session", r.status_code == 200 and ticket and len(sent) == 1)
code = re.search(r"Code : (\d{6})", sent[-1][1]).group(1)
wrong = "000000" if code != "000000" else "111111"
check("code faux refusé", gw.post("/_pa/rescue", data={"ticket": ticket[1], "code": wrong}, headers=webch).status_code == 401)
r = gw.post("/_pa/rescue", data={"ticket": ticket[1], "code": code}, headers=webch)
check("bon code : session ouverte", r.status_code == 303)
check("code à usage unique", gw.post("/_pa/rescue", data={"ticket": ticket[1], "code": code}, headers=webch).status_code == 401)

for _ in range(5):
    gw.post("/_pa/rescue", data={"password": "faux"}, headers=webch)
check("blocage internet après 5 essais", gw.post("/_pa/rescue", data=good, headers=webch).status_code == 429)
check("le local n'est pas bloqué", gw.post("/_pa/rescue", data=good, headers=lan).status_code == 303)

conf = nginx.render(registry.services(), lan=True)
check("nginx : port local réservé aux adresses privées, canaux distincts", "listen 0.0.0.0:5080;" in conf and "deny all;" in conf and "set $hub_channel lan;" in conf and "set $hub_channel web;" in conf)
check("nginx : pas de port local sans mot de passe", "0.0.0.0" not in nginx.render(registry.services()))
with open(os.path.join(TMP, "n.conf"), "w") as f:
    f.write(conf)
print("\nTOUT EST BON" if not fails else f"\n{len(fails)} échec(s)")
sys.exit(1 if fails else 0)
