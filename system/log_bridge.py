#!/usr/bin/env python3
"""log_bridge.py — lecteur du journal systemd pour le moniteur.

Tourne sous l'utilisateur « site-logs », membre du groupe systemd-journal (seul groupe autorisé à lire le journal :
c'est pour ne pas donner ce droit — qui ouvre TOUS les logs de la machine — au processus du site, exposé sur Internet).
Il suit `journalctl -f` pour les unités du site et pour les lignes de terminal, garde les dernières entrées en mémoire
et les sert au moniteur par un socket Unix réservé au groupe « site » (GET /logs?stream=server|cmd&after=<id>...).

Deux flux :
  server : les unités du site (site-server, site-mount, site-logs, site-pa-push), sans les terminaux (site-term-*, source « term-... »). Les lignes Python « NIVEAU logger: message »
           sont décodées (le logger devient la « source » du filtre) ; les autres prennent le nom de l'unité.
  cmd    : identifiant « site-term-cmd » : ouvertures/fermetures de session et lignes exécutées dans les terminaux,
           avec le pseudo du site (« webid=12 web=Theo unix=admin cmd=... »).
Le journal est en RAM (journald Storage=volatile) : tout disparaît au redémarrage du Pi, c'est voulu.
Sans dépendance : bibliothèque standard de Python 3.9+ seulement."""
from __future__ import annotations

import argparse
import grp
import http.server
import json
import logging
import os
import re
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import deque

__version__ = "1.0.2"  # doit correspondre à system["log_bridge.py"] dans site-version

UNITS = ("site-server", "site-mount", "site-logs", "site-pa-push")      # pas les terminaux : leurs ouvertures de session sont dans le flux « cmd »
RING = {"server": 5000, "cmd": 2000}
SEED = {"server": 3000, "cmd": 1000}
LEVELS = {0: "CRITICAL", 1: "CRITICAL", 2: "CRITICAL", 3: "ERROR", 4: "WARNING", 5: "INFO", 6: "INFO", 7: "DEBUG"}
PY_LINE = re.compile(r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL) ([\w.\-]+): (.*)$", re.S)
CMD_LINE = re.compile(r"^webid=(\d+) web=(\S+) unix=(\S+) (?:event=(\w+)(?: detail=(.*))?|cmd=(.*))$", re.S)

log = logging.getLogger("site-logs")


class Stream:
    """Les dernières entrées d'un flux, avec des identifiants croissants."""

    def __init__(self, name):
        self.name, self.lock, self.next_id = name, threading.Lock(), 1
        self.ring = deque(maxlen=RING[name])
        self.error = None
        self.last = None           # dernier curseur journald, pour reprendre sans doublon après un redémarrage de journalctl

    def push(self, entry):
        with self.lock:
            entry["id"] = self.next_id
            self.next_id += 1
            self.ring.append(entry)

    def query(self, after=0, limit=500, source="", q="", webid=None):
        q = (q or "").strip().lower()
        with self.lock:
            snapshot, last = list(self.ring), self.next_id - 1
            error = self.error
        out = []
        for e in snapshot:
            if e["id"] <= after:
                continue
            if self.name == "server":
                if source and e["source"] != source:
                    continue
                hay = f"{e['message']} {e['source']} {e['level']}"
            else:
                if webid is not None and e["webid"] != webid:
                    continue
                hay = f"{e['web']} {e['unix']} {e.get('cmd') or ''} {e.get('event') or ''}"
            if q and q not in hay.lower():
                continue
            out.append(e)
        sources = sorted({e["source"] for e in snapshot}) if self.name == "server" else []
        return {"entries": out[-limit:], "last": last, "sources": sources, "error": error}


STREAMS = {"server": Stream("server"), "cmd": Stream("cmd")}
EPOCH = int(time.time())


def text_of(msg):
    if isinstance(msg, list):                                   # message binaire : liste d'octets
        return bytes(msg).decode("utf-8", "replace")
    return str(msg or "")


