# coding: utf-8
"""Traductions du serveur : le chargeur (core/i18n.py) sur un faux dossier lang/, puis l'état du vrai dossier site/lang/.
    python tests/test_i18n.py"""
import json
import logging
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
sys.path.insert(0, HOME)

from core import config, i18n  # noqa: E402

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
logging.getLogger("core.i18n").addHandler(errors)
logging.getLogger("core.i18n").propagate = False

# ── le chargeur, sur un faux dossier lang/ ───────────────────────────────────
print("chargeur")
tmp = tempfile.mkdtemp()
real_dir = config.LANG_DIR
config.LANG_DIR = tmp
put(tmp, "en/_meta.json", {"name": "English", "status": "live"})
put(tmp, "en/common.json", {"core": {"hi": "Hello {name}", "only_en": "Only English"}})
put(tmp, "en/svc.json", {"title": "Service", "tab": {"a": "Tab A"}})
put(tmp, "en/_template.json", {"x": "template text"})
put(tmp, "fr/_meta.json", {"name": "Français", "status": "live"})
put(tmp, "fr/common.json", {"core": {"hi": "Salut auto {name}", "only_auto": "Seulement auto"}})
put(tmp, "fr/_state.json", {"core.hi": {"h": "abc"}})
put(tmp, "manual/fr/common.json", {"core": {"hi": "Salut {name}"}})
put(tmp, "de/_meta.json", {"name": "Deutsch", "status": "draft"})
put(tmp, "de/common.json", {"core": {"hi": "Hallo {name}"}})
put(tmp, "glossary.json", {"keep": ["Zevyk"]})
i18n.reset()

check("langues : les dossiers actifs, dans l'ordre ; manual/ et les brouillons n'en sont pas", i18n.available() == [("en", "English"), ("fr", "Français")])
check("la correction manuelle passe avant la traduction automatique", i18n.t("core.hi", "fr", name="Zev") == "Salut Zev")
check("sans correction manuelle, la traduction automatique est utilisée", i18n.t("core.only_auto", "fr") == "Seulement auto")
check("ni l'une ni l'autre : l'anglais", i18n.t("core.only_en", "fr") == "Only English" and i18n.t("svc.title", "fr") == "Service")
check("fichier d'un service : clés préfixées par son nom, sous-groupes aplatis", i18n.t("svc.tab.a", "en") == "Tab A")
check("common.json : aucun préfixe", i18n.t("core.hi", "en", name="Zev") == "Hello Zev")
check("clé inconnue : la clé elle-même", i18n.t("nope.key", "fr") == "nope.key")
check("langue inconnue : la langue par défaut", i18n.t("core.hi", "zz", name="A") == i18n.t("core.hi", config.DEFAULT_LANG, name="A"))
check("variable manquante : le texte tel quel, sans erreur", i18n.t("core.hi", "en") == "Hello {name}")
check("les fichiers commençant par « _ » ne sont pas des textes (_meta, _state, _template)", i18n.t("_template.x", "en") == "_template.x" and not any(k.startswith("_") for k in i18n._langs["fr"]["strings"]))
check("brouillon : invisible et invalide", not i18n.is_valid("de"))
put(tmp, "de/_meta.json", {"name": "Deutsch", "status": "live"})
i18n.reset()
check("brouillon activé : la langue apparaît, avec son nom", i18n.is_valid("de") and ("de", "Deutsch") in i18n.available() and i18n.t("core.hi", "de", name="A") == "Hallo A")
check("choix de langue : l'en-tête du navigateur, puis le profil", i18n.pick(header="de-DE,de;q=0.9,en;q=0.5") == "de" and i18n.pick(user_lang="fr", header="de") == "fr")
check("rien de tout ça n'a produit d'erreur", errors.msgs == [])

print("pannes (le site ne doit jamais tomber)")
put(tmp, "manual/fr/svc.json", "{ ceci n'est pas du JSON", raw=True)
put(tmp, "fr/liste.json", ["pas", "un", "objet"])
errors.msgs.clear()
try:
    i18n.reset()
    survived = True
except Exception:                                                              # noqa: BLE001
    survived = False
