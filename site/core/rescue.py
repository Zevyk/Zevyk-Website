# coding: utf-8
"""Accès de secours : entrer sur le serveur sans PythonAnywhere, pour le propriétaire seulement.

  canal « lan » (réseau local, port RESCUE_LAN_PORT) : mot de passe
  canal « web » (tunnel Cloudflare)                  : mot de passe puis code à 6 chiffres reçu par e-mail

Le mot de passe s'écrit dans site/.env (RESCUE_PASSWORD=...) : au démarrage il est remplacé par son empreinte
(RESCUE_PASSWORD_HASH) et la ligne en clair est vidée. Les essais ratés sont comptés séparément par canal."""
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time

from . import config, mailer

log = logging.getLogger("core.rescue")

MIN_PASSWORD = 12
MAX_FAILS = 5
LOCK_FIRST, LOCK_MAX = 15 * 60, 24 * 3600
CODE_TTL, CODE_TRIES, CODE_RESEND, CODE_SENDS = 600, 5, 60, 3
CHANNELS = ("lan", "web")

_lock = threading.Lock()
_guard = {c: {"fails": 0, "until": 0.0, "level": 0} for c in CHANNELS}
_pending = {}            # ticket -> {code, expires, tries, sent, sends}
_hash = ""


# ── Mot de passe ────────────────────────────────────────────────────────

def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def check_password(password, stored):
    try:
        _, salt, _ = stored.split("$")
        return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)), stored)
    except ValueError:
        return False


