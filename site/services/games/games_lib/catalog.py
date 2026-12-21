# coding: utf-8
"""Catalogue des jeux. Un jeu = un dossier games/<id>/ :
    game.json   manifeste (obligatoire) ; « modes » = les façons d'y jouer (solo, bot, local, online), chacune avec son rôle minimum
    icon.svg    l'icône du jeu, en couleurs (SVG ; une icône par défaut sinon)
    client.js   le jeu côté navigateur (obligatoire) ; client_<mode>.js pour un mode qui a son propre client ;
                client.css et autres fichiers (images, sons) en option
    server.py   les règles côté serveur (mode « online » uniquement) : class Game, voir README.md
    api.py      partie serveur d'un jeu hors ligne (réponse secrète, images téléchargées...) : handle() et media(), voir README.md
Les dossiers dont le nom commence par « _ » ou « . » sont ignorés. Un jeu cassé est ignoré (et signalé dans les
réglages admin) sans empêcher les autres de fonctionner."""
import importlib.util
import json
import logging
import os
import re
import threading

from core import auth, config, i18n, icons

log = logging.getLogger("games")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAMES_DIR = os.path.join(HERE, "games")
FILE_EXT = {".js", ".css", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".mp3", ".ogg", ".wav", ".json", ".txt", ".woff2"}
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_lock = threading.RLock()
_games, _errors, _settings = {}, {}, {}


def _settings_path():
    return os.path.join(config.DATA_DIR, "games", "settings.json")


MODES = ("solo", "bot", "local", "online")            # ordre d'affichage ; « online » = salons + WebSocket, les autres tournent dans le navigateur


