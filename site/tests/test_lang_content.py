# coding: utf-8
"""Les textes des services et des jeux sont tous dans lang/ (donc traduisibles) : nom et description, textes des clients de jeu, catégories du quiz.
    python tests/test_lang_content.py"""
import glob
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"), PA_URL="https://pa.test",
                  PA_SERVER_SECRET="s" * 40, LOCAL_SECRET="l" * 40, DEFAULT_LANG="en")
sys.path.insert(0, HOME)
os.makedirs(os.path.join(tmp, "data", "themes"))

from core import i18n, registry  # noqa: E402

i18n.reset()
registry.discover()
fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
        print("ÉCHEC :", name)


def flat(d, pre=""):
    out = {}
    for k, v in d.items():
        out.update(flat(v, pre + k + ".") if isinstance(v, dict) else {pre + k: v})
    return out


def load(rel):
    try:
        with open(os.path.join(HOME, "lang", rel), encoding="utf-8") as f:
            return flat(json.load(f))
    except OSError:
        return {}


ph = lambda t: sorted(re.findall(r"\{[^{}]*\}", t))        # noqa: E731
GAMES = sorted(os.path.basename(os.path.dirname(f)) for f in glob.glob(os.path.join(HOME, "services", "games", "games", "*", "game.json"))
               if not os.path.basename(os.path.dirname(f)).startswith("_"))

# ── nom et description : lang/<langue>/<service>.json, « meta.* » (jeux : games.json, « g.<id>.* ») ──
for f in glob.glob(os.path.join(HOME, "services", "*", "service.json")):
    sid = os.path.basename(os.path.dirname(f))
    if sid.startswith("_"):
        continue
    en = load(f"en/{sid}.json")
    check(f"{sid} : meta.name et meta.description dans lang/en", bool(en.get("meta.name")) and bool(en.get("meta.description")))
    svc = registry.get(sid)
    check(f"{sid} : le nom vient de lang/ (en)", svc and svc.name("en") == en.get("meta.name"))
    es = {**load(f"es/{sid}.json"), **load(f"manual/es/{sid}.json")}
    check(f"{sid} : nom et description espagnols", bool(es.get("meta.name")) and svc.name("es") == es["meta.name"]
          and svc.description("es") == es["meta.description"])
    fr = {**load(f"fr/{sid}.json"), **load(f"manual/fr/{sid}.json")}
    check(f"{sid} : nom français", bool(fr.get("meta.name")) and svc.name("fr") == fr["meta.name"])
check("un service inconnu de la langue retombe sur l'anglais", registry.get("games").name("de") == load("en/games.json")["meta.name"])

# ── jeux ──
en_games = load("en/games.json")
fr_games = {**load("fr/games.json"), **load("manual/fr/games.json")}
es_games = {**load("es/games.json"), **load("manual/es/games.json")}
for gid in GAMES:
    for part in ("name", "description"):
        check(f"{gid} : g.{gid}.{part} en anglais, français et espagnol", all(x.get(f"g.{gid}.{part}") for x in (en_games, fr_games, es_games)))
check("la description anglaise de GeGuess est bien en anglais", "monument" not in en_games["g.geguess.description"].lower().replace("landmark", ""))
for key, text in en_games.items():
    if key.startswith(("s.", "g.", "meta.")):
        for lang, d in (("fr", fr_games), ("es", es_games)):
            check(f"{key} : {lang} présent, mêmes {{variables}}", key in d and ph(d[key]) == ph(text))

# ── clients de jeu : aucun texte en dur, toutes les clés lues existent ──
for js in glob.glob(os.path.join(HOME, "services", "games", "games", "*", "client*.js")):
    gid, name = os.path.basename(os.path.dirname(js)), os.path.basename(js)
    if gid.startswith("_"):
        continue
    src = open(js, encoding="utf-8").read()
    group = "client" if name == "client.js" else name[7:-3]
    check(f"{gid}/{name} : pas de dictionnaire de langues en dur", not re.search(r"\bfr:\s*\{", src) and "game.lang ===" not in src)
    used = set(re.findall(r"\b(?:L|T)\.(\w+)", src)) | set(re.findall(r"\btr\(\"(\w+)\"\s*[,)]", src)) | set(re.findall(r"game\.s\.(\w+)", src))
    have = {k[len(f"s.{gid}.{group}."):] for k in en_games if k.startswith(f"s.{gid}.{group}.")}
    check(f"{gid}/{name} : clés lues absentes de lang/en : {sorted(used - have)}", used <= have)
    check(f"{gid}/{name} : chaque groupe de textes a son client", bool(have))

# ── quiz : une catégorie par identifiant de l'API ──
src = open(os.path.join(HOME, "services", "games", "games", "quiz", "api.py"), encoding="utf-8").read()
ids = re.findall(r"\((\d+), \"[^\"]+\"\)", re.search(r"CATS = \[.*?\n\]", src, re.S).group(0))
check("quiz : 24 catégories", len(ids) == 24)
for cid in ids:
    key = f"s.quiz.cats.c{cid}"
    check(f"{key} : en, fr, es", all(d.get(key) for d in (en_games, fr_games, es_games)))

# ── ce que reçoit le navigateur ──
sec = i18n.section("games.s.quiz.client", "es")
check("section « quiz » en espagnol", sec["title"] == "Quiz" and sec["start"] == "Empezar" and "intro" in sec)
check("section : une langue qui n'a pas la clé retombe sur l'anglais", i18n.section("games.s.snake.client", "de")["score"] == "Score")

print(f"\n{'TOUT EST BON' if not fails else str(len(fails)) + ' échec(s)'}")
sys.exit(1 if fails else 0)
