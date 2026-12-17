# coding: utf-8
"""Thèmes : un fichier JSON dans data/themes/ = un thème (déposer un fichier suffit, détecté en 2 s).

  {"id": "sombre", "name": "Sombre", "default": false, "scheme": "dark" | "light",
   "vars": {"--bg": "#16161d", ...},
   "availability": {"from": "10-21", "to": "11-05"},   (optionnel : thème saisonnier, MM-JJ)
   "event_default": true,                              (thème par défaut pendant sa période)
   "exclusive": true, "announcement": "texte affiché dans le sélecteur",
   "background": "snow" | "embers" | "stars" | "dust" | "grid" | "aurora",                    (optionnel : fond animé léger, voir static/fx.css)
   "background_image": "mon-image.webp"}               (optionnel : image de fond, fichier dans data/themes/)

Un thème saisonnier n'est choisissable que pendant sa période, sauf pour les rôles vip et au-dessus qui
voient tous les thèmes (all_seasons=True). Les invités n'ont pas de choix : ils reçoivent le thème par défaut
(ou celui de l'événement en cours). Seuls les administrateurs publient des thèmes (ils déposent les fichiers)."""
import json
import logging
import os
import re
import threading
import time
from datetime import date

from . import config

log = logging.getLogger("themes")
DIR = os.path.join(config.DATA_DIR, "themes")
_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_VAR_RE = re.compile(r"^--[a-z0-9-]{1,48}$")
_BAD_VALUE = re.compile(r"[{};<>\\]|/\*|url\(|@import|expression\(", re.I)
BACKGROUNDS = ("snow", "embers", "stars", "dust", "grid", "aurora")         # fonds animés connus (core/static/fx.css) ; le reste est ignoré
IMG_URL = "/_assets/themes/"             # images de fond : fichiers de data/themes/, servis (images seulement) par nginx
_IMG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\.(?:png|jpe?g|webp|svg)$")
_lock = threading.Lock()
_cache = {"sig": None, "checked": 0.0, "themes": []}


def _image(name):
    """Nom de fichier d'image de fond valide et présent, sinon chaîne vide (jamais d'adresse libre)."""
    ok = isinstance(name, str) and _IMG_RE.match(name) and os.path.isfile(os.path.join(DIR, name))
    return name if ok else ""


def _load_file(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("vars"), dict):
        raise ValueError("objet JSON avec un champ 'vars' attendu")
    tid, name = str(data.get("id", "")), str(data.get("name", ""))
    if not _ID_RE.match(tid) or not name:
        raise ValueError("'id' (a-z, 0-9, -, _) et 'name' obligatoires")
    clean = {}
    for k, v in data["vars"].items():
        v = str(v).strip()
        if _VAR_RE.match(k) and v and not _BAD_VALUE.search(v):
            clean[k] = v
        else:
            log.warning("%s : variable ignorée (%s)", os.path.basename(path), k)
    window = data.get("availability")
    if window is not None:
        try:
            for key in ("from", "to"):
                if not re.match(r"^\d{2}-\d{2}$", str(window[key])):
                    raise ValueError
                date(2000, *map(int, window[key].split("-")))
        except (KeyError, TypeError, ValueError):
            raise ValueError("'availability' : 'from' et 'to' au format MM-JJ valides attendus")
    return {"id": tid, "name": name, "default": bool(data.get("default")),
            "event_default": bool(data.get("event_default")), "exclusive": bool(data.get("exclusive")),
            "announcement": str(data.get("announcement", ""))[:240], "availability": window,
            "background": data.get("background") if data.get("background") in BACKGROUNDS else "",
            "background_image": _image(data.get("background_image")),
            "scheme": "light" if data.get("scheme") == "light" else "dark", "vars": clean}


def is_available(theme, today=None):
    w = theme.get("availability")
    if not w:
        return True
    today = today or date.today()
    cur = (today.month, today.day)
    start = tuple(map(int, w["from"].split("-")))
    end = tuple(map(int, w["to"].split("-")))
    return start <= cur <= end if start <= end else cur >= start or cur <= end


def _refresh():
    now = time.time()
    with _lock:
        if now - _cache["checked"] < 2:
            return
        _cache["checked"] = now
        try:
            files = sorted(f for f in os.listdir(DIR) if f.endswith(".json"))
        except OSError:
            files = []
        sig = tuple((f, os.stat(os.path.join(DIR, f)).st_mtime_ns) for f in files)
        if sig != _cache["sig"]:
            loaded = []
            for f in files:
                try:
                    loaded.append(_load_file(os.path.join(DIR, f)))
                except Exception as e:           # un fichier cassé ne bloque pas les autres
                    log.warning("Thème ignoré (%s) : %s", f, e)
            _cache.update(sig=sig, themes=loaded)


def selectable(today=None, all_seasons=False):
    """Thèmes choisissables ; all_seasons=True ignore les périodes (thèmes saisonniers hors saison inclus)."""
    _refresh()
    if all_seasons:
        return list(_cache["themes"])
    return [t for t in _cache["themes"] if is_available(t, today)]


def get(theme_id, today=None, all_seasons=False):
    return next((t for t in selectable(today, all_seasons) if t["id"] == theme_id), None)


def exists(theme_id, today=None, all_seasons=False):
    return get(theme_id, today, all_seasons) is not None


def default(today=None):
    avail = selectable(today)
    return (next((t for t in avail if t["event_default"]), None)
            or next((t for t in avail if t["default"]), None)
            or (avail[0] if avail else None))


def resolve(theme_id, today=None, all_seasons=False):
    """Thème choisi s'il est encore disponible, sinon le thème par défaut."""
    return get(theme_id, today, all_seasons) or default(today)


def css(theme):
    """Bloc CSS :root pour un thème (vide s'il n'y en a aucun)."""
    if not theme:
        return ""
    body = ";".join(f"{k}:{v}" for k, v in theme["vars"].items())
    if theme.get("background_image"):
        body += f';--fx-image:url("{IMG_URL}{theme["background_image"]}")'
    return f":root{{color-scheme:{theme['scheme']};{body}}}"
