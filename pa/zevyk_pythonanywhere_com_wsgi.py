# coding: utf-8
# ─────────────────────────────────────────────────────────────────────────────
# À COLLER EN ENTIER dans le fichier WSGI de PythonAnywhere
# (onglet Web > « WSGI configuration file » : remplace tout son contenu), puis bouton Reload.
#
# - retrouve tout seul le dossier pa/ (le dossier qui contient « hub/ » et « wsgi.py ») ;
# - branche l'amorceur de mise à jour (updater.py) devant l'application : /api/update* ;
# - si le site ne démarre plus après une mise à jour, revient tout seul à la version précédente (une fois) ;
# - si quelque chose plante quand même, affiche la VRAIE erreur dans le navigateur au lieu de
#   « Something went wrong » (la page de diagnostic disparaît dès que c'est corrigé).
#   L'amorceur reste branché sur cette page : on peut donc envoyer une mise à jour qui répare.
# ─────────────────────────────────────────────────────────────────────────────
import os
import sys
import traceback

HOME = os.path.expanduser("~")
FORCED_DIR = ""        # si tu veux imposer le dossier : FORCED_DIR = "/home/TON_PSEUDO/pa"


def _is_project(path):
    return os.path.isfile(os.path.join(path, "hub", "__init__.py")) and os.path.isfile(os.path.join(path, "wsgi.py"))


def _find_project():
    guesses = [FORCED_DIR] + [os.path.join(HOME, p) for p in ("pa", "site-v2/pa", "site/pa", "mysite/pa", "mysite")]
    for path in guesses:
        if path and _is_project(path):
            return path, guesses
    for root, dirs, _files in os.walk(HOME):                       # sinon on fouille (3 niveaux max)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("site-packages", "node_modules", "__pycache__")]
        if root[len(HOME):].count(os.sep) >= 3:
            dirs[:] = []
        if _is_project(root):
            return root, guesses
    return None, guesses


def _load():
    for name in [m for m in sys.modules if m == "hub" or m.startswith("hub.")]:
        del sys.modules[name]                     # sinon un second essai réutiliserait le code cassé
    from hub import create_app
    return create_app()


def _plug(app):
    """Place l'amorceur devant `app` (sans lui, le site marche quand même)."""
    try:
        import updater
        return updater.wrap(app, PROJECT)
    except Exception:                             # noqa: BLE001
        return app


try:
    PROJECT, _GUESSES = _find_project()
    if not PROJECT:
        raise FileNotFoundError("Dossier pa/ introuvable : il doit contenir « hub/ » et « wsgi.py ».")
    if PROJECT not in sys.path:
        sys.path.insert(0, PROJECT)
    try:
        _app = _load()
    except Exception:                             # noqa: BLE001
        import updater
        why = traceback.format_exc().strip().splitlines()[-1]
        if not updater.rollback(PROJECT, "le site ne démarrait plus : " + why[:200]):
            raise
        _app = _load()                            # si ça replante, on tombe dans la page de diagnostic
    application = _plug(_app)
except Exception:                                                # noqa: BLE001 : on veut tout attraper
    _REPORT = traceback.format_exc()
    _PROJECT = globals().get("PROJECT") or "(introuvable)"
    try:
        _CONTENT = ", ".join(sorted(os.listdir(_PROJECT))) if os.path.isdir(_PROJECT) else "-"
    except OSError:
        _CONTENT = "-"

    def _diagnostic(environ, start_response):
        body = (
            "DIAGNOSTIC (cette page remplace l'erreur de PythonAnywhere)\n"
            "============================================================\n"
            f"Python           : {sys.version.split()[0]}\n"
            f"Dossier trouvé   : {_PROJECT}\n"
            f"Contenu          : {_CONTENT}\n"
            f"Dossier perso    : {HOME}\n\n"
            f"{_REPORT}\n"
            "Copie ce texte pour qu'on le corrige.\n"
        ).encode("utf-8")
        start_response("500 Internal Server Error", [("Content-Type", "text/plain; charset=utf-8"),
                                                     ("Content-Length", str(len(body))),
                                                     ("Cache-Control", "no-store")])
        return [body]

    application = _plug(_diagnostic)
