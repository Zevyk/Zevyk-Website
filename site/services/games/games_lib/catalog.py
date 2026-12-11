# coding: utf-8
"""Catalogue des jeux. Un jeu = un dossier games/<id>/ :
    game.json   manifeste (obligatoire)
    client.js   le jeu côté navigateur (obligatoire) ; client.css et autres fichiers (images, sons) en option
    server.py   les règles côté serveur (jeux multijoueurs uniquement) : class Game, voir README.md
Les dossiers dont le nom commence par « _ » ou « . » sont ignorés. Un jeu cassé est ignoré (et signalé dans les
réglages admin) sans empêcher les autres de fonctionner."""
import importlib.util
import json
import logging
import os
import re
import threading

from core import auth, config

log = logging.getLogger("games")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAMES_DIR = os.path.join(HERE, "games")
FILE_EXT = {".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".mp3", ".ogg", ".wav", ".json", ".txt", ".woff2"}
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_lock = threading.RLock()
_games, _errors, _settings = {}, {}, {}


def _settings_path():
    return os.path.join(config.DATA_DIR, "games", "settings.json")


class Game:
    def __init__(self, raw, folder):
        self.id, self.path = raw["id"], folder
        self.type = raw.get("type", "solo")
        if self.type not in ("solo", "multi"):
            raise ValueError("'type' doit être solo ou multi")
        self.base_access = raw.get("access", "user")
        if self.base_access not in auth.ASSIGNABLE_ACCESS:
            raise ValueError("'access' doit être l'un de " + ", ".join(auth.ASSIGNABLE_ACCESS))
        self.base_published = bool(raw.get("published", True))
        self.names, self.descriptions = dict(raw.get("name") or {}), dict(raw.get("description") or {})
        self.icon, self.order = str(raw.get("icon", "🎲"))[:8], int(raw.get("order", 100))
        self.scores, self.max_score = bool(raw.get("scores", False)), int(raw.get("max_score", 1000000))
        win = raw.get("window") or {}
        self.win_w, self.win_h = (min(max(int(win.get(k, d)), 320), 2000) for k, d in (("w", 900), ("h", 700)))
        players = raw.get("players") or {}
        self.min_players = int(players.get("min", 2)) if self.type == "multi" else 1
        self.max_players = int(players.get("max", self.min_players)) if self.type == "multi" else 1
        if not 1 <= self.min_players <= self.max_players <= 16:
            raise ValueError("'players' : 1 <= min <= max <= 16")
        if not os.path.isfile(os.path.join(folder, "client.js")):
            raise ValueError("client.js manquant")
        self.module = None
        if self.type == "multi":
            server = os.path.join(folder, "server.py")
            if not os.path.isfile(server):
                raise ValueError("server.py manquant (jeu multijoueur)")
            spec = importlib.util.spec_from_file_location(f"hubgame_{self.id}", server)
            self.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.module)
            if not isinstance(getattr(self.module, "Game", None), type):
                raise ValueError("server.py doit définir class Game")

    def name(self, lang):
        return self.names.get(lang) or self.names.get("en") or self.id

    def description(self, lang):
        return self.descriptions.get(lang) or self.descriptions.get("en") or ""

    @property
    def access(self):
        return _settings.get(self.id, {}).get("access", self.base_access)

    @property
    def published(self):
        return _settings.get(self.id, {}).get("published", self.base_published)

    @property
    def has_css(self):
        return os.path.isfile(os.path.join(self.path, "client.css"))


def load():
    """(Re)lit tous les jeux et les réglages de l'admin."""
    found, errors = {}, {}
    if os.path.isdir(GAMES_DIR):
        for name in sorted(os.listdir(GAMES_DIR)):
            folder = os.path.join(GAMES_DIR, name)
            if name.startswith(("_", ".")) or not os.path.isfile(os.path.join(folder, "game.json")):
                continue
            try:
                with open(os.path.join(folder, "game.json"), encoding="utf-8") as f:
                    raw = json.load(f)
                if raw.get("id") != name or not _ID.match(name):
                    raise ValueError(f"'id' doit être « {name} » (a-z, 0-9, - et _)")
                found[name] = Game(raw, folder)
            except Exception as e:                                  # noqa: BLE001
                errors[name] = str(e) or e.__class__.__name__
                log.error("Jeu « %s » ignoré : %s", name, errors[name])
    settings = {}
    try:
        with open(_settings_path(), encoding="utf-8") as f:
            raw = json.load(f)
        for gid, v in raw.items():
            if isinstance(v, dict):
                settings[gid] = {k: v[k] for k in ("access", "published")
                                 if k in v and (k != "access" or v[k] in auth.ASSIGNABLE_ACCESS)}
    except (OSError, ValueError, AttributeError):
        pass
    with _lock:
        _games.clear(), _errors.clear(), _settings.clear()
        _games.update(found), _errors.update(errors), _settings.update(settings)


def get(gid):
    return _games.get(gid or "")


def all_games():
    return sorted(_games.values(), key=lambda g: (g.order, g.id))


def errors():
    return dict(_errors)


def status(game, user, manager=False):
    """open (jouable) | locked (visible mais fermé : rôle insuffisant) | hidden (invisible : brouillon)."""
    if not game.published:
        return "open" if manager else "hidden"
    return "open" if user.at_least(game.access) else "locked"


def update(gid, access=None, published=None):
    game = get(gid)
    if not game:
        raise KeyError(gid)
    if access is not None and access not in auth.ASSIGNABLE_ACCESS:
        raise ValueError("access")
    with _lock:
        cur = dict(_settings.get(gid, {}))
        if access is not None:
            cur["access"] = access
        if published is not None:
            cur["published"] = bool(published)
        _settings[gid] = cur
        os.makedirs(os.path.dirname(_settings_path()), exist_ok=True)
        tmp = _settings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_settings, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _settings_path())
