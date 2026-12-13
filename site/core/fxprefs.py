# coding: utf-8
"""Ancien réglage « animations de fond » (data/fx_prefs.json, {"id du compte": "on"|"off"}).

Le réglage vit désormais sur le compte PythonAnywhere (colonne fx : auto | on | off). Ce fichier n'est plus écrit :
il ne sert qu'à reprendre le choix des comptes qui n'ont encore rien réglé sur PA (fx absent)."""
import json
import os

from . import config

MODES = ("auto", "on", "off")
FILE = os.path.join(config.DATA_DIR, "fx_prefs.json")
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
