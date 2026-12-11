# coding: utf-8
"""Salons et parties, en mémoire (perdus au redémarrage du serveur, comme les sessions).

Un seul verrou protège tout, y compris les appels aux règles du jeu : les routes HTTP (threads waitress) et le
serveur WebSocket (sa boucle asyncio) ne touchent donc jamais l'état en même temps.
Présence : tout signe de vie (page du salon, message ou pong WebSocket) remet `seen` à zéro ; au-delà de IDLE secondes
sans nouvelle, le joueur est retiré du salon (et le jeu en est averti par on_leave)."""
import logging
import secrets
import threading
import time

from games_lib import store

log = logging.getLogger("games.rooms")
CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
IDLE = 25
MAX_ROOMS = 60


class RoomError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


class Player:
    __slots__ = ("id", "pseudo", "role", "guest", "ready", "seen", "conn")

    def __init__(self, user):
        self.id, self.pseudo, self.role, self.guest = user.id, user.pseudo, user.role, user.is_guest
        self.ready, self.seen, self.conn = False, time.time(), None

    def public(self, room):
        return {"id": self.id, "pseudo": self.pseudo, "role": self.role, "host": self.id == room.host,
                "ready": self.ready or self.id == room.host}


class Room:
    def __init__(self, code, game, name, host):
        self.code, self.game, self.name, self.host = code, game, name, host
        self.players, self.state, self.obj, self.created = {}, "waiting", None, time.time()
        self.private, self.round, self.rematch = False, 0, set()

    def public(self):
        h = self.players.get(self.host)
        return {"code": self.code, "game": self.game.id, "name": self.name, "state": self.state, "host": self.host,
                "private": self.private,
                "host_pseudo": h.pseudo if h else "", "host_role": h.role if h else "",
                "min": self.game.min_players, "max": self.game.max_players,
                "players": [p.public(self) for p in self.players.values()]}


class Ctx:
    """Ce que le jeu (server.py) voit de son salon."""

    def __init__(self, mgr, room):
        self._m, self._r = mgr, room

    @property
    def players(self):
        return [{"id": p.id, "pseudo": p.pseudo, "role": p.role, "seat": i} for i, p in enumerate(self._r.players.values())]

    @property
    def round(self):
        """Numéro de la partie dans ce salon (1, 2... : augmente à chaque revanche) ; utile pour alterner qui commence."""
        return self._r.round

    def send(self, to, k, d=None):
        """to = « all » ou l'identifiant d'un joueur."""
        msg = {"t": "msg", "k": k, "d": d}
        for p in list(self._r.players.values()):
            if p.conn and (to == "all" or to == p.id):
                p.conn.send(msg)

    def end(self, scores=None):
        """Termine la partie. scores (facultatif) : {id_joueur: score}, gardés si le jeu a "scores": true."""
        self._m.finish(self._r, scores)


