# coding: utf-8
"""Client de l'API de la coque PythonAnywhere. Aucune dépendance externe."""
import json
import urllib.error
import urllib.request

from . import config


RESCUE_TOKEN = "rescue"          # jeton des sessions de secours : il n'est jamais envoyé à PythonAnywhere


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


def _urllib_raw(method, path, headers, timeout):
    req = urllib.request.Request(config.PA_URL + path, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(1_000_000)             # une photo de profil pèse quelques dizaines de ko
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise PAUnavailable(str(e))


# Remplaçables dans les tests : transport(method, path, headers, body, timeout) -> (status, dict)
# et raw_transport(method, path, headers, timeout) -> (status, octets) pour les images.
transport = _urllib_transport
raw_transport = _urllib_raw


def call(method, path, body=None, token=None, timeout=8):
    if token == RESCUE_TOKEN:
        raise PAUnavailable("accès de secours")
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


def call_raw(method, path, token=None, timeout=8):
    if token == RESCUE_TOKEN:
        raise PAUnavailable("accès de secours")
    headers = {"X-Server-Secret": config.PA_SERVER_SECRET, "User-Agent": "home-server/2"}
    if token:
        headers["Authorization"] = "Bearer " + token
    status, data = raw_transport(method, path, headers, timeout)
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


def profile(token, uid):
    """Profil de `uid` tel que le voit le titulaire du jeton (PA applique la confidentialité). None : compte introuvable."""
    status, d = call("GET", "/api/users/%d/profile" % int(uid), token=token)
    if status == 200:
        return d["profile"]
    if status == 404:
        return None
    raise PAError(status, d.get("error", ""))


def avatar(token, uid):
    """Octets WebP de la photo de `uid`, ou None (pas de photo, profil privé, compte introuvable)."""
    status, data = call_raw("GET", "/api/users/%d/avatar" % int(uid), token=token)
    return data if status == 200 else None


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
