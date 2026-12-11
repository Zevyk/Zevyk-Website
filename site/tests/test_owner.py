# coding: utf-8
"""Le rôle « owner » (propriétaire) est reconnu partout où un rôle compte. Lancer : python tests/test_owner.py"""
import json
import logging
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"), HOME_SERVICES_DIR=os.path.join(tmp, "services"),
                  PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40, LOCAL_SECRET="l" * 40, DEFAULT_LANG="fr")
os.makedirs(os.path.join(tmp, "data", "themes"))
os.makedirs(os.path.join(tmp, "services", "demo"))
json.dump({"id": "demo", "port": 5990, "access": "owner", "name": {"fr": "Démo", "en": "Demo"}}, open(os.path.join(tmp, "services", "demo", "service.json"), "w"))
open(os.path.join(tmp, "services", "demo", "app.py"), "w").write("def register(app, svc):\n    pass\n")
sys.path.insert(0, HOME)
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


from core import auth, registry  # noqa: E402

owner = auth.User.from_api({"id": 1, "pseudo": "Moi", "role": "owner", "base_role": "owner"})
admin = auth.User.from_api({"id": 2, "pseudo": "A", "role": "admin", "base_role": "admin"})
check("le rôle « owner » envoyé par PythonAnywhere est gardé (il ne redevient pas invité)", owner.role == "owner")
check("owner est au-dessus d'admin : il a tous les droits d'un admin, l'inverse est faux",
      owner.at_least("admin") and owner.at_least("owner") and admin.at_least("admin") and not admin.at_least("owner"))
services = registry.discover()
check("un service peut exiger le rôle owner (access)", [s.id for s in services] == ["demo"] and services[0].can_open(owner) and not services[0].can_open(admin))

sys.path.insert(0, os.path.join(HOME, "services", "cloud"))
sys.path.insert(0, os.path.join(HOME, "services", "youtube"))
from cloud_lib import store as cloud_store  # noqa: E402
from youtube_lib.manager import Manager  # noqa: E402

check("cloud : le propriétaire a un espace illimité comme les admins", "owner" in cloud_store.UNLIMITED_ROLES)
mgr = Manager(os.path.join(tmp, "yt"), logging.getLogger("test"))
check("youtube : le propriétaire a la limite des admins (pas 0)", mgr.limit_for("owner") == mgr.limit_for("admin") and mgr.limit_for("owner") > 0)
print(f"\n{passed} vérifications passées")
