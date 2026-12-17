# coding: utf-8
"""Traductions du relais : le chargeur (hub/i18n.py) sur un faux dossier lang/, puis l'état du vrai dossier pa/lang/.
    python test/test_i18n.py"""
import json
import logging
import os
import re
import shutil
import sys
import tempfile

PA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PA)

from hub import config, i18n  # noqa: E402

ok = fail = 0


def check(name, cond):
    global ok, fail
    print(("  ok   " if cond else "  FAIL ") + name)
    if cond:
        ok += 1
    else:
        fail += 1


def put(root, rel, data, raw=False):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(data if raw else json.dumps(data, ensure_ascii=False))


class Catch(logging.Handler):
    def __init__(self):
        super().__init__(logging.ERROR)
        self.msgs = []

    def emit(self, record):
        self.msgs.append(record.getMessage())


errors = Catch()
logging.getLogger("hub.i18n").addHandler(errors)
logging.getLogger("hub.i18n").propagate = False

print("chargeur")
tmp = tempfile.mkdtemp()
real_dir = config.LANG_DIR
config.LANG_DIR = tmp
put(tmp, "en/_meta.json", {"name": "English"})
put(tmp, "en/common.json", {"login": {"title": "Log in", "hello": "Hi {name}"}, "only_en": "Only English"})
put(tmp, "fr/_meta.json", {"name": "Français"})
put(tmp, "fr/common.json", {"login": {"title": "Connexion auto", "hello": "Salut auto {name}"}})
put(tmp, "manual/fr/common.json", {"login": {"title": "Connexion"}})
put(tmp, "de/_meta.json", {"name": "Deutsch", "status": "draft"})
put(tmp, "de/common.json", {"login": {"title": "Anmelden"}})
i18n.load()
check("langues : dossiers actifs ; manual/ et brouillons exclus", i18n.available() == [("en", "English"), ("fr", "Français")])
check("la correction manuelle passe avant l'automatique", i18n.t("login.title", "fr") == "Connexion")
check("sinon l'automatique, sinon l'anglais, sinon la clé", i18n.t("login.hello", "fr", name="A") == "Salut auto A" and i18n.t("only_en", "fr") == "Only English" and i18n.t("zz.zz", "fr") == "zz.zz")
check("brouillon : invalide", not i18n.is_valid("de"))
check("langue du visiteur : session, en-tête, défaut", i18n.pick(session_lang="fr") == "fr" and i18n.pick(header="fr-FR,fr;q=0.9") == "fr" and i18n.pick() == "en")
put(tmp, "manual/fr/common.json", "{ pas du json", raw=True)
errors.msgs.clear()
try:
    i18n.load()
    survived = True
except Exception:                                                              # noqa: BLE001
    survived = False
check("fichier illisible : ignoré et signalé, le relais ne tombe pas", survived and len(errors.msgs) == 1 and i18n.t("login.title", "fr") == "Connexion auto")
config.LANG_DIR = os.path.join(tmp, "absent")
errors.msgs.clear()
i18n.load()
check("dossier lang/ absent : signalé, aucune langue, pas d'exception", i18n.available() == [] and len(errors.msgs) == 1 and i18n.t("a.b") == "a.b")
shutil.rmtree(tmp, ignore_errors=True)

print("le vrai dossier lang/")
config.LANG_DIR = real_dir
errors.msgs.clear()
i18n.load()
PH = re.compile(r"\{[^{}]*\}")


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def layer(folder):
    flat = {}
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".json") and not name.startswith("_"):
                flat.update(i18n._flatten(read(os.path.join(folder, name)), "" if name == "common.json" else f"{name[:-5]}."))
    return flat


codes = [c for c in sorted(os.listdir(real_dir)) if re.match(r"^[a-z]{2,3}$", c) and os.path.isdir(os.path.join(real_dir, c))]
check("la source anglaise existe et se charge sans erreur", "en" in codes and i18n.is_valid("en") and errors.msgs == [])
check("chaque dossier de langue a un _meta.json avec un nom", all(read(os.path.join(real_dir, c, "_meta.json")).get("name") for c in codes))
en = layer(os.path.join(real_dir, "en"))
for code in codes:
    if code == "en":
        continue
    for label, folder in (("traduction automatique", os.path.join(real_dir, code)), ("corrections manuelles", os.path.join(real_dir, "manual", code))):
        flat = layer(folder)
        orphans = sorted(set(flat) - set(en))
        check(f"{code}, {label} : aucune clé qui n'existe plus en anglais {orphans[:3]}", not orphans)
        bad = sorted(k for k, v in flat.items() if k in en and sorted(PH.findall(v)) != sorted(PH.findall(en[k])))
        check(f"{code}, {label} : mêmes variables {{…}} que l'anglais {bad[:3]}", not bad)
    mine = i18n._langs[code]["strings"] if i18n.is_valid(code) else {}
    print(f"  info  {code} : {len(mine)} textes sur {len(en)}")

print(f"\n{ok} vérifications réussies, {fail} échec(s).")
sys.exit(1 if fail else 0)
