# coding: utf-8
"""Plan de contrôle du processus : les unités (un serveur HTTP par thread et par port), leur état voulu,
et les actions « redémarrer le serveur entier » / « arrêter le serveur ».

start_server.py y déclare les unités ; le moniteur et la page de secours de la passerelle les pilotent.
Ce module ne dépend d'aucun autre module du cœur (il peut être importé partout)."""
import logging
import os
import signal
import socket
import threading
import time

log = logging.getLogger("control")

# État partagé avec start_server.py (adresse du tunnel, type de porte d'entrée : « nginx » ou « proxy »).
state = {"tunnel_url": None, "tunnel_enabled": False, "front": None, "front_port": None}

_units = {}
_lock = threading.RLock()
_exit = {"mode": None}          # None | "restart" | "stop"


def make_server(app, port):
    """waitress si disponible, sinon le serveur de développement de Werkzeug."""
    try:
        from waitress.server import create_server
        return create_server(app, host="127.0.0.1", port=port, threads=6, ident="hub")
    except ImportError:
        from werkzeug.serving import make_server as werkzeug_server
        return werkzeug_server("127.0.0.1", port, app, threaded=True)


def _close(srv):
    if hasattr(srv, "shutdown"):                       # Werkzeug
        srv.shutdown()
        srv.server_close()
        return
    srv.close()                                        # waitress : ferme le socket et les threads de travail
    channels = getattr(srv, "_map", None)
    if channels is not None:                           # ... et les connexions encore ouvertes, sinon la boucle ne se termine pas
        try:
            from waitress import wasyncore
            wasyncore.close_all(channels)
        except Exception:                              # noqa: BLE001
            pass


def port_open(port, timeout=0.15):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


class Unit:
    """Un serveur HTTP local : une application WSGI, un port, un thread."""

    def __init__(self, uid, app, port, kind="service", stoppable=True, rebuild=None):
        self.id, self.app, self.port, self.kind, self.stoppable = uid, app, port, kind, stoppable
        self.rebuild = rebuild          # fonction() -> nouvelle application, qui relit le code du service sur le disque
        self._stale = False             # vrai après un arrêt : le prochain démarrage recharge le code
        self.server = None
        self.thread = None
        self.desired = False
        self.since = None
        self.error = ""

    def alive(self):
        return bool(self.thread and self.thread.is_alive())

    def _reload(self):
        """Recharge le code du service (python, modèles, textes) depuis le disque. Si le nouveau code est cassé,
        l'ancienne application repart quand même (le service ne tombe pas à cause d'une faute de frappe) et l'erreur est notée."""
        self._stale = False
        try:
            self.app = self.rebuild()
            log.info("« %s » : code rechargé depuis le disque", self.id)
            return ""
        except Exception as e:                          # noqa: BLE001
            log.exception("« %s » : rechargement impossible, l'ancienne version repart", self.id)
            return "rechargement impossible : " + (str(e) or e.__class__.__name__)

    def start(self):
        reload_error = ""
        with _lock:
            if self.alive():
                self.desired = True
                return
            if self._stale and self.rebuild:
                reload_error = self._reload()
            try:
                self.server = make_server(self.app, self.port)
            except OSError as e:
                self.desired, self.error = True, str(e)
                log.error("« %s » : démarrage impossible sur le port %d (%s)", self.id, self.port, e)
                raise
            run = getattr(self.server, "run", None) or self.server.serve_forever
            self.thread = threading.Thread(target=self._run, args=(run,), daemon=True, name=self.id)
            self.desired, self.since, self.error = True, time.time(), ""
            self.thread.start()
            if reload_error:
                self.error = reload_error
        log.info("« %s » démarré sur 127.0.0.1:%d", self.id, self.port)

    def _run(self, run):
        try:
            run()
        except Exception as e:                          # noqa: BLE001
            self.error = str(e) or e.__class__.__name__
            log.exception("« %s » s'est arrêté brutalement", self.id)

    def stop(self, timeout=6.0):
        with _lock:
            self.desired = False
            srv, thread = self.server, self.thread
            if srv:
                try:
                    _close(srv)
                except Exception as e:                  # noqa: BLE001
                    self.error = str(e)
                    log.warning("« %s » : fermeture imparfaite (%s)", self.id, e)
            if thread and thread is not threading.current_thread():
                thread.join(timeout)
            self.server = None
            if thread and thread.is_alive():
                self.error = "arrêt incomplet"
                log.warning("« %s » : le thread ne s'est pas arrêté dans les temps", self.id)
            else:
                self.thread, self.since = None, None
            self._stale = True
        log.info("« %s » arrêté", self.id)

    def restart(self):
        self.stop()
        time.sleep(0.2)
        self.start()

    @property
    def state_fast(self):
        """Comme status, sans tester le port (pour les pages : coût nul)."""
        if not self.desired:
            return "stopped"
        return "running" if self.alive() else "crashed"

    @property
    def status(self):
        """running | stopped (arrêté volontairement) | crashed (devrait tourner mais ne répond plus)."""
        if not self.desired:
            return "stopped"
        return "running" if self.alive() and port_open(self.port) else "crashed"


def add(uid, app, port, kind="service", stoppable=True, start=True, rebuild=None):
    unit = Unit(uid, app, port, kind, stoppable, rebuild)
    with _lock:
        _units[uid] = unit
    if start:
        unit.start()
    return unit


def get(uid):
    return _units.get(uid)


def units():
    return list(_units.values())


def clear():
    """Pour les tests."""
    for u in units():
        if u.alive():
            u.stop()
    _units.clear()
    _exit["mode"] = None


# ── Serveur entier ──────────────────────────────────────────────────────

def exit_mode():
    return _exit["mode"]


def _signal_main():
    os.kill(os.getpid(), signal.SIGINT)


def request_exit(mode, delay=0.8, signal_main=True):
    """Demande l'arrêt (« stop ») ou le redémarrage (« restart ») du processus. La boucle principale de
    start_server.py le voit passer, nettoie ses processus enfants (nginx, cloudflared), puis quitte ou se relance.
    Le délai laisse le temps de répondre à la requête qui l'a demandé."""
    if mode not in ("restart", "stop"):
        raise ValueError(mode)
    _exit["mode"] = mode
    log.warning("Demande %s du serveur", "d'arrêt" if mode == "stop" else "de redémarrage")
    if signal_main:
        threading.Timer(delay, _signal_main).start()
