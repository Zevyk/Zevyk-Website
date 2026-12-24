#!/usr/bin/env python3
# coding: utf-8
"""Lance tout : les services (un thread et un port chacun), la porte d'entrée, nginx (ou le proxy de
secours), le tunnel Cloudflare, et envoie l'adresse du tunnel à PythonAnywhere toutes les 20 s.

    python start_server.py              # normal
    python start_server.py --no-tunnel  # sans Cloudflare (tests en local sur http://127.0.0.1:8080)
    python start_server.py --check      # vérifie la configuration et les services, puis s'arrête
"""
import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core import config, control, devproxy, gateway, nginx, pa, registry, rescue, web  # noqa: E402

log = logging.getLogger("hub")
_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
state = control.state          # partagé avec le moniteur (état du tunnel, type de porte d'entrée)
_children = []


def _serve(app, port, name, kind="service", stoppable=True, rebuild=None):
    control.add(name, app, port, kind=kind, stoppable=stoppable, rebuild=rebuild)


def _start_realtime(svc):
    starter = getattr(svc.module, "start_realtime", None)
    if svc.ws_port and callable(starter):
        try:
            starter(svc)
        except Exception:                                 # noqa: BLE001
            log.exception("« %s » : le serveur temps réel n'a pas démarré", svc.id)


def _reload_service(svc):
    """Appelé à chaque (re)démarrage d'un service depuis le moniteur ou la page de secours : le code est relu sur le disque
    (app.py, bibliothèques du service, modèles, textes), puis l'application et le temps réel sont refaits. En cas d'erreur,
    l'ancien code est remis en place (et l'erreur remonte : le service repart avec son ancienne version)."""
    old_module = svc.module
    saved = registry.unload(svc)
    try:
        registry.reload_module(svc)
        app = web.create_app(svc)
    except BaseException:
        sys.modules.update(saved)
        svc.module = old_module
        _start_realtime(svc)
        raise
    _start_realtime(svc)
    return app


def _start_front(services, force_proxy):
    nginx_bin = None if force_proxy else shutil.which("nginx")
    if nginx_bin:
        conf = nginx.write(services)
        if rescue.enabled():
            log.info("Accès de secours : réseau local sur le port %d, internet sur l'adresse du tunnel", config.RESCUE_LAN_PORT)
        proc = subprocess.Popen([nginx_bin, "-p", config.RUN_DIR, "-c", conf])
        _children.append(proc)
        state["front"] = "nginx"
        log.info("nginx      127.0.0.1:%d", config.NGINX_PORT)
    else:
        devproxy.start()
        state["front"] = "proxy"
        log.warning("nginx introuvable : proxy Python de secours sur 127.0.0.1:%d", config.NGINX_PORT)
        if any(s.ws_port for s in services):
            log.warning("Le proxy de secours ne gère pas les WebSockets : le multijoueur des jeux et le terminal du moniteur exigent nginx.")


def _tunnel_loop():
    cloudflared = shutil.which("cloudflared")
    if not cloudflared:
        log.error("cloudflared introuvable : installe-le (sur Arch : pacman -S cloudflared) ou lance avec --no-tunnel.")
        return
    delay = 5
    while True:
        proc = subprocess.Popen([cloudflared, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{config.NGINX_PORT}"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        _children.append(proc)
        for line in proc.stdout:
            m = _URL_RE.search(line)
            # « api.trycloudflare.com » est l'API de Cloudflare, citée dans ses messages d'erreur : ce n'est pas le tunnel
            if m and m.group(0) != "https://api.trycloudflare.com" and state["tunnel_url"] != m.group(0):
                state["tunnel_url"] = m.group(0)
                log.info("Tunnel : %s", m.group(0))
                delay = 5
        state["tunnel_url"] = None
        log.warning("cloudflared s'est arrêté, nouvel essai dans %d s", delay)
        time.sleep(delay)
        delay = min(delay * 2, 60)


def _heartbeat_loop():
    failing = False
    while True:
        url = state["tunnel_url"]
        if url:
            try:
                ok = pa.heartbeat(url)
            except pa.PAError as e:
                ok = False
                err = str(e)
            else:
                err = "refusé par PythonAnywhere (secret ou adresse invalide ?)"
            if not ok and not failing:
                log.error("Heartbeat vers PythonAnywhere impossible : %s", err)
            elif ok and failing:
                log.info("Heartbeat rétabli")
            failing = not ok
        time.sleep(config.HEARTBEAT_EVERY)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-tunnel", action="store_true", help="ne lance pas cloudflared ni le heartbeat")
    ap.add_argument("--proxy", action="store_true", help="force le proxy Python au lieu de nginx")
    ap.add_argument("--check", action="store_true", help="vérifie la configuration puis quitte")
    args = ap.parse_args()
    # Sous systemd, la sortie va dans le journal (en RAM sur le Pi) que le moniteur relit : pas d'heure (le journal
    # horodate) mais le nom du logger, qui sert de « service » dans le filtre du moniteur.
    fmt = "%(levelname)s %(name)s: %(message)s" if os.environ.get("JOURNAL_STREAM") else "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.INFO, format=fmt, datefmt="%H:%M:%S")
    logging.getLogger("werkzeug").setLevel(logging.ERROR)     # ne jamais écrire les codes d'entrée dans les logs

    for problem in config.problems():
        log.error(problem)
    if config.problems():
        sys.exit("Complète le fichier .env puis relance.")

    rescue.setup()                                  # avant nginx : il n'ouvre le port local que si l'accès est activé
    services = registry.discover()
    log.info("%d service(s) : %s", len(services), ", ".join(s.id for s in services) or "aucun")
    if args.check:
        conf = nginx.write(services)
        nginx_bin = shutil.which("nginx")
        if nginx_bin:
            res = subprocess.run([nginx_bin, "-t", "-p", config.RUN_DIR, "-c", conf], capture_output=True, text=True)
            print(res.stderr.strip())
            sys.exit(res.returncode)
        print("Configuration lue ; nginx n'est pas installé (le proxy Python de secours sera utilisé).")
        return

    os.makedirs(config.RUN_DIR, exist_ok=True)
    state["front_port"], state["tunnel_enabled"] = config.NGINX_PORT, not args.no_tunnel
    _serve(gateway.create_app(), config.GATEWAY_PORT, "gateway", kind="infra", stoppable=False)
    for svc in services:
        _serve(web.create_app(svc), svc.port, svc.id, rebuild=lambda s=svc: _reload_service(s))
        _start_realtime(svc)
    _start_front(services, args.proxy)
    if args.no_tunnel:
        log.info("Prêt en local : ouvre une session avec le code d'entrée de la coque, ou teste http://127.0.0.1:%d/_pa/health", config.NGINX_PORT)
    else:
        threading.Thread(target=_tunnel_loop, daemon=True, name="tunnel").start()
        threading.Thread(target=_heartbeat_loop, daemon=True, name="heartbeat").start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        log.info("Arrêt…")
    finally:
        for proc in _children:
            proc.terminate()
    if control.exit_mode() == "restart":                      # demandé depuis le moniteur : on se relance à l'identique
        log.info("Redémarrage du serveur…")
        logging.shutdown()
        os.execv(sys.executable, [sys.executable] + sys.argv)


if __name__ == "__main__":
    main()
