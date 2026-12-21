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
Un jeu a des modes (solo, bot, local, online), chacun avec son rôle minimum : _find(gid, mode) vérifie celui du mode demandé.
Les parties tournent dans leur propre onglet (/play/...), les salons s'actualisent par interrogation (HTTP), et le
WebSocket (games_lib/rt.py) ne sert qu'aux messages en cours de partie."""
import logging
import os
import sys
import time

import types

from flask import Response, abort, g, jsonify, redirect, render_template, request, send_from_directory, url_for

from core import auth, config, i18n
from core.web import can, csrf_token, require

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from games_lib import catalog, rooms, rt, store  # noqa: E402

_JS = ("rooms_none", "waiting", "playing", "full", "resume", "view", "host", "ready", "not_ready", "im_ready", "cancel_ready",
       "start", "open_game", "leave", "kick", "close_room", "confirm_close", "room_closed", "back_lobby", "saved",
       "confirm_del", "need_players", "join", "connecting", "reconnecting", "lost", "ended", "closed_4000", "closed_4002",
       "closed_4403", "closed_4404", "closed_4429", "private", "rematch", "rematch_wait", "rematch_none", "no_scores", "del_score")
_ERR = ("generic", "not_found", "full", "started", "forbidden", "players", "not_ready", "busy", "game_error", "bad_request",
        "http_400", "http_403", "http_404", "session", "banned")
_last_score = {}
log = logging.getLogger("games")


def start_realtime(svc):
    return rt.start(svc)


def stop_realtime(svc):
    """Appelé par le moniteur avant de recharger le service : libère le port WebSocket."""
    rt.stop()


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


def _find(gid, mode=None):
    """Le jeu demandé, ou 404 (inconnu / brouillon / mode inexistant) ou 403 (rôle insuffisant).
    Sans « mode » : il suffit qu'un des modes soit ouvert à ce rôle."""
    game = catalog.get(gid)
    if not game or (mode and mode not in game.modes):
        abort(404)
    st = catalog.status(game, g.user, can("games.manage"), mode)
    if st == "hidden":
        abort(404)
    if st == "locked":
        abort(403)
    return game


