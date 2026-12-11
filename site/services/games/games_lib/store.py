# coding: utf-8
"""Meilleurs scores par jeu et par compte (data/games/scores.json). Un score est lié à l'identifiant du compte :
un invité qui crée son compte garde le sien si l'identifiant est conservé par PythonAnywhere."""
import json
import os
import threading
import time

from core import config

_lock = threading.RLock()
_cache = None


def _path():
    return os.path.join(config.DATA_DIR, "games", "scores.json")


def _data():
    global _cache
    if _cache is None:
        try:
            with open(_path(), encoding="utf-8") as f:
                _cache = json.load(f)
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save():
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_cache, f, ensure_ascii=False)
    os.replace(tmp, _path())


def reset():
    global _cache
    _cache = None


def submit(gid, uid, pseudo, guest, score, max_score):
    """Garde le meilleur score. Retourne le meilleur score du compte, ou None si la valeur est refusée."""
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= max_score:
        return None
    with _lock:
        rows = _data().setdefault(gid, {})
        cur = rows.get(str(uid))
        if cur is None or score > cur["score"]:
            rows[str(uid)] = {"pseudo": pseudo, "score": score, "guest": bool(guest), "at": int(time.time())}
            _save()
        else:
            cur["pseudo"] = pseudo
        return rows[str(uid)]["score"]


def top(gid, n=10):
    with _lock:
        rows = [dict(v, uid=int(k)) for k, v in _data().get(gid, {}).items()]
    rows.sort(key=lambda r: (-r["score"], r["at"]))
    return rows[:n]


def delete(gid, uid):
    with _lock:
        if _data().get(gid, {}).pop(str(uid), None) is None:
            return False
        _save()
        return True
