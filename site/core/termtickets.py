# coding: utf-8
"""Tickets à usage unique pour ouvrir un terminal.

Le moniteur en délivre un (après avoir vérifié le rôle de la session) ; le navigateur le présente dans l'adresse
WebSocket ; le programme du terminal (system/term_bridge.py, qui tourne sous un autre utilisateur Unix) le fait
vérifier auprès de la passerelle (POST /_pa/term/verify). Aucun secret n'est partagé avec le terminal : un
shell ouvert depuis ce terminal ne peut donc pas fabriquer de ticket. Un ticket vit TTL secondes et ne sert qu'une fois."""
import secrets
import threading
import time

TTL = 30
MAX_PENDING = 200
ROLES = ("admin", "moderator")

_store = {}
_lock = threading.Lock()


def issue(role, user_id, pseudo):
    if role not in ROLES:
        raise ValueError(role)
    now = time.time()
    ticket = secrets.token_urlsafe(24)
    with _lock:
        for k in [k for k, v in _store.items() if v["exp"] < now]:
            del _store[k]
        if len(_store) >= MAX_PENDING:
            _store.pop(min(_store, key=lambda k: _store[k]["exp"]))
        _store[ticket] = {"role": role, "id": int(user_id), "pseudo": str(pseudo), "exp": now + TTL}
    return ticket


def consume(ticket, role):
    """Valide et détruit le ticket. Retourne {"id", "pseudo", "role"} ou None."""
    if not isinstance(ticket, str) or not 16 <= len(ticket) <= 64:
        return None
    with _lock:
        entry = _store.pop(ticket, None)
    if not entry or entry["exp"] < time.time() or entry["role"] != role:
        return None
    return {"id": entry["id"], "pseudo": entry["pseudo"], "role": entry["role"]}


def clear():
    """Pour les tests."""
    with _lock:
        _store.clear()
