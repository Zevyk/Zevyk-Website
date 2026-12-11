# coding: utf-8
"""Jeux : hub (liste des jeux), salons, fenêtres de jeu, scores, réglages admin.

Qui voit quoi (chaque jeu a son rôle minimum, modifiable par l'admin ; service.json > access = guest) :
  tout le monde      les jeux ouverts à son rôle ; les autres jeux publiés apparaissent verrouillés
  salons             publics (listés pour tous ceux qui ont accès au jeu) ou privés (rejoints avec leur code ; listés
                     seulement pour rooms.moderate) : le switch est à la création et dans la salle d'attente
  brouillon          invisible pour tous sauf les titulaires du droit games.manage (qui peuvent le tester)
  games.manage       réglages : rôle minimum et publication de chaque jeu, rechargement du catalogue
  rooms.moderate     voir, expulser, fermer n'importe quel salon
  scores.moderate    supprimer un score du classement
  rooms.create       créer un salon (invité par défaut)
Chaque route qui touche un jeu passe par _find() : le rôle est vérifié côté serveur à chaque requête (page, fichiers du
jeu, API) et à chaque message WebSocket ; masquer une tuile ne protège rien à elle seule. Les fichiers des jeux ne sont
JAMAIS dans static/ (servi par nginx sans contrôle de session) mais servis par la route /files/.
Les parties tournent dans leur propre fenêtre (/play/...), les salons s'actualisent par interrogation (HTTP), et le
WebSocket (games_lib/rt.py) ne sert qu'aux messages en cours de partie."""
import os
import sys
import time

from flask import abort, g, jsonify, redirect, render_template, request, send_from_directory, url_for

from core import i18n
from core.web import can, csrf_token, require

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from games_lib import catalog, rooms, rt, store  # noqa: E402

_JS = ("rooms_none", "waiting", "playing", "full", "resume", "view", "host", "ready", "not_ready", "im_ready", "cancel_ready",
       "start", "open_game", "leave", "kick", "close_room", "confirm_close", "room_closed", "back_lobby", "saved",
       "confirm_del", "need_players", "join", "connecting", "reconnecting", "lost", "ended", "closed_4000", "closed_4002",
       "closed_4403", "closed_4404", "closed_4429", "private", "rematch", "rematch_wait", "rematch_none")
_ERR = ("generic", "not_found", "full", "started", "forbidden", "players", "not_ready", "busy", "game_error", "bad_request",
        "http_400", "http_403", "http_404", "session", "banned")
_last_score = {}


def start_realtime(svc):
    return rt.start(svc)


def _cfg(**extra):
    t = lambda key: i18n.t("games.js." + key, g.lang)          # noqa: E731
    cfg = {"base": request.script_root, "csrf": csrf_token(), "lang": g.lang,
           "me": {"id": g.user.id, "pseudo": g.user.pseudo, "role": g.user.role},
           "t": {k: t(k) for k in _JS},
           "err": {k: i18n.t("games.err." + k, g.lang) for k in _ERR},
           "roles": {r: i18n.t("roles." + r, g.lang) for r in ("guest", "user", "vip", "moderator", "admin", "owner")}}
    cfg.update(extra)
    return cfg


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _find(gid):
    """Le jeu demandé, ou 404 (inconnu / brouillon) ou 403 (rôle insuffisant)."""
    game = catalog.get(gid)
    if not game:
        abort(404)
    st = catalog.status(game, g.user, can("games.manage"))
    if st == "hidden":
        abort(404)
    if st == "locked":
        abort(403)
    return game


def _room_error(e):
    return jsonify(error=e.code), e.status


