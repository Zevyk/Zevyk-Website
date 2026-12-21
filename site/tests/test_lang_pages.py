# coding: utf-8
"""Les vraies pages en espagnol, en français et en anglais : cartes de l'accueil, liste et fiches des jeux, textes envoyés aux jeux.
Sans réseau ni PythonAnywhere (la session est simulée). Lancer : python tests/test_lang_pages.py"""
import json
import os
import re
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
tmp = tempfile.mkdtemp()
os.environ.update(HOME_ENV_FILE=os.path.join(tmp, "home.env"), HOME_DATA_DIR=os.path.join(tmp, "data"),
                  HOME_SERVICES_DIR=os.path.join(tmp, "services"), PA_URL="https://pa.test", PA_SERVER_SECRET="s" * 40,
                  LOCAL_SECRET="l" * 40, DEFAULT_LANG="en")
os.makedirs(os.path.join(tmp, "data", "themes"))
os.makedirs(os.environ["HOME_SERVICES_DIR"])
for name in ("accueil", "games"):
    shutil.copytree(os.path.join(HOME, "services", name), os.path.join(os.environ["HOME_SERVICES_DIR"], name),
                    ignore=shutil.ignore_patterns("__pycache__"))
sys.path.insert(0, HOME)

from core import auth, registry, sessions, web  # noqa: E402

registry.discover()
USERS = {lang: auth.User(id=i, pseudo=f"u_{lang}", email=None, role="user", base_role="user", is_guest=False, lang=lang, theme=None,
                         banned=False, ban_reason="", terms_ok=True) for i, lang in enumerate(("es", "fr", "en"), 1)}
sessions.get = lambda sid: types.SimpleNamespace(user=USERS[sid], token=sid) if sid in USERS else None
apps = {n: web.create_app(registry.get(n)) for n in ("accueil", "games")}
fails = []


def check(name, cond):
    if not cond:
        fails.append(name)
        print("ÉCHEC :", name)


def page(app, lang, path):
    c = apps[app].test_client()
    c.environ_base["HTTP_X_SID"] = lang
    r = c.get(path)
    return r.status_code, r.get_data(as_text=True)


def cfg_of(html):
    return json.loads(re.search(r'id="gh-cfg">(.*?)</script>', html, re.S).group(1))


expected = {"es": ("Juegos", "Tres en raya", "Contra el bot, dos en la misma pantalla o en línea."),
            "fr": ("Jeux", "Morpion", "Contre le bot, à deux sur le même écran ou en ligne."),
            "en": ("Games", "Tic-tac-toe", "Against the bot, two on one screen, or online.")}
for lang, (tile, game, desc) in expected.items():
    st, html = page("accueil", lang, "/")
    check(f"{lang} : accueil 200 et carte « {tile} »", st == 200 and tile in html)
    check(f"{lang} : description de la carte des jeux", registry.get("games").description(lang) in html)
    st, html = page("games", lang, "/")
    check(f"{lang} : liste des jeux : « {game} »", st == 200 and game in html and desc in html)
    st, html = page("games", lang, "/game/quiz")
    check(f"{lang} : fiche du quiz", st == 200)
    st, html = page("games", lang, "/play/quiz")
    check(f"{lang} : /play/quiz", st == 200)
    s = cfg_of(html)["s"]
    check(f"{lang} : le quiz reçoit ses textes ({len(s)} clés)", len(s) > 40 and s["title"] == "Quiz")
    st, html = page("games", lang, "/play/geguess")
    check(f"{lang} : geguess reçoit ses textes", st == 200 and len(cfg_of(html)["s"]) >= 55)
    st, html = page("games", lang, "/play/snake")
    check(f"{lang} : snake reçoit ses textes", st == 200 and set(cfg_of(html)["s"]) == {"score", "best", "over", "hint"})
    for gid, mode, keys in (("morpion", "bot", {"ai", "level", "tally"}), ("morpion", "local", {"turn", "tally"}), ("ppc", "bot", {"bot", "gwin"}),
                            ("ppc", "local", {"pass", "reveal"})):
        st, html = page("games", lang, f"/play/{gid}?mode={mode}")
        check(f"{lang} : {gid} ({mode}) reçoit les textes de son mode", st == 200 and keys <= set(cfg_of(html)["s"]))
check("es : textes du quiz en espagnol", cfg_of(page("games", "es", "/play/quiz")[1])["s"]["start"] == "Empezar")
check("fr : textes du quiz en français", cfg_of(page("games", "fr", "/play/quiz")[1])["s"]["start"] == "Commencer")
check("en : textes du quiz en anglais", cfg_of(page("games", "en", "/play/quiz")[1])["s"]["start"] == "Start")
check("es : jeu à plusieurs modes, textes du mode en espagnol", cfg_of(page("games", "es", "/play/morpion?mode=bot")[1])["s"]["ai"] == "La IA está pensando…")
check("es : messages de géguess en espagnol", cfg_of(page("games", "es", "/play/geguess")[1])["s"]["quit"] == "Salir")

shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{'TOUT EST BON' if not fails else str(len(fails)) + ' échec(s)'}")
sys.exit(1 if fails else 0)
