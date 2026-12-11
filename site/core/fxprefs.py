# coding: utf-8
"""Réglage « animations de fond » par compte : auto (défaut) | on (forcées) | off (désactivées).

Rangé ici (data/fx_prefs.json, {"id du compte": "on"|"off"}) et non sur le compte PythonAnywhere, dont l'API
ne connaît que le thème et la langue. « auto » n'est jamais écrit : l'absence d'entrée veut dire auto."""
import json
import os
import threading

from . import config

MODES = ("auto", "on", "off")
FILE = os.path.join(config.DATA_DIR, "fx_prefs.json")
_lock = threading.Lock()
_cache = {"mtime": None, "data": {}}


def _read():
    try:
        mtime = os.stat(FILE).st_mtime_ns
    except OSError:
        return {}
    if mtime != _cache["mtime"]:
        try:
            with open(FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            _cache.update(mtime=mtime, data=data if isinstance(data, dict) else {})
        except (OSError, ValueError):
            _cache.update(mtime=mtime, data={})
    return _cache["data"]


def get(user_id):
    mode = _read().get(str(user_id))
    return mode if mode in ("on", "off") else "auto"


def put(user_id, mode):
    """Enregistre le réglage ; renvoie False si la valeur est inconnue ou l'écriture impossible."""
    if mode not in MODES:
        return False
    with _lock:
        data = dict(_read())
        if mode == "auto":
            data.pop(str(user_id), None)
        else:
            data[str(user_id)] = mode
        tmp = FILE + ".tmp"
        try:
            os.makedirs(os.path.dirname(FILE), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, FILE)
        except OSError:
            return False
        _cache["mtime"] = None
    return True