def register(app, svc):
    catalog.load()

    @app.get("/")
    def index():
        mgr = can("games.manage")
        tiles = []
        for game in catalog.all_games():
            st = catalog.status(game, g.user, mgr)
            if st != "hidden":
                tiles.append({"game": game, "status": st, "rooms": rooms.mgr.count(game.id) if game.type == "multi" else 0})
        return render_template("index.html", tiles=tiles, n_open=sum(1 for x in tiles if x["status"] == "open"))

    @app.get("/game/<gid>")
    def game_page(gid):
        game = _find(gid)
        cfg = _cfg(game=game.id, win={"w": game.win_w, "h": game.win_h}, lobby=request.script_root + request.path,
                   mod=can("rooms.moderate"))
        return render_template("game.html", game=game, cfg=cfg, can_create=can("rooms.create"), can_mod=can("scores.moderate"),
                               board=store.top(game.id) if game.scores else [], page="game")

    @app.get("/room/<code>")
    def room_page(code):
        snap = rooms.mgr.snapshot(code)
        if not snap:
            abort(404)
        game = _find(snap["game"])
        mine = any(p["id"] == g.user.id for p in snap["players"])
        if not mine and not can("rooms.moderate"):
            return redirect(url_for("game_page", gid=game.id))
        cfg = _cfg(game=game.id, code=snap["code"], win={"w": game.win_w, "h": game.win_h},
                   lobby=url_for("game_page", gid=game.id), mod=can("rooms.moderate"))
        return render_template("room.html", game=game, cfg=cfg, code=snap["code"])

    @app.get("/play/<gid>")
    @app.get("/play/<gid>/<code>")
    def play(gid, code=None):
        game = _find(gid)
        if (game.type == "multi") != bool(code):
            abort(404)
        back = url_for("game_page", gid=game.id)
        if code:
            snap = rooms.mgr.snapshot(code)
            if not snap or snap["game"] != game.id or not any(p["id"] == g.user.id for p in snap["players"]):
                abort(404)
            if snap["state"] != "playing":
                return redirect(url_for("room_page", code=snap["code"]))
            code, back = snap["code"], url_for("room_page", code=snap["code"])
        cfg = _cfg(game=game.id, room=code, back=back)
        cfg["t"].update({k: i18n.t("games.js." + k, g.lang) for k in ("connecting", "reconnecting", "lost", "ended")})
        return render_template("play.html", game=game, cfg=cfg)

    @app.get("/files/<gid>/<path:name>")
    def game_file(gid, name):
        game = _find(gid)
        if os.path.splitext(name)[1].lower() not in catalog.FILE_EXT:
            abort(404)
        return send_from_directory(game.path, name)

    # ── Salons ─────────────────────────────────────────────────────────
    @app.get("/api/rooms")
    def api_rooms():
        game = _find(request.args.get("game", ""))
        code = rooms.mgr.room_of(g.user.id)
        snap = rooms.mgr.snapshot(code) if code else None
        return jsonify(rooms=rooms.mgr.list(game.id, can("rooms.moderate")), mine=code if snap and snap["game"] == game.id else None)

    @app.post("/api/rooms")
    @require("rooms.create")
    def api_create():
        data = _body()
        game = _find(data.get("game"))
        if game.type != "multi" or not isinstance(data.get("private", False), bool):
            return jsonify(error="bad_request"), 400
        try:
            code = rooms.mgr.create(game, data.get("name"), g.user, data.get("private", False))
        except rooms.RoomError as e:
            return _room_error(e)
        return jsonify(ok=True, code=code, url=url_for("room_page", code=code))

    @app.get("/api/rooms/<code>")
    def api_room(code):
        snap = rooms.mgr.snapshot(code)
        if not snap:
            return jsonify(error="not_found"), 404
        _find(snap["game"])
        if any(p["id"] == g.user.id for p in snap["players"]):
            rooms.mgr.touch(snap["code"], g.user.id)
        elif not can("rooms.moderate"):
            return jsonify(error="forbidden"), 403
        return jsonify(snap)

    @app.post("/api/rooms/<code>/<action>")
    def api_room_action(code, action):
        data, uid, mod = _body(), g.user.id, can("rooms.moderate")
        try:
            if action == "join":
                snap = rooms.mgr.snapshot(code)
                if not snap:
                    raise rooms.RoomError("not_found", 404)
                _find(snap["game"])
                rooms.mgr.join(code, g.user)
            elif action == "leave":
                rooms.mgr.leave(uid)
            elif action == "ready":
                rooms.mgr.set_ready(code, uid, data.get("ready"))
            elif action == "start":
                rooms.mgr.start(code, uid)
            elif action == "kick":
                target = data.get("uid")
                if isinstance(target, bool) or not isinstance(target, int):
                    raise rooms.RoomError("bad_request")
                rooms.mgr.kick(code, uid, target, mod)
            elif action == "close":
                rooms.mgr.close(code, uid, mod)
            elif action == "visibility":
                if not isinstance(data.get("private"), bool):
                    raise rooms.RoomError("bad_request")
                rooms.mgr.set_private(code, uid, mod, data["private"])
            else:
                abort(404)
        except rooms.RoomError as e:
            return _room_error(e)
        return jsonify(ok=True)

    # ── Scores ─────────────────────────────────────────────────────────
    @app.post("/api/scores/<gid>")
    def api_score(gid):
        game = _find(gid)
        if game.type != "solo" or not game.scores:
            return jsonify(error="bad_request"), 400
        key, now = (g.user.id, gid), time.time()
        if now - _last_score.get(key, 0) < 2:
            return jsonify(error="busy"), 429
        _last_score[key] = now
        best = store.submit(gid, g.user.id, g.user.pseudo, g.user.is_guest, _body().get("score"), game.max_score)
        if best is None:
            return jsonify(error="bad_request"), 400
        return jsonify(ok=True, best=best)

    @app.post("/api/scores/<gid>/delete")
    @require("scores.moderate")
    def api_score_delete(gid):
        _find(gid)
        uid = _body().get("uid")
        if isinstance(uid, bool) or not isinstance(uid, int):
            return jsonify(error="bad_request"), 400
        return jsonify(ok=store.delete(gid, uid))

    # ── Réglages admin ─────────────────────────────────────────────────
    @app.get("/admin")
    @require("games.manage")
    def admin():
        return render_template("admin.html", games=catalog.all_games(), broken=catalog.errors(),
                               perms=sorted(svc.perms.items()), rooms=rooms.mgr, cfg=_cfg(admin=True),
                               roles=("guest", "user", "vip", "moderator", "admin"))

    @app.post("/api/admin/games/<gid>")
    @require("games.manage")
    def api_admin_game(gid):
        data = _body()
        published = data.get("published")
        if published is not None and not isinstance(published, bool):
            return jsonify(error="bad_request"), 400
        try:
            catalog.update(gid, data.get("access"), published)
        except KeyError:
            return jsonify(error="not_found"), 404
        except ValueError:
            return jsonify(error="bad_request"), 400
        return jsonify(ok=True)

    @app.post("/api/admin/rescan")
    @require("games.manage")
    def api_admin_rescan():
        catalog.load()
        return jsonify(ok=True)
