# coding: utf-8
"""Sessions du serveur maison : en mémoire, identifiées par un id placé dans le chemin (/s/<id>/...).

Pas de cookie. Le rôle, le ban, le thème et la langue sont redemandés à PA toutes les
SESSION_REFRESH secondes : un ban ou un changement de rôle s'applique donc en quelques minutes au plus."""
import re
import secrets
import threading
import time

from . import auth, config, pa

SID_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")


class Session:
    __slots__ = ("sid", "token", "user", "created", "fetched", "next_try", "lock", "channel")

    def __init__(self, sid, token, user, channel=None):
        now = time.time()
        self.sid, self.token, self.user = sid, token, user
        self.created = self.fetched = now
        self.next_try = 0.0
        self.lock = threading.Lock()
        self.channel = channel                  # None : session normale ; « lan » ou « web » : accès de secours


_store = {}
_lock = threading.Lock()
_last_purge = 0.0


def create(token, user_dict, channel=None):
    sid = secrets.token_urlsafe(24)
    with _lock:
        _store[sid] = Session(sid, token, auth.User.from_api(user_dict), channel)
    _purge()
    return sid


def create_rescue(user_dict, channel):
    return create(pa.RESCUE_TOKEN, user_dict, channel)


def drop(sid):
    with _lock:
        return _store.pop(sid, None)


def update_user(sid, user_dict):
    s = _store.get(sid)
    if s:
        s.user = auth.User.from_api(user_dict)
        s.fetched = time.time()


def get(sid):
    """Retourne la session (avec un utilisateur à jour) ou None."""
    if not sid or not SID_RE.match(sid):
        return None
    s = _store.get(sid)
    if not s:
        return None
    now = time.time()
    if now - s.created > (config.RESCUE_MAX_AGE if s.channel else config.SESSION_MAX_AGE):
        drop(sid)
        return None
    if s.channel:                                # secours : PythonAnywhere n'est jamais interrogé
        return s
    if now - s.fetched > config.SESSION_REFRESH and now >= s.next_try:
        with s.lock:
            if time.time() - s.fetched > config.SESSION_REFRESH:
                try:
                    fresh = pa.me(s.token)
                except pa.PAError:
                    if now - s.fetched > config.SESSION_STALE_MAX:
                        drop(sid)
                        return None
                    s.next_try = time.time() + 30       # PA injoignable : on retente dans 30 s
                else:
                    if fresh is None:
                        drop(sid)
                        return None
                    s.user = auth.User.from_api(fresh)
                    s.fetched = time.time()
    return s


def _purge():
    global _last_purge
    now = time.time()
    if now - _last_purge < 600:
        return
    _last_purge = now
    with _lock:
        for sid in [k for k, s in _store.items() if now - s.created > config.SESSION_MAX_AGE]:
            del _store[sid]


def count():
    return len(_store)
