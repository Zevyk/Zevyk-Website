# coding: utf-8
"""Serveur WebSocket minimal (RFC 6455), sans dépendance : du texte JSON uniquement.
Une connexion = un joueur dans une partie en cours. Il écoute sur 127.0.0.1:<ws_port> ; nginx lui transmet
/s/<session>/games/ws en ajoutant X-Sid (toujours écrasé : non falsifiable), comme pour les routes HTTP.

Messages client -> serveur : {"t":"hello","game":id,"room":code} (le premier), puis {"t":"msg","k":type,"d":données}
                             ou {"t":"rematch"} (demande de revanche, quand la partie est terminée)
Messages serveur -> client : {"t":"joined","d":{you,game,players}}, {"t":"players","d":[...]}, {"t":"msg","k","d"},
                             {"t":"ended"}, {"t":"restart"} (revanche lancée), {"t":"rematch","d":{n,of,ok}}.
                             Codes de fermeture : 4000 retiré du salon,
                             4002 jeu ouvert ailleurs, 4403 accès refusé, 4404 partie introuvable, 4429 trop de messages.
Le rôle est revérifié à chaque message (état de session en mémoire) et à neuf toutes les PING_EVERY secondes."""
import asyncio
import base64
import hashlib
import json
import logging
import threading
import time

from core import sessions
from games_lib import catalog, rooms

log = logging.getLogger("games.ws")
MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MSG = 16 * 1024
PING_EVERY = 10
MAX_RATE = 60                  # messages par seconde et par connexion
_svc = None


def _frame(op, payload=b""):
    n = len(payload)
    head = bytes([0x80 | op])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + n.to_bytes(2, "big")
    else:
        head += bytes([127]) + n.to_bytes(8, "big")
    return head + payload


class Conn:
    """Une connexion ; send() et close() peuvent être appelés depuis n'importe quel thread."""

    def __init__(self, loop, writer):
        self.loop, self.writer, self.closed = loop, writer, False

    def _raw(self, data):                                   # sur la boucle
        if not self.closed:
            try:
                self.writer.write(data)
            except Exception:                               # noqa: BLE001
                self.closed = True

    def _close(self, code):                                 # sur la boucle
        if not self.closed:
            self._raw(_frame(8, code.to_bytes(2, "big")))
            self.closed = True
            self.writer.close()

    def send(self, obj):
        data = _frame(1, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())
        self.loop.call_soon_threadsafe(self._raw, data)

    def close(self, code=1000):
        self.loop.call_soon_threadsafe(self._close, code)


def _can_play(user, game):
    manager = user.at_least(_svc.perms.get("games.manage", "admin"))
    return catalog.status(game, user, manager, "online") == "open"


async def _recv(reader, conn):
    """Lit un message. Retourne ("text", str) | ("pong", b"") | ("close", None)."""
    data = b""
    while True:
        h = await reader.readexactly(2)
        fin, op, masked, n = h[0] & 0x80, h[0] & 0x0F, h[1] & 0x80, h[1] & 0x7F
        if not masked:
            return ("close", None)
        if n == 126:
            n = int.from_bytes(await reader.readexactly(2), "big")
        elif n == 127:
            n = int.from_bytes(await reader.readexactly(8), "big")
        if n > MAX_MSG or len(data) + n > MAX_MSG:
            return ("close", None)
        mask = await reader.readexactly(4)
        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(await reader.readexactly(n)))
        if op == 8:
            return ("close", None)
        if op == 9:
            conn._raw(_frame(10, payload[:125]))
            continue
        if op == 10:
            return ("pong", b"")
        if op == 1:
            data = payload
        elif op == 0:
            data += payload
        else:
            return ("close", None)
        if fin:
            return ("text", data.decode("utf-8", "replace"))


async def _watch(conn, sid, game):
    """Ping régulier + contrôle d'accès à neuf (la session peut avoir changé de rôle ou été bannie)."""
    loop = asyncio.get_running_loop()
    while not conn.closed:
        await asyncio.sleep(PING_EVERY)
        conn._raw(_frame(9))
        sess = await loop.run_in_executor(None, sessions.get, sid)
        if not sess or not _can_play(sess.user, game):
            conn._close(4403)
            return


