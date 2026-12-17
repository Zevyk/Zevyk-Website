# coding: utf-8
"""Configuration du serveur maison. Tout vient de .env (créé au premier lancement)."""
import os
import secrets
from urllib.parse import urlparse

PKG = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PKG)
ENV_FILE = os.environ.get("HOME_ENV_FILE") or os.path.join(ROOT, ".env")
DATA_DIR = os.environ.get("HOME_DATA_DIR") or os.path.join(ROOT, "data")
SERVICES_DIR = os.environ.get("HOME_SERVICES_DIR") or os.path.join(ROOT, "services")
LANG_DIR = os.environ.get("HOME_LANG_DIR") or os.path.join(ROOT, "lang")
RUN_DIR = os.path.join(DATA_DIR, "_run")

_TEMPLATE = """\
# Réglages du serveur maison. Ne partage JAMAIS ce fichier.

# Adresse de ta coque PythonAnywhere et secret partagé (= SERVER_SECRET du .env de PythonAnywhere)
PA_URL=
PA_SERVER_SECRET=

SITE_NAME=Mon site
DEFAULT_LANG=en
DEFAULT_SERVICE=accueil

# Ports (tout reste sur 127.0.0.1 ; seul nginx est exposé au tunnel)
NGINX_PORT=5000
GATEWAY_PORT=5010

# Secret local (jeton anti-CSRF). Généré automatiquement.
LOCAL_SECRET={local}

# Dépôt GitHub (moniteur > Services > « Mettre à jour le dépôt GitHub »). Crée d'abord un dépôt vide sur GitHub, puis un
# token « fine-grained » limité à CE dépôt, avec la seule permission « Contents : Read and write ».
GIT_REPO_URL=
GIT_TOKEN=
GIT_BRANCH=main
GIT_USER_NAME=Zevyk
# Facultatif : par défaut <GIT_USER_NAME>@users.noreply.github.com
GIT_USER_EMAIL=
"""


def _ensure_env():
    if os.path.exists(ENV_FILE):
        return
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(_TEMPLATE.format(local=secrets.token_hex(32)))


def _parse(path):
    values = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            values[key.strip()] = val
    return values


_ensure_env()
_file = _parse(ENV_FILE)


def get(key, default=""):
    return os.environ.get(key, _file.get(key, default))


PA_URL = get("PA_URL").rstrip("/")
PA_SERVER_SECRET = get("PA_SERVER_SECRET")
SITE_NAME = get("SITE_NAME", "Mon site")
DEFAULT_LANG = get("DEFAULT_LANG", "en")
DEFAULT_SERVICE = get("DEFAULT_SERVICE", "accueil")
NGINX_PORT = int(get("NGINX_PORT", "5000") or 5000)
GATEWAY_PORT = int(get("GATEWAY_PORT", "5010") or 5010)
LOCAL_SECRET = get("LOCAL_SECRET") or secrets.token_hex(32)

SESSION_REFRESH = 120        # on redemande l'état du compte à PA toutes les 2 minutes
SESSION_STALE_MAX = 900      # si PA est injoignable, on garde l'état connu 15 minutes
SESSION_MAX_AGE = 7 * 86400
HEARTBEAT_EVERY = 20


def pa_origin():
    u = urlparse(PA_URL)
    return f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else ""


def problems():
    """Liste des réglages manquants (affichée au démarrage)."""
    out = []
    if not PA_URL.startswith("https://"):
        out.append("PA_URL doit être l'adresse https de ta coque PythonAnywhere.")
    if len(PA_SERVER_SECRET) < 32:
        out.append("PA_SERVER_SECRET manquant : copie SERVER_SECRET depuis le .env de PythonAnywhere.")
    return out
