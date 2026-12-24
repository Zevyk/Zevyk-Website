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
dm = C["kiwi"].post("/api/direct", json={"id": 2}).get_json()["room"]
assert C["kiwi"].post("/api/send", json={"room": dm, "body": "salut"}).status_code == 200
assert [r for r in C["echo"].get("/api/state").get_json()["rooms"] if r["id"] == dm][0]["unread"] == 1
for who in ("nova", "inv"):
    assert C[who].get(f"/api/state?room={dm}").get_json()["room"] is None, who
assert [r for r in C["kiwi"].get("/api/state").get_json()["rooms"] if r["id"] == dm][0]["peer"] == 2
m = C["echo"].get(f"/api/state?room={dm}").get_json()["room"]["messages"][0]
assert m["uid"] == 1 and "avatar" in m
assert C["boss"].get(f"/api/state?room={dm}").get_json()["room"] is None          # plus de supervision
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

get = lambda who, room, staff=0: C[who].get(f"/api/state?room={room}&staff={staff}").get_json()["room"]["messages"]
post = lambda who, what, **d: C[who].post("/api/" + what, json=d)
def send(who, body, room=1, **d):
    assert post(who, "send", room=room, body=body, **d).status_code == 200
    return get(who, room)[-1]["id"]
a = send("kiwi", "v1"); b = send("echo", "réponse", reply=a)
assert post("kiwi", "edit", id=a, body="v2").status_code == 200
assert get("echo", 1)[-1]["re"]["body"] == "v2"
assert post("kiwi", "delete", id=a).status_code == 200
assert get("echo", 1)[-2] == {"id": a, "hidden": True} and get("echo", 1)[-1]["re"] == {"gone": True}
assert get("echo", 1, 1)[-2] == {"id": a, "hidden": True}                  # un membre ne force pas la vue staff
x = get("nova", 1, 1)[-2]
assert x["body"] == "v2" and x["deleted"] == 1 and x["history"][0]["body"] == "v1"
assert post("echo", "erase", id=a).status_code == 403 and post("nova", "erase", id=a).status_code == 200
assert get("nova", 1, 1)[-2] == {"id": a, "hidden": True}
assert post("nova", "report", id=b).status_code == 403 and post("echo", "report", id=b).status_code == 400
# signalement : sans admin concerné -> admins ; admin concerné -> propriétaire seul
ss = importlib.import_module("support_lib.store")
sup = ss.Store(os.path.join(tmp, "data", "support"))
assert post("kiwi", "report", id=b, why="pénible").status_code == 200
n = send("nova", "moi admin")
assert post("kiwi", "report", id=n).status_code == 200
with sup.tx() as c:
    t1, t2 = c.execute("SELECT * FROM tickets ORDER BY id").fetchall()
    assert (t1["scope"], t2["scope"]) == ("admin", "owner")
    assert "réponse" in sup.messages(c, t1["id"], notes=True)[-1]["body"]
    assert all("réponse : " not in m["body"] for m in sup.messages(c, t1["id"]))
    assert sup.archive(c, [t1["id"]]) == 1
    assert not c.execute("SELECT 1 FROM messages WHERE ticket=?", (t1["id"],)).fetchone()
assert [p["id"] for p in C["kiwi"].get("/api/people").get_json()["people"]] == [4, 2, 3]     # ordre des pseudos
assert C["inv"].get("/api/people").status_code == 403
USERS["kiwi"] = auth.User(**{**USERS["kiwi"].__dict__, "pseudo": "mango"})
C["kiwi"].get("/")
k = send("kiwi", "salut")
assert get("echo", 1)[-1]["pseudo"] == "mango" and post("echo", "direct", id=1).get_json()["room"] == dm
print("OK")