check("fichier illisible ou de mauvaise forme : ignoré, pas d'exception", survived)
check("... signalé dans le journal (un message par fichier)", len(errors.msgs) == 2 and all("lang" in m or "fichier" in m for m in errors.msgs))
check("... et le reste de la langue fonctionne", i18n.t("core.hi", "fr", name="Z") == "Salut Z" and i18n.t("svc.title", "fr") == "Service")
os.remove(os.path.join(tmp, "manual", "fr", "svc.json"))
os.remove(os.path.join(tmp, "fr", "liste.json"))
put(tmp, "fr/_meta.json", "pas du json", raw=True)
errors.msgs.clear()
i18n.reset()
check("_meta.json illisible : la langue reste disponible, nommée par son code", i18n.is_valid("fr") and ("fr", "fr") in i18n.available())
shutil.rmtree(os.path.join(tmp, "en"))
errors.msgs.clear()
i18n.reset()
check("sans lang/en : signalé, les textes retombent sur les clés, pas d'exception", any("lang/en" in m for m in errors.msgs) and i18n.t("core.only_en", "fr") == "core.only_en")
config.LANG_DIR = os.path.join(tmp, "absent")
errors.msgs.clear()
i18n.reset()
check("dossier lang/ absent : signalé, aucune langue, pas d'exception", i18n.available() == [] and len(errors.msgs) == 1 and i18n.t("a.b") == "a.b")
shutil.rmtree(tmp, ignore_errors=True)

# ── le vrai dossier site/lang/ ───────────────────────────────────────────────
print("le vrai dossier lang/")
config.LANG_DIR = real_dir
errors.msgs.clear()
i18n.reset()
LANG = real_dir
PH = re.compile(r"\{[^{}]*\}")


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def layer(folder):
    out = {}
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".json") and not name.startswith("_"):
                out[name[:-5]] = i18n._flatten(read(os.path.join(folder, name)), "" if name == "common.json" else f"{name[:-5]}.")
    return out


codes = [c for c in sorted(os.listdir(LANG)) if re.match(r"^[a-z]{2,3}$", c) and os.path.isdir(os.path.join(LANG, c))]
check("la source anglaise existe et se charge sans erreur", "en" in codes and i18n.is_valid("en") and errors.msgs == [])
check("chaque dossier de langue a un _meta.json avec un nom", all(read(os.path.join(LANG, c, "_meta.json")).get("name") for c in codes))
en = layer(os.path.join(LANG, "en"))
services = {d for d in os.listdir(os.path.join(HOME, "services")) if os.path.isdir(os.path.join(HOME, "services", d))}
stray = [ns for ns in en if ns != "common" and not ns.startswith("_") and ns not in services]
check("chaque fichier lang/en/<nom>.json correspond à un service qui existe : " + str(stray), not stray)
check("common.json ne contient plus de bloc _meta (le nom est dans _meta.json)", "_meta" not in read(os.path.join(LANG, "en", "common.json")))
en_keys = {k: v for ns, d in en.items() if not ns.startswith("_") for k, v in d.items()}
for code in codes:
    if code == "en":
        continue
    for label, folder in (("traduction automatique", os.path.join(LANG, code)), ("corrections manuelles", os.path.join(LANG, "manual", code))):
        data = layer(folder)
        flat = {k: v for d in data.values() for k, v in d.items()}
        orphans = sorted(set(flat) - set(en_keys))
        check(f"{code}, {label} : aucune clé qui n'existe plus en anglais {orphans[:3]}", not orphans)
        bad = sorted(k for k, v in flat.items() if k in en_keys and sorted(PH.findall(v)) != sorted(PH.findall(en_keys[k])))
        check(f"{code}, {label} : mêmes variables {{…}} que l'anglais {bad[:3]}", not bad)
        ghost = sorted(ns for ns in data if ns not in en)
        check(f"{code}, {label} : pas de fichier sans équivalent anglais {ghost}", not ghost)
for code in codes:
    if code != "en":
        mine = i18n._langs[code]["strings"] if i18n.is_valid(code) else {}
        print(f"  info  {code} : {len(mine)} textes sur {len(en_keys)}" + ("" if len(mine) >= len(en_keys) else " (le reste s'affiche en anglais)"))

print(f"\n{ok} vérifications réussies, {fail} échec(s).")
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