class Manager:
    def __init__(self):
        self.lock = threading.RLock()
        self.rooms = {}

    # ── lecture ────────────────────────────────────────────────────────
    def snapshot(self, code):
        with self.lock:
            self._prune()
            r = self.rooms.get((code or "").upper())
            return r.public() if r else None

    def list(self, gid, with_private=False):
        """Salons d'un jeu ; les privés ne sont listés que pour les modérateurs (with_private)."""
        with self.lock:
            self._prune()
            return [r.public() for r in self.rooms.values() if r.game.id == gid and (with_private or not r.private)]

    def room_of(self, uid):
        with self.lock:
            self._prune()
            return next((r.code for r in self.rooms.values() if uid in r.players), None)

    def count(self, gid, with_private=False):
        with self.lock:
            return sum(1 for r in self.rooms.values() if r.game.id == gid and (with_private or not r.private))

    def touch(self, code, uid):
        with self.lock:
            r = self.rooms.get(code)
            if r and uid in r.players:
                r.players[uid].seen = time.time()

    # ── actions du salon ───────────────────────────────────────────────
    def create(self, game, name, user, private=False):
        with self.lock:
            self._prune()
            if len(self.rooms) >= MAX_ROOMS:
                raise RoomError("busy", 503)
            self._leave_all(user.id)
            code = "".join(secrets.choice(CODE_CHARS) for _ in range(4))
            while code in self.rooms:
                code = "".join(secrets.choice(CODE_CHARS) for _ in range(4))
            room = Room(code, game, " ".join(str(name or "").split())[:30] or user.pseudo, user.id)
            room.private = bool(private)
            room.players[user.id] = Player(user)
            self.rooms[code] = room
            return code

    def join(self, code, user):
        with self.lock:
            self._prune()
            room = self._get(code)
            if user.id in room.players:
                room.players[user.id].seen = time.time()
                return room.public()
            if room.state != "waiting":
                raise RoomError("started", 409)
            if len(room.players) >= room.game.max_players:
                raise RoomError("full", 409)
            self._leave_all(user.id)
            room.players[user.id] = Player(user)
            return room.public()

    def leave(self, uid):
        with self.lock:
            self._leave_all(uid)

    def set_ready(self, code, uid, ready):
        with self.lock:
            room = self._member(code, uid)
            if room.state != "waiting":
                raise RoomError("started", 409)
            room.players[uid].ready = bool(ready)

    def start(self, code, uid):
        with self.lock:
            room = self._member(code, uid)
            if room.host != uid:
                raise RoomError("forbidden", 403)
            if room.state != "waiting":
                raise RoomError("started", 409)
            n = len(room.players)
            if not room.game.min_players <= n <= room.game.max_players:
                raise RoomError("players")
            if not all(p.ready or p.id == room.host for p in room.players.values()):
                raise RoomError("not_ready")
            self._begin(room)

    def set_private(self, code, actor, mod, private):
        with self.lock:
            room = self._get(code)
            if not (mod or room.host == actor):
                raise RoomError("forbidden", 403)
            room.private = bool(private)

    def rematch(self, code, uid):
        """Revanche : quand tous les joueurs (restés dans leur fenêtre de jeu) la demandent, une nouvelle partie
        démarre dans les mêmes fenêtres."""
        with self.lock:
            room = self.rooms.get(code)
            if not room or uid not in room.players or room.state != "waiting":
                return
            room.rematch.add(uid)
            if len(room.players) >= room.game.min_players and all(p.id in room.rematch and p.conn for p in room.players.values()):
                try:
                    self._begin(room)
                except RoomError:
                    self._rematch_status(room)
                return
            self._rematch_status(room)

    def kick(self, code, actor, target, mod):
        with self.lock:
            room = self._get(code)
            if not (mod or room.host == actor) or target == actor:
                raise RoomError("forbidden", 403)
            if target not in room.players:
                raise RoomError("not_found", 404)
            self._remove(room, target)

    def close(self, code, actor, mod):
        with self.lock:
            room = self._get(code)
            if not (mod or room.host == actor):
                raise RoomError("forbidden", 403)
            for p in room.players.values():
                if p.conn:
                    p.conn.close(4000)
            self.rooms.pop(room.code, None)

    # ── côté WebSocket ─────────────────────────────────────────────────
    def attach(self, code, uid, conn, gid):
        with self.lock:
            room = self.rooms.get(code)
            p = room.players.get(uid) if room else None
            if not p or room.state != "playing" or room.game.id != gid:      # le rôle vérifié est celui du jeu DU salon
                raise RoomError("no_room", 404)
            if p.conn is not None and p.conn is not conn:
                p.conn.close(4002)                                  # le jeu s'ouvre dans une autre fenêtre
            p.conn, p.seen = conn, time.time()
            return [q.public(room) for q in room.players.values()]

    def hello(self, code, uid):
        with self.lock:
            room = self.rooms.get(code)
            if room and room.state == "playing":
                self._call(room, "on_connect", uid)

    def detach(self, code, uid, conn):
        with self.lock:
            room = self.rooms.get(code)
            p = room.players.get(uid) if room else None
            if p and p.conn is conn:
                p.conn = None

    def message(self, code, uid, k, d):
        with self.lock:
            room = self.rooms.get(code)
            if room and room.state == "playing" and uid in room.players:
                self._call(room, "on_message", uid, k, d)

    # ── interne ────────────────────────────────────────────────────────
    def finish(self, room, scores=None):
        with self.lock:
            if room.state != "playing":
                return
            room.state, room.obj = "waiting", None
            if scores and room.game.scores:
                for pid, sc in scores.items():
                    p = room.players.get(pid)
                    if p:
                        store.submit(room.game.id, p.id, p.pseudo, p.guest, sc, room.game.max_score)
            room.rematch = set()
            for p in room.players.values():
                p.ready = False
                if p.conn:                                          # la fenêtre reste ouverte : revanche possible
                    p.conn.send({"t": "ended", "d": None})

    def _begin(self, room):
        """Démarre une partie (premier lancement ou revanche) ; les fenêtres déjà connectées reçoivent restart + l'état."""
        room.round += 1
        try:
            obj = room.game.module.Game(Ctx(self, room))
        except Exception:                                           # noqa: BLE001
            room.round -= 1
            log.exception("jeu « %s » : démarrage impossible", room.game.id)
            raise RoomError("game_error", 500)
        room.obj, room.state, room.rematch = obj, "playing", set()
        now = time.time()
        for p in room.players.values():
            p.seen = now
        for p in room.players.values():
            if p.conn:
                p.conn.send({"t": "restart", "d": {"round": room.round}})
        for p in list(room.players.values()):
            if p.conn:
                self._call(room, "on_connect", p.id)

    def _rematch_status(self, room):
        msg = {"t": "rematch", "d": {"n": len(room.rematch), "of": len(room.players),
                                     "ok": len(room.players) >= room.game.min_players}}
        for p in room.players.values():
            if p.conn:
                p.conn.send(msg)

    def _get(self, code):
        room = self.rooms.get((code or "").upper())
        if not room:
            raise RoomError("not_found", 404)
        return room

    def _member(self, code, uid):
        room = self._get(code)
        if uid not in room.players:
            raise RoomError("forbidden", 403)
        return room

    def _call(self, room, name, *args):
        fn = getattr(room.obj, name, None)
        if callable(fn):
            try:
                fn(*args)
            except Exception:                                       # noqa: BLE001
                log.exception("jeu « %s » : erreur dans %s", room.game.id, name)

    def _leave_all(self, uid):
        for room in list(self.rooms.values()):
            if uid in room.players:
                self._remove(room, uid)

    def _remove(self, room, uid):
        p = room.players.pop(uid, None)
        if p is None:
            return
        room.rematch.discard(uid)
        if p.conn:
            p.conn.close(4000)
        if not room.players:
            self.rooms.pop(room.code, None)
            return
        if room.host == uid:
            room.host = next(iter(room.players))
        if room.state == "playing":
            self._call(room, "on_leave", uid)
            if room.state == "playing":                             # le jeu n'a pas terminé la partie lui-même
                msg = {"t": "players", "d": [q.public(room) for q in room.players.values()]}
                for q in room.players.values():
                    if q.conn:
                        q.conn.send(msg)
                if len(room.players) < room.game.min_players:
                    self.finish(room)
        if room.state == "waiting":
            self._rematch_status(room)

    def _prune(self):
        now = time.time()
        for room in list(self.rooms.values()):
            for p in list(room.players.values()):
                if now - p.seen > IDLE:
                    self._remove(room, p.id)


mgr = Manager()
