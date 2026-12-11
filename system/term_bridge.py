#!/usr/bin/env python3
"""term_bridge.py — pont WebSocket <-> terminal (PTY) pour le moniteur.

Un processus par rôle, lancé par systemd sous le VRAI utilisateur Unix de ce rôle :
    site-term-admin.service  : utilisateur « admin »       --role admin
    site-term-mod.service    : utilisateur « moderateur »  --role moderator
Il ouvre un shell sous son propre compte : les droits du terminal sont exactement ceux du compte Unix (sudo
compris, ou seulement les exceptions de sudoers). Aucun changement d'utilisateur, aucun droit spécial.

Authentification : le navigateur présente un ticket à usage unique (délivré par le moniteur après vérification
du rôle) ; ce programme le fait vérifier auprès de la passerelle du site (POST /_pa/term/verify, depuis cette
machine uniquement). Aucun secret n'est partagé avec ce programme : le shell qu'il ouvre ne peut pas en fabriquer.

Protocole WebSocket (nginx relaie /s/<session>/monitor/ws/term-... vers ce port, en réécrivant l'adresse en /ws) :
    client -> serveur : trame BINAIRE = octets à écrire dans le terminal (frappes, collage)
                        trame TEXTE   = JSON de contrôle : {"resize": [colonnes, lignes]}
    serveur -> client : trame BINAIRE = sortie du terminal
                        trame TEXTE   = JSON : {"type": "hello", "reattached": bool, "unix": "...", "host": "..."}
                                              {"type": "exit", "code": n}
    Codes de fermeture : 4001 session ouverte ailleurs, 4401 ticket refusé, 4429 trop de sessions, 4503 site injoignable.

La session survit à la déconnexion (rechargement de la page, coupure réseau, redémarrage du site depuis le terminal) :
elle est rattachée au compte du site, gardée DETACH_TTL secondes, et rejouée (dernières sorties) à la reconnexion.
Chaque ouverture/fermeture de session et chaque ligne exécutée (via term_rc.sh) va au journal (identifiant site-term-cmd).
Sans dépendance : bibliothèque standard de Python 3.9+ seulement (ce programme est exécuté sous des comptes à privilèges,
il ne charge donc rien qui soit modifiable par l'utilisateur « site »)."""
from __future__ import annotations

import argparse
import asyncio
import base64
import fcntl
import hashlib
import json
import logging
import os
import pwd
import pty
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import syslog
import termios
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = "1.0.0"  # doit correspondre à system["term_bridge.py"] dans site-version

MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_FRAME = 256 * 1024          # taille maximale d'une trame reçue du navigateur
RING_BYTES = 256 * 1024         # dernières sorties gardées pour la reconnexion
PING_EVERY = 25                 # secondes : évite qu'une connexion silencieuse soit coupée en route
RECV_TIMEOUT = 90               # sans aucune trame (même un pong) pendant ce délai : on coupe
BACKLOG_PAUSE = 1_000_000       # octets en attente d'envoi au-delà desquels on suspend la lecture du terminal
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

log = logging.getLogger("term")
ARGS = None


def clean(text, n=40):
    return re.sub(r"[^\w.\-]", "_", str(text))[:n] or "?"


def frame(op, payload=b""):
    n = len(payload)
    head = bytes([0x80 | op])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + n.to_bytes(2, "big")
    else:
        head += bytes([127]) + n.to_bytes(8, "big")
    return head + payload


def unmask(data, mask):
    n = len(data)
    if not n:
        return b""
    key = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(n, "big")


async def recv(reader, conn):
    """Lit un message. Retourne (opcode, payload) : 1 texte, 2 binaire, 10 pong, 8 fermeture."""
    data, first = b"", 0
    while True:
        h = await reader.readexactly(2)
        fin, op, masked, n = h[0] & 0x80, h[0] & 0x0F, h[1] & 0x80, h[1] & 0x7F
        if not masked:
            return 8, b""                                       # un client doit masquer ses trames
        if n == 126:
            n = int.from_bytes(await reader.readexactly(2), "big")
        elif n == 127:
            n = int.from_bytes(await reader.readexactly(8), "big")
        if n > MAX_FRAME or len(data) + n > MAX_FRAME:
            return 8, b""
        mask = await reader.readexactly(4)
        payload = unmask(await reader.readexactly(n), mask)
        if op == 8:
            return 8, b""
        if op == 9:
            conn.raw(frame(10, payload[:125]))
            continue
        if op == 10:
            return 10, b""
        if op in (1, 2):
            first, data = op, payload
        elif op == 0 and first:
            data += payload
        else:
            return 8, b""
        if fin:
            return first, data


