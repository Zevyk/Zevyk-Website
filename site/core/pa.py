# coding: utf-8
"""Client de l'API de la coque PythonAnywhere. Aucune dépendance externe."""
import json
import urllib.error
import urllib.request

from . import config


class PAError(Exception):
    def __init__(self, status, error=""):
        super().__init__(f"PA {status} {error}")
        self.status = status
        self.error = error


class PAUnavailable(PAError):
    def __init__(self, why=""):
        super().__init__(0, why or "unavailable")


def _parse(raw):
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        return {}


def _urllib_transport(method, path, headers, body, timeout):
    req = urllib.request.Request(config.PA_URL + path, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, _parse(r.read())
    except urllib.error.HTTPError as e:
        return e.code, _parse(e.read())
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise PAUnavailable(str(e))


# Remplaçable dans les tests : transport(method, path, headers, body, timeout) -> (status, dict)
transport = _urllib_transport


def call(method, path, body=None, token=None, timeout=8):
    headers = {"X-Server-Secret": config.PA_SERVER_SECRET, "Accept": "application/json",
               "User-Agent": "home-server/2"}
    raw = None
    if body is not None:
        raw = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    status, data = transport(method, path, headers, raw, timeout)
    if status >= 500:
        raise PAUnavailable(f"HTTP {status}")
    return status, data


def heartbeat(url):
    return call("POST", "/api/heartbeat", {"url": url})[0] == 200


def exchange(code):
    """Échange le code d'entrée contre (jeton d'accès, utilisateur). None si le code est invalide."""
    status, d = call("POST", "/api/exchange", {"code": code})
    return (d["access_token"], d["user"]) if status == 200 else None


def me(token):
    """Utilisateur à jour, ou None si le jeton n'est plus valide."""
    status, d = call("GET", "/api/me", token=token)
    if status == 200:
        return d["user"]
    if status == 401:
        return None
    raise PAError(status, d.get("error", ""))


def set_prefs(token, **prefs):
    status, d = call("POST", "/api/me/prefs", prefs, token=token)
    if status != 200:
        raise PAError(status, d.get("error", ""))
    return d["user"]


def logout(token):
    try:
        call("POST", "/api/logout", {}, token=token)
    except PAError:
        pass


def admin(token, method, path, body=None):
    """Appel d'administration générique (utilisé plus tard par le monitor). Retourne le JSON."""
    status, d = call(method, "/api/admin" + path, body, token=token)
    if status != 200:
        raise PAError(status, d.get("error", ""))
    return d
