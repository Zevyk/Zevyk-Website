# coding: utf-8
"""Mise à jour de PythonAnywhere depuis le moniteur.

Le site (compte « site ») n'envoie rien lui-même : il dépose une demande vide dans /run/site-pa/request. Le service
root site-pa-push.service (system/pa_push.py, déclenché par site-pa-push.path) envoie alors le dossier pa/ de la clé
à PythonAnywhere et écrit son avancement dans /run/site-pa/status.json, que ce module lit.
Le dossier /run/site-pa est créé par check_usb.py : sans lui (machine sans le service), la mise à jour est « indisponible »."""
import json
import os
import time

RUN_DIR = os.environ.get("SITE_PA_DIR", "/run/site-pa")
STALE = 600          # un « running » plus vieux que ça : le service a été interrompu


class Unavailable(Exception):
    pass


def available():
    return os.path.isdir(RUN_DIR)


def status():
    """{available, state, trigger, version, at, sha, msg}. state : unavailable | idle | running | ok | uptodate | pending | error."""
    if not available():
        return {"available": False, "state": "unavailable"}
    try:
        with open(os.path.join(RUN_DIR, "status.json"), encoding="utf-8") as f:
            raw = json.load(f)
        raw = raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        raw = {}
    state = raw.get("state") if raw.get("state") in ("running", "ok", "uptodate", "pending", "error") else "idle"
    at = raw.get("at") if isinstance(raw.get("at"), int) else 0
    msg = str(raw.get("msg", ""))[:300]
    if state == "running" and at and time.time() - at > STALE:
        state, msg = "error", "interrupted"
    return {"available": True, "state": state, "trigger": str(raw.get("trigger", ""))[:10], "version": str(raw.get("version", ""))[:40],
            "at": at, "sha": str(raw.get("sha", ""))[:12], "msg": msg}


def request():
    """Dépose la demande. Retourne « ok » ou « busy » (envoi en cours ou demande déjà déposée). Lève Unavailable."""
    if not available():
        raise Unavailable("no run dir")
    if status()["state"] == "running":
        return "busy"
    path = os.path.join(RUN_DIR, "request")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o660)
    except FileExistsError:
        return "busy"
    except OSError as e:
        raise Unavailable(str(e)) from e
    os.close(fd)
    return "ok"