def _rewrite_env(new_hash):
    """Remplace le mot de passe en clair de .env par son empreinte (écriture atomique, droits conservés à 600)."""
    with open(config.ENV_FILE, encoding="utf-8") as f:
        lines = f.read().splitlines()
    out, done = [], False
    for line in lines:
        key = line.partition("=")[0].strip()
        if key == "RESCUE_PASSWORD":
            out.append("RESCUE_PASSWORD=")
        elif key == "RESCUE_PASSWORD_HASH":
            out.append(f"RESCUE_PASSWORD_HASH={new_hash}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"RESCUE_PASSWORD_HASH={new_hash}")
    tmp = config.ENV_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    os.replace(tmp, config.ENV_FILE)


def setup():
    """Au démarrage : lit le mot de passe de .env. Sans mot de passe valable, l'accès de secours reste fermé."""
    global _hash
    plain = config.get("RESCUE_PASSWORD")
    _hash = config.get("RESCUE_PASSWORD_HASH")
    if plain:
        if len(plain) < MIN_PASSWORD:
            log.error("RESCUE_PASSWORD trop court (%d caractères minimum) : ignoré", MIN_PASSWORD)
        else:
            _hash = hash_password(plain)
            try:
                _rewrite_env(_hash)
            except OSError as e:
                log.warning("Impossible de remplacer le mot de passe en clair dans .env : %s", e)


def enabled():
    return bool(_hash)


# ── Compte du propriétaire (mémorisé quand il entre par PythonAnywhere) ─

def _owner_file():
    return os.path.join(config.DATA_DIR, "rescue_owner.json")


def remember(user):
    if user.role != "owner":
        return
    data = {"id": user.id, "pseudo": user.pseudo, "email": user.email, "lang": user.lang, "theme": user.theme}
    try:
        os.makedirs(config.DATA_DIR, exist_ok=True)
        fd = os.open(_owner_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError as e:
        log.warning("Compte du propriétaire non mémorisé : %s", e)


def owner():
    """Utilisateur (format de l'API PA) de la session de secours, ou None si on ne le connaît pas encore."""
    try:
        with open(_owner_file(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    uid = config.get("RESCUE_OWNER_ID") or d.get("id")
    if not str(uid or "").isdigit():
        return None
    return {"id": int(uid), "pseudo": d.get("pseudo") or "owner", "email": config.get("RESCUE_EMAIL") or d.get("email"),
            "role": "owner", "base_role": "owner", "terms_ok": True, "lang": d.get("lang"), "theme": d.get("theme")}


# ── Blocage ─────────────────────────────────────────────────────────────

def locked_for(channel):
    """Secondes de blocage restantes (0 : libre)."""
    return max(0, int(_guard[channel]["until"] - time.time() + 0.999))


def fails_left(channel):
    return MAX_FAILS - _guard[channel]["fails"]


def _fail(channel, ip):
    with _lock:
        state = _guard[channel]
        state["fails"] += 1
        if state["fails"] < MAX_FAILS:
            return
        wait = min(LOCK_FIRST * 2 ** state["level"], LOCK_MAX)
        state.update(fails=0, level=state["level"] + 1, until=time.time() + wait)
    log.warning("Accès de secours (%s) bloqué %d min après %d essais ratés (dernier : %s)", channel, wait // 60, MAX_FAILS, ip)
    who = owner()
    if channel == "web" and who:                         # pas de mail pour le local
        threading.Thread(target=mailer.send, daemon=True, args=(
            who["email"], f"{config.SITE_NAME} : accès de secours bloqué",
            f"{MAX_FAILS} essais ratés depuis internet (dernière adresse : {ip}).\n"
            f"Accès par internet bloqué {wait // 60} minutes. Le réseau local n'est pas concerné.")).start()


def _succeed(channel):
    with _lock:
        _guard[channel].update(fails=0, level=0, until=0.0)


def try_password(channel, password, ip):
    if not enabled() or locked_for(channel):
        return False
    if check_password(password[:200], _hash):
        if channel == "lan":                             # sur internet, la réussite n'est acquise qu'après le code
            _succeed(channel)
        return True
    _fail(channel, ip)
    return False


# ── Code par e-mail (canal web) ─────────────────────────────────────────

def _send_code(entry, ip):
    who = owner()
    entry["code"] = f"{secrets.randbelow(10 ** 6):06d}"
    entry["sent"], entry["sends"] = time.time(), entry["sends"] + 1
    entry["expires"], entry["tries"] = time.time() + CODE_TTL, 0
    return bool(who) and mailer.send(
        who["email"], f"{config.SITE_NAME} : code d'accès de secours",
        f"Code : {entry['code']}\nValable {CODE_TTL // 60} minutes.\n\n"
        f"Demandé le {time.strftime('%d/%m/%Y à %H:%M')} depuis {ip}, avec le bon mot de passe.\n"
        "Si ce n'est pas toi, ton mot de passe est connu : change RESCUE_PASSWORD dans site/.env.")


def start_code(ip):
    """Après un bon mot de passe sur le web : envoie le code. Retourne le ticket de l'étape suivante, ou None."""
    now = time.time()
    with _lock:
        for key in [k for k, v in _pending.items() if v["expires"] < now]:
            del _pending[key]
        # un mot de passe connu d'un autre ne doit pas servir à bombarder la boîte mail
        if sum(v["sends"] for v in _pending.values()) >= CODE_SENDS * 2:
            return None
        ticket = secrets.token_urlsafe(24)
        entry = _pending[ticket] = {"sends": 0, "expires": now + CODE_TTL}
    if _send_code(entry, ip):
        return ticket
    entry["expires"] = 0
    return None


def resend(ticket, ip):
    entry = _pending.get(ticket)
    if not entry or entry["expires"] < time.time() or entry["sends"] >= CODE_SENDS or time.time() - entry["sent"] < CODE_RESEND:
        return False
    return _send_code(entry, ip)


def check_code(ticket, code, ip):
    """« ok », « bad » (réessayer) ou « gone » (recommencer)."""
    with _lock:
        entry = _pending.get(ticket)
        if not entry or entry["expires"] < time.time() or locked_for("web"):
            return "gone"
        entry["tries"] += 1
        good = hmac.compare_digest(code.strip().encode(), entry["code"].encode())
        if good or entry["tries"] >= CODE_TRIES:
            entry["expires"] = 0                          # conservé jusqu'à la purge pour compter les envois
    if good:
        _succeed("web")
        return "ok"
    _fail("web", ip)
    return "bad" if entry["expires"] else "gone"
