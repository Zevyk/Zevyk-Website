# coding: utf-8
"""Découverte des services : services/<id>/service.json + services/<id>/app.py (fonction register(app, svc)).

service.json :
  {"id": "logs", "port": 5102, "access": "vip", "nav": true, "order": 20, "color": "#4f6df5",
   "allow_banned": false,
   "name": {"en": "Logs", "fr": "Journaux"}, "description": {"en": "...", "fr": "..."},
   "perms": {"logs.clear": "admin"}, "rescue": "moderator", "max_body_mb": 8}

L'icône du service est le fichier services/<id>/icon.svg (SVG en couleurs, voir core/icons.py).
`access` = rôle minimum pour ouvrir le service. `perms` = droits plus fins, chacun avec son rôle minimum.
`rescue` (facultatif) = rôle minimum pouvant redémarrer le service depuis la page de secours, affichée à la place d'une
erreur quand le service est arrêté ou planté. `max_body_mb` (facultatif, 8 par défaut) = taille maximale d'une requête.
`ws_routes` (facultatif) = {nom: port} : serveurs WebSocket extérieurs au site (par exemple les terminaux du moniteur, lancés
par systemd sous d'autres utilisateurs Unix). nginx route /s/<session>/<service>/ws/<nom> vers 127.0.0.1:<port>.
`style_inline` (facultatif, false par défaut) = autorise les styles en ligne dans la page (xterm.js en injecte).
`ws_port` (facultatif) = port d'un serveur WebSocket du service : app.py définit alors start_realtime(svc), et nginx y
envoie /s/<session>/<id>/ws (X-Sid et X-Script-Name comme pour les routes HTTP).
Les dossiers dont le nom commence par « _ » ou « . » sont ignorés."""
import importlib
import importlib.util
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field

from . import auth, config, i18n, icons

log = logging.getLogger("registry")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
RESERVED_IDS = {"core", "s", "static", "api"}


class RegistryError(Exception):
    pass


@dataclass
class Service:
    id: str
    path: str
    port: int
    access: str = "user"
    allow_banned: bool = False
    nav: bool = True
    order: int = 100
    color: str = "#4f6df5"
    names: dict = field(default_factory=dict)
    descriptions: dict = field(default_factory=dict)
    perms: dict = field(default_factory=dict)
    rescue: str = ""
    max_body_mb: int = 8
    ws_port: int = 0
    ws_routes: dict = field(default_factory=dict)
    style_inline: bool = False
    module: object = None

    @property
    def icon(self):
        """SVG en ligne de services/<id>/icon.svg (icône par défaut si le fichier manque)."""
        return icons.of_folder(self.path)

    def name(self, lang):
        """Nom du service : lang/<langue>/<id>.json (« meta.name », traduit par le service de traduction), sinon le manifeste."""
        key = f"{self.id}.meta.name"
        return (i18n.get(key, lang, False) or self.names.get(lang) or i18n.get(key, "en", False)
                or self.names.get("en") or self.id)

    def description(self, lang):
        key = f"{self.id}.meta.description"
        return (i18n.get(key, lang, False) or self.descriptions.get(lang) or i18n.get(key, "en", False)
                or self.descriptions.get("en") or "")

    def can_open(self, user):
        if user is None:
            return False
        if user.banned:
            return self.allow_banned
        return user.level >= auth.LEVELS[self.access]

    @property
    def assets_dir(self):
        return os.path.join(self.path, "static")


_services = []


def services():
    return list(_services)


def get(service_id):
    return next((s for s in _services if s.id == service_id), None)


def visible_for(user):
    return [s for s in _services if s.nav and s.can_open(user)]


def _text_dict(raw, what):
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        raise RegistryError(f"{what} : un objet {{langue: texte}} est attendu")
    return raw