def _ctx(game):
    """Ce que reçoit api.py d'un jeu : l'utilisateur, un dossier de données à lui, et l'envoi du score (vérifié côté serveur)."""
    user, folder = g.user, os.path.join(config.DATA_DIR, "games", game.id)
    return types.SimpleNamespace(user=user, lang=g.lang, gid=game.id, data_dir=folder, max_score=game.max_score,
                                 t=lambda key: i18n.get(key, g.lang),          # un texte de lang/ dans la langue du joueur (None s'il n'existe pas)
                                 submit_score=lambda n: store.submit(game.id, user.id, user.pseudo, user.is_guest, n, game.max_score))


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
                modes = [{"id": m, "status": catalog.status(game, g.user, mgr, m), "role": game.access_of(m)} for m in game.modes]
                lock = min((m["role"] for m in modes), key=auth.ASSIGNABLE_ACCESS.index)       # le rôle le plus bas qui ouvre un mode
                tiles.append({"game": game, "status": st, "modes": modes, "lock": lock,
                              "rooms": rooms.mgr.count(game.id) if game.online else 0})
        return render_template("index.html", tiles=tiles, n_open=sum(1 for x in tiles if x["status"] == "open"), cfg=_cfg())

    @app.get("/game/<gid>")
    def game_page(gid):
        game = _find(gid, "online" if catalog.get(gid) and catalog.get(gid).online else None)
        cfg = _cfg(game=game.id, lobby=request.script_root + request.path, mod=can("rooms.moderate"),
                   scores_mod=can("scores.moderate"), scores=game.scores)
        return render_template("game.html", game=game, cfg=cfg, can_create=can("rooms.create"), can_mod=can("scores.moderate"),
                               board=store.top(game.id) if game.scores else [], page="game")

    @app.get("/room/<code>")
    def room_page(code):
        snap = rooms.mgr.snapshot(code)
        if not snap:
            abort(404)
        game = _find(snap["game"], "online")
        mine = any(p["id"] == g.user.id for p in snap["players"])
        if not mine and not can("rooms.moderate"):
            return redirect(url_for("game_page", gid=game.id))
        cfg = _cfg(game=game.id, code=snap["code"], lobby=url_for("game_page", gid=game.id), mod=can("rooms.moderate"))
        return render_template("room.html", game=game, cfg=cfg, code=snap["code"])

    @app.get("/play/<gid>")
    @app.get("/play/<gid>/<code>")
    def play(gid, code=None):
        game = catalog.get(gid)
        if not game:
            abort(404)
        mode = "online" if code else request.args.get("mode")
        if mode is None:                                    # un seul mode hors ligne : pas besoin de le préciser
            offline = [m for m in game.modes if m != "online"]
            mode = offline[0] if len(offline) == 1 else None
        if mode not in game.modes or (mode == "online") != bool(code):
            abort(404)
        _find(gid, mode)
        back = url_for("game_page", gid=game.id) if mode == "solo" else url_for("index")
        if code:
            snap = rooms.mgr.snapshot(code)
            if not snap or snap["game"] != game.id or not any(p["id"] == g.user.id for p in snap["players"]):
                abort(404)
            if snap["state"] != "playing":
                return redirect(url_for("room_page", code=snap["code"]))
            code, back = snap["code"], url_for("room_page", code=snap["code"])
        cfg = _cfg(game=game.id, room=code, mode=mode, back=back)
        cfg["t"].update({k: i18n.t("games.js." + k, g.lang) for k in ("connecting", "reconnecting", "lost", "ended")})
        client = game.client_js(mode)                                   # les textes du jeu : lang/<langue>/games.json, « s.<jeu>.<client|mode> »
        cfg["s"] = i18n.section("games.s.%s.%s" % (game.id, "client" if client == "client.js" else client[7:-3]), g.lang)
        return render_template("play.html", game=game, cfg=cfg, mode=mode, client=game.client_js(mode))

    @app.get("/files/<gid>/<path:name>")
    def game_file(gid, name):
        game = _find(gid)
        if os.path.splitext(name)[1].lower() not in catalog.FILE_EXT:
            abort(404)
        return send_from_directory(game.path, name)

    # ── Partie serveur d'un jeu (api.py) ────────────────────────────────
    @app.post("/api/g/<gid>/<action>")
    def api_game(gid, action):
        game = _find(gid)
        if not game.api:
            abort(404)
        try:
            out = game.api.handle(_ctx(game), action, _body())
        except Exception:                                           # noqa: BLE001
            log.exception("api.py du jeu « %s » (action %s)", gid, action)
            return jsonify(error="game_error"), 500
        payload, status = out if isinstance(out, tuple) else (out, 200)
        resp = jsonify(payload)
        resp.status_code = status
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/g/<gid>/media/<token>")
    def api_game_media(gid, token):
        game = _find(gid)
        media = getattr(game.api, "media", None) if game.api else None
        found = media(_ctx(game), token) if media else None
        if not found:
            abort(404)
        data, mime = found
        return Response(data, mimetype=mime, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    # ── Salons ─────────────────────────────────────────────────────────
    @app.get("/api/rooms")
    def api_rooms():
        game = _find(request.args.get("game", ""), "online")
        code = rooms.mgr.room_of(g.user.id)
        snap = rooms.mgr.snapshot(code) if code else None
        return jsonify(rooms=rooms.mgr.list(game.id, can("rooms.moderate")), mine=code if snap and snap["game"] == game.id else None)

    @app.post("/api/rooms")
    @require("rooms.create")
    def api_create():
        data = _body()
        game = _find(data.get("game"), "online")
        if not isinstance(data.get("private", False), bool):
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
        _find(snap["game"], "online")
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
                _find(snap["game"], "online")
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
        if "solo" not in game.modes or not game.scores or game.server_scores:
            return jsonify(error="bad_request"), 400
        key, now = (g.user.id, gid), time.time()
        if now - _last_score.get(key, 0) < 2:
            return jsonify(error="busy"), 429
        _last_score[key] = now
        best = store.submit(gid, g.user.id, g.user.pseudo, g.user.is_guest, _body().get("score"), game.max_score)
        if best is None:
            return jsonify(error="bad_request"), 400
        return jsonify(ok=True, best=best)

    @app.get("/api/scores/<gid>")
    def api_scores(gid):
        """Classement actuel (relu par la fiche du jeu à chaque retour, jamais mis en cache)."""
        game = _find(gid)
        rows = store.top(game.id) if game.scores else []
        resp = jsonify(rows=[{"uid": r["uid"], "pseudo": r["pseudo"], "guest": bool(r.get("guest")), "score": r["score"]} for r in rows])
        resp.headers["Cache-Control"] = "no-store"
        return resp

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
        published, access = data.get("published"), data.get("access")
        if published is not None and not isinstance(published, bool):
            return jsonify(error="bad_request"), 400
        try:
            catalog.update(gid, access, published)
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