class Conn:
    """Une connexion WebSocket. Tout se passe sur la boucle asyncio."""

    def __init__(self, writer):
        self.writer, self.closed = writer, False

    def raw(self, data):
        if not self.closed:
            try:
                self.writer.write(data)
            except Exception:                                   # noqa: BLE001
                self.closed = True

    def text(self, obj):
        self.raw(frame(1, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()))

    def binary(self, data):
        for i in range(0, len(data), 65536):
            self.raw(frame(2, data[i:i + 65536]))

    def backlog(self):
        try:
            return self.writer.transport.get_write_buffer_size()
        except Exception:                                       # noqa: BLE001
            return 0

    def close(self, code=1000):
        if not self.closed:
            self.raw(frame(8, code.to_bytes(2, "big")))
            self.closed = True
            try:
                self.writer.close()
            except Exception:                                   # noqa: BLE001
                pass


class Session:
    """Un shell et son terminal, rattaché à un compte du site."""

    def __init__(self, loop, who, shell, rc):
        self.loop, self.who = loop, who
        self.conn, self.detached_at, self.closed = None, time.time(), False
        self.ring, self.wbuf, self.paused = bytearray(), bytearray(), False
        self.started = time.time()
        self.unix = pwd.getpwuid(os.getuid())
        self.master = None
        self.proc = None
        self._spawn(shell, rc)

    def _spawn(self, shell, rc):
        pw = self.unix
        env = {
            "TERM": "xterm-256color", "COLORTERM": "truecolor", "PATH": PATH,
            "LANG": os.environ.get("LANG", "C.UTF-8"), "HOME": pw.pw_dir, "USER": pw.pw_name,
            "LOGNAME": pw.pw_name, "SHELL": shell,
            "SITE_WEB_USER": clean(self.who["pseudo"]), "SITE_WEB_ID": str(int(self.who["id"])),
        }
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))

        def child_setup():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        cmd = [shell, "--rcfile", rc, "-i"] if rc and os.path.isfile(rc) else [shell, "-i"]
        cwd = pw.pw_dir if os.path.isdir(pw.pw_dir) else "/"
        try:
            self.proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, cwd=cwd, env=env,
                                         preexec_fn=child_setup, close_fds=True)
        finally:
            os.close(slave)
        self.master = master
        os.set_blocking(master, False)
        self.loop.add_reader(master, self._on_read)

    # ── terminal -> navigateur ──
    def _on_read(self):
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError:                                         # EIO : le shell est terminé
            data = b""
        if not data:
            self.loop.create_task(self.finish())
            return
        self.ring += data
        if len(self.ring) > RING_BYTES:
            del self.ring[:len(self.ring) - RING_BYTES]
        if self.conn and not self.conn.closed:
            self.conn.binary(data)
            if self.conn.backlog() > BACKLOG_PAUSE and not self.paused:
                self.paused = True
                self.loop.remove_reader(self.master)
                self.loop.create_task(self._resume(self.conn))

    async def _resume(self, conn):
        try:
            await conn.writer.drain()
        except Exception:                                       # noqa: BLE001
            pass
        self.paused = False
        if not self.closed:
            self.loop.add_reader(self.master, self._on_read)

    # ── navigateur -> terminal ──
    def write(self, data):
        if self.closed:
            return
        self.wbuf += data
        self._flush()

    def _flush(self):
        while self.wbuf and not self.closed:
            try:
                n = os.write(self.master, self.wbuf)
            except BlockingIOError:
                self.loop.add_writer(self.master, self._flush)
                return
            except OSError:
                self.wbuf.clear()
                break
            del self.wbuf[:n]
        if not self.closed:
            self.loop.remove_writer(self.master)

    def resize(self, cols, rows):
        cols, rows = max(1, min(int(cols), 500)), max(1, min(int(rows), 500))
        if not self.closed:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    # ── rattachement ──
    def attach(self, conn):
        old = self.conn
        self.conn, self.detached_at = conn, None
        if old and old is not conn:
            old.close(4001)
        if self.paused:
            self.paused = False
            self.loop.add_reader(self.master, self._on_read)

    def detach(self, conn):
        if self.conn is conn:
            self.conn, self.detached_at = None, time.time()
            event(self.who, self.unix.pw_name, "detach")

    # ── fin ──
    async def finish(self, kill=False):
        if self.closed:
            return
        self.closed = True
        try:
            self.loop.remove_reader(self.master)
            self.loop.remove_writer(self.master)
        except Exception:                                       # noqa: BLE001
            pass
        proc = self.proc
        if proc.poll() is None:
            for sig in (signal.SIGHUP, signal.SIGKILL):
                try:
                    os.killpg(proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
                for _ in range(20):
                    if proc.poll() is not None:
                        break
                    await asyncio.sleep(0.1)
                if proc.poll() is not None:
                    break
        code = proc.poll()
        try:
            os.close(self.master)
        except OSError:
            pass
        conn = self.conn
        if conn and not conn.closed:
            conn.text({"type": "exit", "code": code})
            conn.close(1000)
        event(self.who, self.unix.pw_name, "close", f"{int(time.time() - self.started)} s, code {code}")
        manager.forget(self)


class Manager:
    def __init__(self):
        self.sessions = {}                                      # id du compte du site -> Session

    def forget(self, sess):
        if self.sessions.get(sess.who["id"]) is sess:
            del self.sessions[sess.who["id"]]

    def attach(self, loop, who, conn, shell, rc, max_sessions):
        sess = self.sessions.get(who["id"])
        reattached = bool(sess and not sess.closed)
        if reattached:
            sess.attach(conn)
            event(who, sess.unix.pw_name, "reattach")
            return sess, True
        if len([s for s in self.sessions.values() if not s.closed]) >= max_sessions:
            return None, False
        sess = Session(loop, who, shell, rc)
        self.sessions[who["id"]] = sess
        sess.attach(conn)
        event(who, sess.unix.pw_name, "open")
        return sess, False

    async def reaper(self, ttl):
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for sess in list(self.sessions.values()):
                if sess.closed:
                    continue
                if sess.proc.poll() is not None:
                    await sess.finish()
                elif sess.detached_at and now - sess.detached_at > ttl:
                    log.info("session de %s fermée : détachée depuis plus de %d s", sess.who["pseudo"], ttl)
                    await sess.finish(kill=True)

    async def close_all(self):
        for sess in list(self.sessions.values()):
            await sess.finish(kill=True)


manager = Manager()


def event(who, unix_user, name, detail=""):
    """Une ligne dans le journal des commandes (identifiant « site-term-cmd »), lue par le moniteur."""
    line = f"webid={int(who['id'])} web={clean(who['pseudo'])} unix={unix_user} event={name}"
    if detail:
        line += f" detail={detail}"
    syslog.syslog(syslog.LOG_INFO, line)
    log.info("%s : %s%s", who["pseudo"], name, f" ({detail})" if detail else "")


def verify(ticket):
    """Demande à la passerelle si ce ticket est valide pour ce rôle. None si refusé ; lève OSError si injoignable."""
    body = json.dumps({"ticket": ticket[:64], "role": ARGS.role}).encode()
    req = urllib.request.Request(ARGS.gateway.rstrip("/") + "/_pa/term/verify", body, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            who = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return None
        raise OSError(f"passerelle : HTTP {e.code}") from e
    except (urllib.error.URLError, ValueError) as e:
        raise OSError(f"passerelle injoignable : {e}") from e
    if not isinstance(who, dict) or not isinstance(who.get("id"), int) or not who.get("pseudo"):
        return None
    return who


async def pinger(conn):
    while not conn.closed:
        await asyncio.sleep(PING_EVERY)
        conn.raw(frame(9))


async def handle(reader, writer):
    loop = asyncio.get_running_loop()
    conn = Conn(writer)
    sess = None
    pinging = None
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        h = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                h[k.strip().lower()] = v.strip()
        if (len(parts) < 2 or parts[0] != "GET" or h.get("upgrade", "").lower() != "websocket"
                or "sec-websocket-key" not in h or h.get("sec-websocket-version") != "13"):
            writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            return
        accept = base64.b64encode(hashlib.sha1((h["sec-websocket-key"] + MAGIC).encode()).digest()).decode()
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        await writer.drain()

        ticket = (urllib.parse.parse_qs(urllib.parse.urlsplit(parts[1]).query).get("t") or [""])[0]
        try:
            who = await loop.run_in_executor(None, verify, ticket) if ticket else None
        except OSError as e:
            log.error("vérification du ticket impossible : %s", e)
            return conn.close(4503)
        if not who:
            log.warning("ticket refusé")
            return conn.close(4401)
        sess, reattached = manager.attach(loop, who, conn, ARGS.shell, ARGS.rc, ARGS.max_sessions)
        if sess is None:
            return conn.close(4429)
        conn.text({"type": "hello", "reattached": reattached, "unix": sess.unix.pw_name, "host": socket.gethostname()})
        if reattached and sess.ring:
            conn.binary(bytes(sess.ring))
        pinging = asyncio.ensure_future(pinger(conn))
        while not conn.closed:
            op, payload = await asyncio.wait_for(recv(reader, conn), RECV_TIMEOUT)
            if op == 8:
                break
            if op == 2:
                sess.write(payload)
            elif op == 1:
                try:
                    msg = json.loads(payload.decode("utf-8", "replace"))
                    cols, rows = msg["resize"]
                    sess.resize(cols, rows)
                except (ValueError, KeyError, TypeError):
                    pass
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError, ConnectionError, OSError):
        pass
    except asyncio.CancelledError:
        raise
    except Exception:                                           # noqa: BLE001
        log.exception("connexion : erreur inattendue")
    finally:
        if pinging:
            pinging.cancel()
        if sess:
            sess.detach(conn)
        conn.closed = True
        try:
            writer.close()
        except Exception:                                       # noqa: BLE001
            pass


async def amain():
    loop = asyncio.get_running_loop()
    server = await asyncio.start_server(handle, ARGS.host, ARGS.port, limit=65536)
    asyncio.ensure_future(manager.reaper(ARGS.detach_ttl))
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    log.info("pont « %s » %s prêt sur %s:%d (compte Unix : %s)", ARGS.role, __version__, ARGS.host, ARGS.port,
             pwd.getpwuid(os.getuid()).pw_name)
    await stop.wait()
    server.close()
    await manager.close_all()


def main():
    global ARGS
    if "--version" in sys.argv[1:]:
        print(__version__)
        return 0
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--role", choices=("admin", "moderator"), required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--gateway", default="http://127.0.0.1:5010", help="adresse de la passerelle du site (vérification des tickets)")
    ap.add_argument("--shell", default=shutil.which("bash") or "/bin/bash")
    ap.add_argument("--rc", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "term_rc.sh"))
    ap.add_argument("--detach-ttl", type=int, default=600, help="secondes de survie d'une session sans navigateur")
    ap.add_argument("--max-sessions", type=int, default=8)
    ap.add_argument("--allow-root", action="store_true", help=argparse.SUPPRESS)      # tests uniquement
    ap.add_argument("--version", action="store_true")
    ARGS = ap.parse_args()
    if ARGS.version:
        print(__version__)
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    log.name = "term-" + ("admin" if ARGS.role == "admin" else "mod")
    syslog.openlog("site-term-cmd", 0, syslog.LOG_LOCAL5)
    if os.geteuid() == 0 and not ARGS.allow_root:
        print("term_bridge.py ne doit pas tourner en root : lance-le sous l'utilisateur du rôle (voir le .service)", file=sys.stderr)
        return 1
    asyncio.run(amain())
    return 0


if __name__ == "__main__":
    sys.exit(main())