def _load_module(sid, folder):
    spec = importlib.util.spec_from_file_location(f"hub_service_{sid}", os.path.join(folder, "app.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "register", None)):
        raise RegistryError("app.py doit définir register(app, svc)")
    return module


def unload(svc):
    """Prépare le rechargement d'un service : arrête son serveur temps réel (stop_realtime(svc), facultatif), puis oublie tous
    les modules Python chargés depuis son dossier (app.py, ses bibliothèques, ses jeux...). Rend ces modules, pour pouvoir les
    remettre si le nouveau code est cassé. Les modules de core/ ne sont pas touchés : pour eux, il faut redémarrer le serveur entier."""
    stopper = getattr(svc.module, "stop_realtime", None)
    if svc.ws_port and callable(stopper):
        try:
            stopper(svc)
        except Exception:                                        # noqa: BLE001
            log.exception("« %s » : le serveur temps réel ne s'est pas arrêté proprement", svc.id)
    folder, saved = os.path.abspath(svc.path) + os.sep, {}
    for name, mod in list(sys.modules.items()):
        path = getattr(mod, "__file__", None)
        if path and os.path.abspath(path).startswith(folder):
            saved[name] = sys.modules.pop(name)
    importlib.invalidate_caches()
    return saved


def reload_module(svc):
    """Relit app.py du service (après unload) et relit les textes de lang/. Le dossier du service doit être en tête de sys.path
    si app.py l'y met lui-même : c'est app.py qui s'en charge à l'exécution."""
    svc.module = _load_module(svc.id, svc.path)
    i18n.reset()


def discover(directory=None):
    """Lit tous les services et vérifie leurs manifestes (les traductions sont dans lang/, lues par core/i18n.py)."""
    directory = directory or config.SERVICES_DIR
    found, used_ports = [], {config.GATEWAY_PORT, config.NGINX_PORT}
    for name in sorted(os.listdir(directory)):
        folder = os.path.join(directory, name)
        if name.startswith(("_", ".")) or not os.path.isdir(folder):
            continue
        manifest = os.path.join(folder, "service.json")
        if not os.path.isfile(manifest):
            continue
        try:
            with open(manifest, encoding="utf-8") as f:
                raw = json.load(f)
            sid = raw.get("id")
            if sid != name or not _ID_RE.match(sid or "") or sid in RESERVED_IDS:
                raise RegistryError(f"'id' doit être « {name} » (a-z, 0-9, - et _, pas un nom réservé)")
            port = raw.get("port")
            if not isinstance(port, int) or not 1024 <= port <= 65535 or port in used_ports:
                raise RegistryError("'port' doit être un entier libre entre 1024 et 65535")
            access = raw.get("access", "user")
            if access not in auth.ASSIGNABLE_ACCESS:
                raise RegistryError(f"'access' doit être l'un de {', '.join(auth.ASSIGNABLE_ACCESS)}")
            color = raw.get("color", "#4f6df5")
            if not _COLOR_RE.match(color):
                raise RegistryError("'color' doit être une couleur hexadécimale (#rrggbb)")
            perms = raw.get("perms", {})
            if not isinstance(perms, dict) or any(v not in auth.ASSIGNABLE_ACCESS for v in perms.values()):
                raise RegistryError("'perms' : {droit: rôle minimum} attendu")
            rescue = raw.get("rescue", "")
            if rescue and rescue not in auth.ASSIGNABLE_ACCESS:
                raise RegistryError(f"'rescue' doit être l'un de {', '.join(auth.ASSIGNABLE_ACCESS)}")
            max_body = raw.get("max_body_mb", 8)
            if not isinstance(max_body, int) or not 1 <= max_body <= 500:
                raise RegistryError("'max_body_mb' doit être un entier entre 1 et 500")
            ws_port = raw.get("ws_port", 0)
            if ws_port and (not isinstance(ws_port, int) or not 1024 <= ws_port <= 65535 or ws_port in used_ports or ws_port == port):
                raise RegistryError("'ws_port' doit être un entier libre entre 1024 et 65535")
            ws_routes = raw.get("ws_routes", {})
            if not isinstance(ws_routes, dict) or len(ws_routes) > 8:
                raise RegistryError("'ws_routes' : {nom: port} attendu (8 au maximum)")
            seen_ws = set()
            for name_, port_ in ws_routes.items():
                if (not isinstance(name_, str) or not re.match(r"^[a-z0-9][a-z0-9-]{0,31}$", name_) or not isinstance(port_, int)
                        or not 1024 <= port_ <= 65535 or port_ in used_ports or port_ == port or port_ == ws_port or port_ in seen_ws):
                    raise RegistryError(f"'ws_routes' : « {name_} » doit avoir un nom (a-z, 0-9, -) et un port libre entre 1024 et 65535")
                seen_ws.add(port_)
            svc = Service(
                id=sid, path=folder, port=port, access=access,
                allow_banned=bool(raw.get("allow_banned", False)), nav=bool(raw.get("nav", True)),
                order=int(raw.get("order", 100)), color=color,
                names=_text_dict(raw.get("name"), "name"),
                descriptions=_text_dict(raw.get("description"), "description"), perms=perms,
                rescue=rescue, max_body_mb=max_body, ws_port=ws_port or 0,
                ws_routes=dict(ws_routes), style_inline=bool(raw.get("style_inline", False)))
            svc.module = _load_module(sid, folder)
        except (OSError, ValueError, RegistryError) as e:
            raise RegistryError(f"Service « {name} » : {e}") from e
        used_ports.add(port)
        if svc.ws_port:
            used_ports.add(svc.ws_port)
        used_ports.update(svc.ws_routes.values())
        found.append(svc)
    found.sort(key=lambda s: (s.order, s.id))
    _services[:] = found
    return services()