async def _session(reader, conn, sid, sess):
    kind, raw = await asyncio.wait_for(_recv(reader, conn), 10)
    try:
        hello = json.loads(raw) if kind == "text" else {}
    except ValueError:
        hello = {}
    game = catalog.get(hello.get("game") if isinstance(hello, dict) else None)
    code = str(hello.get("room") or "").upper() if isinstance(hello, dict) else ""
    if not game or not game.online or not _can_play(sess.user, game):
        return conn._close(4403)
    uid = sess.user.id
    try:
        players = rooms.mgr.attach(code, uid, conn, game.id)
    except rooms.RoomError:
        return conn._close(4404)
    watcher = asyncio.ensure_future(_watch(conn, sid, game))
    try:
        conn.send({"t": "joined", "d": {"you": uid, "game": game.id, "players": players}})
        rooms.mgr.hello(code, uid)
        stamp, count = time.time(), 0
        while not conn.closed:
            kind, raw = await _recv(reader, conn)
            if kind == "close":
                break
            rooms.mgr.touch(code, uid)
            if kind != "text":
                continue
            now = time.time()
            if now - stamp >= 1:
                stamp, count = now, 0
            count += 1
            if count > MAX_RATE:
                conn._close(4429)
                break
            if not _can_play(sess.user, game):
                conn._close(4403)
                break
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            if isinstance(m, dict) and m.get("t") == "rematch":
                rooms.mgr.rematch(code, uid)
            elif isinstance(m, dict) and m.get("t") == "msg" and isinstance(m.get("k"), str) and len(m["k"]) <= 32:
                rooms.mgr.message(code, uid, m["k"], m.get("d"))
    finally:
        watcher.cancel()
        rooms.mgr.detach(code, uid, conn)


async def _handle(reader, writer):
    loop = asyncio.get_running_loop()
    conn = Conn(loop, writer)
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        lines = head.decode("latin-1").split("\r\n")
        method = lines[0].split(" ", 1)[0]
        h = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                h[k.strip().lower()] = v.strip()
        if method != "GET" or h.get("upgrade", "").lower() != "websocket" or "sec-websocket-key" not in h:
            writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            return
        sid = h.get("x-sid", "")
        sess = await loop.run_in_executor(None, sessions.get, sid)
        if not sess:
            writer.write(b"HTTP/1.1 401 Unauthorized\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            return
        accept = base64.b64encode(hashlib.sha1((h["sec-websocket-key"] + MAGIC).encode()).digest()).decode()
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        await writer.drain()
        await _session(reader, conn, sid, sess)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError, ConnectionError, OSError):
        pass
    except asyncio.CancelledError:
        raise
    except Exception:                                       # noqa: BLE001
        log.exception("connexion WebSocket : erreur inattendue")
    finally:
        conn.closed = True
        try:
            writer.close()
        except Exception:                                   # noqa: BLE001
            pass


_box = {}


def stop():
    """Arrête le serveur WebSocket (ferme le port et toutes les connexions) : utilisé quand le moniteur recharge le service."""
    box = _box.pop("b", None)
    if not box or "loop" not in box:
        return
    loop, server, thread = box["loop"], box["server"], box.get("thread")

    async def shutdown():
        server.close()
        tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        loop.stop()

    try:
        asyncio.run_coroutine_threadsafe(shutdown(), loop)
    except RuntimeError:
        return
    if thread:
        thread.join(5)
    log.info("Temps réel des jeux arrêté")


def start(svc):
    """Lance le serveur WebSocket dans un thread (boucle asyncio dédiée)."""
    global _svc
    _svc = svc
    ready, box = threading.Event(), {}

    def run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            box["server"] = loop.run_until_complete(asyncio.start_server(_handle, "127.0.0.1", svc.ws_port, limit=16384))
        except OSError as e:
            box["error"] = e
            ready.set()
            return
        box["loop"] = loop
        ready.set()
        loop.run_forever()
        loop.close()

    box["thread"] = threading.Thread(target=run, daemon=True, name="games-ws")
    box["thread"].start()
    ready.wait(5)
    if "error" in box:
        raise box["error"]
    _box["b"] = box
    log.info("Temps réel des jeux sur 127.0.0.1:%d", svc.ws_port)
    return box
