# coding: utf-8
"""Configuration de la coque PythonAnywhere (comptes + page de connexion).

Tout vient du fichier .env à la racine (créé au premier lancement avec des
secrets aléatoires). Une vraie variable d'environnement prend le dessus.
"""
import os
import secrets

PKG = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(PKG)
ENV_FILE = os.environ.get("HUB_ENV_FILE") or os.path.join(ROOT, ".env")
DATA_DIR = os.environ.get("HUB_DATA_DIR") or os.path.join(ROOT, "data")
LANG_DIR = os.environ.get("HUB_LANG_DIR") or os.path.join(ROOT, "lang")

_TEMPLATE = """\
# Réglages de la coque PythonAnywhere. Ne partage JAMAIS ce fichier.

SECRET_KEY={key}
# Secret partagé avec ton serveur maison (à recopier dans son .env : PA_SERVER_SECRET)
SERVER_SECRET={server}
# Secret de la mise à jour automatique (updater.py côté PythonAnywhere, system/pa_push.py côté clé).
# Sans lui (32 caractères mini), /api/update est désactivé. Le même doit rester dans le .env envoyé par le zip.
UPDATE_SECRET={update}

SITE_NAME=Mon site
DEFAULT_LANG=en

# Le propriétaire : le compte qui a cette adresse devient « owner » (à l'inscription ou à la connexion) tant qu'il
# n'y a pas déjà de propriétaire. Un seul possible ; seul lui change les rôles ; jamais rétrogradé automatiquement.
OWNER_EMAIL=

# Facultatif : les comptes créés avec ces adresses (séparées par des virgules) deviennent admin
ADMIN_EMAILS=

# Envoi des codes par mail. Si SMTP_HOST est vide, les codes sont écrits dans les logs.
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
SMTP_FROM=
# Une adresse par fonction (vide : SMTP_FROM). MAIL_CONTACT : affichée sur le site et adresse de réponse.
MAIL_ACCOUNT=
MAIL_SECURITY=
MAIL_NOREPLY=
MAIL_SUPPORT=
MAIL_CONTACT=

# Contact affiché aux comptes bannis (SUPPORT_URL est prioritaire sur SUPPORT_EMAIL)
SUPPORT_EMAIL=
SUPPORT_URL=

# Suffixes d'hôtes acceptés pour l'adresse du tunnel envoyée par ton serveur
TUNNEL_HOST_SUFFIXES=.trycloudflare.com
"""


def _ensure_env():
    if os.path.exists(ENV_FILE):
        return
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(_TEMPLATE.format(key=secrets.token_hex(32), server=secrets.token_hex(32),
                                 update=secrets.token_hex(32)))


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


def flag(key, default=False):
    return get(key, "1" if default else "0").lower() in ("1", "true", "yes", "on")


SECRET_KEY = get("SECRET_KEY")
SERVER_SECRET = get("SERVER_SECRET")
if len(SECRET_KEY) < 32 or len(SERVER_SECRET) < 32:
    raise RuntimeError("SECRET_KEY / SERVER_SECRET manquants ou trop courts dans .env "
                       "(supprime le fichier pour en générer de nouveaux).")

SITE_NAME = get("SITE_NAME", "Mon site")
DEFAULT_LANG = get("DEFAULT_LANG", "en")
OWNER_EMAIL = get("OWNER_EMAIL").strip().lower()
ADMIN_EMAILS = tuple(e.strip().lower() for e in get("ADMIN_EMAILS").split(",") if e.strip())

SMTP_HOST = get("SMTP_HOST")
SMTP_PORT = int(get("SMTP_PORT", "587") or 587)
SMTP_USER = get("SMTP_USER")
SMTP_PASSWORD = get("SMTP_PASSWORD")
SMTP_FROM = get("SMTP_FROM") or SMTP_USER
MAIL_ACCOUNT = get("MAIL_ACCOUNT") or SMTP_FROM
MAIL_SECURITY = get("MAIL_SECURITY") or SMTP_FROM
MAIL_NOREPLY = get("MAIL_NOREPLY") or SMTP_FROM
MAIL_SUPPORT = get("MAIL_SUPPORT") or SMTP_FROM
MAIL_CONTACT = get("MAIL_CONTACT")

SUPPORT_EMAIL = get("SUPPORT_EMAIL") or MAIL_CONTACT
SUPPORT_URL = get("SUPPORT_URL")
TUNNEL_SUFFIXES = tuple(s.strip().lower() for s in get("TUNNEL_HOST_SUFFIXES", ".trycloudflare.com").split(",") if s.strip())

COOKIE_SECURE = flag("COOKIE_SECURE", True)

# Page d'entrée de ton serveur maison : elle échange le code à usage unique contre une session.
ENTRY_PATH = "/_pa/enter"

CODE_TTL = 600            # un code mail vaut 10 minutes
CODE_COOLDOWN = 60        # délai mini entre deux envois
CODE_MAX_TRY = 5
EXCHANGE_TTL = 60         # durée de vie du code d'entrée (secondes)
ACCESS_IDLE = 12 * 3600   # un jeton d'accès inutilisé 12 h expire
ACCESS_MAX = 7 * 86400    # durée de vie maximale d'un jeton d'accès
GUEST_TTL_DAYS = 30       # un invité inactif est supprimé après 30 jours
BEAT_TTL = 60             # serveur considéré hors ligne sans heartbeat depuis 60 s


def _terms_version():
    try:
        with open(os.path.join(PKG, "templates", "terms", "VERSION"), encoding="utf-8") as f:
            return f.read().strip() or "1"
    except OSError:
        return "1"


TERMS_VERSION = _terms_version()
