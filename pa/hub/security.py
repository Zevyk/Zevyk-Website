# coding: utf-8
"""Petits outils de sécurité : CSRF, limitation de débit, hachages, chemins sûrs."""
import hashlib
import hmac
import re
import secrets
import time

from flask import request, session

from . import config, db


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def code_hash(email, purpose, code):
    return hmac.new(config.SECRET_KEY.encode(), f"{email}|{purpose}|{code}".encode(),
                    hashlib.sha256).hexdigest()


def client_ip():
    """IP du client. Derrière le proxy de PythonAnywhere, X-Real-IP est posé par le proxy."""
    return (request.headers.get("X-Real-IP") or request.remote_addr or "?")[:64]


def too_many(key, limit, window):
    """Compte un essai. Retourne True si la limite est dépassée."""
    now = time.time()
    with db.tx() as c:
        row = c.execute("SELECT count,reset_at FROM throttle WHERE key=?", (key,)).fetchone()
        if not row or row["reset_at"] < now:
            c.execute("INSERT OR REPLACE INTO throttle(key,count,reset_at) VALUES(?,1,?)",
                      (key, now + window))
            return False
        c.execute("UPDATE throttle SET count=count+1 WHERE key=?", (key,))
        return row["count"] + 1 > limit


def clear_throttle(key):
    db.run("DELETE FROM throttle WHERE key=?", (key,))


# ── CSRF (jeton gardé dans la session, formulaire ou en-tête X-CSRF-Token) ──

def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def csrf_ok():
    sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token", "")
    good = session.get("csrf", "")
    return bool(good) and hmac.compare_digest(sent.encode(), good.encode())


_PATH_RE = re.compile(r"^/[A-Za-z0-9_\-./~%+:,@=&?]{0,299}$")


def safe_path(path):
    """N'accepte qu'un chemin interne (jamais un autre site). Sinon None."""
    if not path or not _PATH_RE.match(path) or path.startswith("//") or ".." in path:
        return None
    return path
