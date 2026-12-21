# coding: utf-8
"""Test de la messagerie (sans réseau : la session est simulée).  python tests/test_messagerie.py"""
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
for name in ("accueil", "support", "messagerie"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, registry, sessions, web  # noqa: E402

registry.discover()
svc = registry.get("messagerie")
USERS = {}
for uid, (name, role) in enumerate([("kiwi", "user"), ("echo", "user"), ("nova", "admin"), ("boss", "owner"), ("inv", "guest")], 1):
    USERS[name] = auth.User(id=uid, pseudo=name, email=None, role=role, base_role=role, is_guest=role == "guest",
                            lang="fr", theme=None, banned=False, ban_reason="", terms_ok=True)
sessions.get = lambda sid: types.SimpleNamespace(user=USERS[sid], token="t") if sid in USERS else None
app = web.create_app(svc)


def client(sid):
    c = app.test_client()
    c.environ_base["HTTP_X_SID"] = sid
    c.environ_base["HTTP_X_CSRF_TOKEN"] = web.csrf_token(sid)
    return c


C = {n: client(n) for n in USERS}
for c in C.values():
    assert c.get("/").status_code == 200
dm = C["kiwi"].post("/api/direct", json={"pseudo": "Echo"}).get_json()["room"]
assert C["kiwi"].post("/api/send", json={"room": dm, "body": "salut"}).status_code == 200
assert [r for r in C["echo"].get("/api/state").get_json()["rooms"] if r["id"] == dm][0]["unread"] == 1
for who in ("nova", "inv"):
    assert C[who].get(f"/api/state?room={dm}").get_json()["room"] is None, who
seen = C["boss"].get(f"/api/state?room={dm}").get_json()["room"]
assert seen["messages"][0]["body"] == "salut" and not seen["write"]
assert C["boss"].post("/api/send", json={"room": dm, "body": "x"}).status_code == 403
assert C["inv"].post("/api/send", json={"room": 1, "body": "x"}).status_code == 403
g = C["kiwi"].post("/api/create", json={"name": "Potes", "public": False}).get_json()["room"]
code = C["kiwi"].get(f"/api/state?room={g}").get_json()["room"]["code"]
assert C["echo"].post("/api/join_code", json={"code": code}).status_code == 200
assert C["echo"].post("/api/group", json={"room": g, "what": "kick", "target": 1}).status_code == 403
assert C["kiwi"].post("/api/group", json={"room": g, "what": "kick", "target": 2}).status_code == 200
assert C["echo"].get(f"/api/state?room={g}").get_json()["room"] is None
import importlib  # noqa: E402
ms = importlib.import_module("msg_lib.store")
db = ms.Store(os.path.join(tmp, "data", "messagerie"))
for n in range(505):
    db.send(USERS["kiwi"], g, f"m{n}")
assert len(db.open(USERS["kiwi"], g, 0)["messages"]) == 500
print("OK")