def parse_server(rec, prev):
    ts = int(rec.get("__REALTIME_TIMESTAMP", "0")) / 1e6 or time.time()
    unit = (rec.get("_SYSTEMD_UNIT") or rec.get("SYSLOG_IDENTIFIER") or "?").removesuffix(".service")
    if unit.startswith("site-term-"):
        return None
    message = text_of(rec.get("MESSAGE")).rstrip("\n")
    m = PY_LINE.match(message)
    if m:
        level, name, message = m.group(1), m.group(2), m.group(3)
        if name.startswith("term-"):
            return None
        return {"ts": ts, "level": level, "source": name.split(".")[0], "unit": unit, "message": message}
    try:
        level = LEVELS.get(int(rec.get("PRIORITY", 6)), "INFO")
    except ValueError:
        level = "INFO"
    source = unit
    if prev and prev["unit"] == unit and unit == "site-server" and ts - prev["ts"] < 2:
        level, source = prev["level"], prev["source"]           # suite d'un message Python (traceback…)
    return {"ts": ts, "level": level, "source": source, "unit": unit, "message": message}


def parse_cmd(rec, prev):
    m = CMD_LINE.match(text_of(rec.get("MESSAGE")).rstrip("\n"))
    if not m:
        return None
    ts = int(rec.get("__REALTIME_TIMESTAMP", "0")) / 1e6 or time.time()
    entry = {"ts": ts, "webid": int(m.group(1)), "web": m.group(2), "unix": m.group(3), "event": m.group(4), "detail": m.group(5), "cmd": m.group(6)}
    return entry


def follow(name):
    """Suit journalctl pour un flux ; se relance (sans doublon) s'il s'arrête."""
    stream = STREAMS[name]
    parse = parse_server if name == "server" else parse_cmd
    prev = None
    first = True
    while True:
        cmd = ["journalctl", "-f", "-o", "json", "--no-pager"]
        if stream.last:
            cmd.append(f"--after-cursor={stream.last}")
        elif first:
            cmd += ["-n", str(SEED[name])]
        if name == "server":
            for unit in UNITS:
                cmd += ["-u", unit]
        else:
            cmd.append("SYSLOG_IDENTIFIER=site-term-cmd")
        first = False
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", bufsize=1)
        except OSError as e:
            stream.error = f"journalctl introuvable : {e}"
            log.error("%s", stream.error)
            time.sleep(15)
            continue
        threading.Thread(target=watch_stderr, args=(proc, stream), daemon=True).start()
        for line in proc.stdout:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            stream.last = rec.get("__CURSOR") or stream.last
            entry = parse(rec, prev)
            if entry:
                stream.push(entry)
                prev = entry
                stream.error = None
        proc.wait()
        log.warning("journalctl (%s) s'est arrêté (code %s), relance dans 5 s", name, proc.returncode)
        time.sleep(5)


def watch_stderr(proc, stream):
    for line in proc.stderr:
        low = line.lower()
        if "insufficient permissions" in low or "not seeing messages from other users" in low:
            stream.error = "permissions : site-logs doit être membre du groupe systemd-journal"
            log.error("%s", stream.error)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "site-logs"

    def address_string(self):
        return "unix"

    def log_message(self, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        args = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if url.path == "/health":
            return self._send(200, {"ok": True, "version": __version__, "epoch": EPOCH})
        if url.path != "/logs" or args.get("stream") not in STREAMS:
            return self._send(404, {"error": "not_found"})

        def num(key, default, lo, hi):
            try:
                return max(lo, min(hi, int(args.get(key, default))))
            except ValueError:
                return default

        webid = None
        if "webid" in args:
            webid = num("webid", -1, -1, 10 ** 9)
        res = STREAMS[args["stream"]].query(num("after", 0, 0, 10 ** 12), num("limit", 500, 1, 2000),
                                            args.get("source", "")[:40], args.get("q", "")[:100], webid)
        res["epoch"] = EPOCH
        self._send(200, res)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 32


def serve(path, group):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    server = Server(path, Handler)
    os.chmod(path, 0o660)
    try:
        os.chown(path, -1, grp.getgrnam(group).gr_gid)
    except (KeyError, PermissionError) as e:
        log.warning("socket : impossible de donner le groupe « %s » (%s)", group, e)
    return server


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--socket", default="/run/site-logs/logs.sock")
    ap.add_argument("--group", default="site", help="groupe autorisé à se connecter au socket (l'utilisateur du site)")
    ap.add_argument("--version", action="store_true")
    args = ap.parse_args()
    if args.version:
        print(__version__)
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    server = serve(args.socket, args.group)
    for name in STREAMS:
        threading.Thread(target=follow, args=(name,), daemon=True, name="follow-" + name).start()

    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("lecteur de journal %s prêt sur %s", __version__, args.socket)
    server.serve_forever()
    try:
        os.unlink(args.socket)
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