class Game:
    def __init__(self, raw, folder):
        self.id, self.path = raw["id"], folder
        default = raw.get("access", "user")
        raw_modes = raw.get("modes")
        if raw_modes is None:                                       # ancien format : "type": "solo" | "multi"
            kind = raw.get("type", "solo")
            if kind not in ("solo", "multi"):
                raise ValueError("'type' doit être solo ou multi")
            raw_modes = {"online" if kind == "multi" else "solo": {}}
        if not isinstance(raw_modes, dict) or not raw_modes:
            raise ValueError("'modes' : au moins un mode parmi " + ", ".join(MODES))
        if set(raw_modes) - set(MODES):
            raise ValueError("mode inconnu : " + ", ".join(sorted(set(raw_modes) - set(MODES))) + " (attendu : " + ", ".join(MODES) + ")")
        self.base_access = {}
        for m in MODES:
            if m in raw_modes:
                conf = raw_modes[m] if isinstance(raw_modes[m], dict) else {}
                role = conf.get("access", default)
                if role not in auth.ASSIGNABLE_ACCESS:
                    raise ValueError(f"mode {m} : 'access' doit être l'un de " + ", ".join(auth.ASSIGNABLE_ACCESS))
                self.base_access[m] = role
        self.modes = list(self.base_access)
        self.online = "online" in self.modes
        self.type = "multi" if self.online else "solo"
        self.base_published = bool(raw.get("published", True))
        self.names, self.descriptions = dict(raw.get("name") or {}), dict(raw.get("description") or {})
        self.order = int(raw.get("order", 100))
        self.scores, self.max_score = bool(raw.get("scores", False)), int(raw.get("max_score", 1000000))
        self.server_scores = bool(raw.get("server_scores", False))      # le score vient de api.py (ctx.submit_score) : le client ne peut pas en envoyer
        players = raw.get("players") or {}
        self.min_players = int(players.get("min", 2)) if self.online else 1
        self.max_players = int(players.get("max", self.min_players)) if self.online else 1
        if not 1 <= self.min_players <= self.max_players <= 16:
            raise ValueError("'players' : 1 <= min <= max <= 16")
        for m in self.modes:
            if not os.path.isfile(os.path.join(folder, self.client_js(m))):
                raise ValueError(f"{self.client_js(m)} manquant (mode {m})")
        self.api = None
        api_file = os.path.join(folder, "api.py")
        if os.path.isfile(api_file):
            spec = importlib.util.spec_from_file_location(f"hubapi_{self.id}", api_file)
            self.api = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.api)
            if not callable(getattr(self.api, "handle", None)):
                raise ValueError("api.py doit définir handle(ctx, action, data)")
        self.module = None
        if self.online:
            server = os.path.join(folder, "server.py")
            if not os.path.isfile(server):
                raise ValueError("server.py manquant (mode online)")
            spec = importlib.util.spec_from_file_location(f"hubgame_{self.id}", server)
            self.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.module)
            if not isinstance(getattr(self.module, "Game", None), type):
                raise ValueError("server.py doit définir class Game")

    @property
    def icon(self):
        """SVG en ligne de games/<id>/icon.svg (icône par défaut si le fichier manque)."""
        return icons.of_folder(self.path)

    def client_js(self, mode):
        """Fichier navigateur d'un mode : client_<mode>.js s'il existe, sinon client.js."""
        specific = f"client_{mode}.js"
        return specific if os.path.isfile(os.path.join(self.path, specific)) else "client.js"

    def access_of(self, mode):
        """Rôle minimum d'un mode : réglage de l'admin, sinon celui du manifeste."""
        conf = _settings.get(self.id, {}).get("access")
        if isinstance(conf, str):
            return conf
        if isinstance(conf, dict) and conf.get(mode) in auth.ASSIGNABLE_ACCESS:
            return conf[mode]
        return self.base_access.get(mode, "user")

    def name(self, lang):
        """Nom du jeu : lang/<langue>/games.json (« g.<id>.name »), sinon le manifeste game.json."""
        key = f"games.g.{self.id}.name"
        return (i18n.get(key, lang, False) or self.names.get(lang) or i18n.get(key, "en", False)
                or self.names.get("en") or self.id)

    def description(self, lang):
        key = f"games.g.{self.id}.description"
        return (i18n.get(key, lang, False) or self.descriptions.get(lang) or i18n.get(key, "en", False)
                or self.descriptions.get("en") or "")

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
                cur = {}
                if "published" in v:
                    cur["published"] = bool(v["published"])
                acc = v.get("access")
                if acc in auth.ASSIGNABLE_ACCESS:                   # ancien format : un rôle pour tout le jeu
                    cur["access"] = acc
                elif isinstance(acc, dict):
                    cur["access"] = {m: r for m, r in acc.items() if m in MODES and r in auth.ASSIGNABLE_ACCESS}
                settings[gid] = cur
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


def status(game, user, manager=False, mode=None):
    """open (jouable) | locked (visible mais fermé : rôle insuffisant) | hidden (invisible : brouillon).
    Sans « mode » : open si au moins un mode est ouvert à ce rôle."""
    if not game.published:
        return "open" if manager else "hidden"
    modes = [mode] if mode else game.modes
    return "open" if any(m in game.modes and user.at_least(game.access_of(m)) for m in modes) else "locked"


def update(gid, access=None, published=None):
    """access : un rôle (tous les modes) ou {mode: rôle} (seulement ces modes)."""
    game = get(gid)
    if not game:
        raise KeyError(gid)
    if isinstance(access, str):
        if access not in auth.ASSIGNABLE_ACCESS:
            raise ValueError("access")
        patch = {m: access for m in game.modes}
    elif isinstance(access, dict):
        if not access or any(m not in game.modes or r not in auth.ASSIGNABLE_ACCESS for m, r in access.items()):
            raise ValueError("access")
        patch = dict(access)
    elif access is None:
        patch = None
    else:
        raise ValueError("access")
    with _lock:
        cur = dict(_settings.get(gid, {}))
        if patch is not None:
            cur["access"] = {**{m: game.access_of(m) for m in game.modes}, **patch}
        if published is not None:
            cur["published"] = bool(published)
        _settings[gid] = cur
        os.makedirs(os.path.dirname(_settings_path()), exist_ok=True)
        tmp = _settings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_settings, f, ensure_ascii=False, indent=1)
        os.replace(tmp, _settings_path())
