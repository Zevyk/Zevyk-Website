# coding: utf-8
"""Messagerie : salon public, groupes publics et privés, conversations à deux. Interrogation régulière, pas de WebSocket.
Un invité lit le salon public sans écrire. Le signalement passe par le service d'assistance."""
import json
import os
import sys
import time

from flask import g, jsonify, render_template, request

from core import config, i18n

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from msg_lib import store as ms  # noqa: E402

RATE_MAX, RATE_WINDOW = 20, 60
_hits = {}


def _int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ms.MsgError("bad_request")
    if not 0 <= number < 2 ** 62:
        raise ms.MsgError("bad_request")
    return number


def _throttle(uid):
    now = time.time()
    recent = [t for t in _hits.get(uid, []) if now - t < RATE_WINDOW]
    if len(recent) >= RATE_MAX:
        raise ms.MsgError("too_fast", 429)
    _hits[uid] = recent + [now]


def register(app, svc):
    db = ms.Store(os.path.join(config.DATA_DIR, "messagerie"))

    @app.errorhandler(ms.MsgError)
    def _fail(e):
        return jsonify(error=e.code), e.status

    @app.get("/")
    def index():
        db.touch(g.user)
        return render_template("index.html", strings=json.dumps(i18n.section("messagerie.js", g.lang), ensure_ascii=False))

    @app.get("/api/state")
    def state():
        room = None
        if request.args.get("room"):
            try:
                room = db.open(g.user, _int(request.args["room"]), _int(request.args.get("after", 0)))
            except ms.MsgError as e:
                if e.code != "not_found":
                    raise
        return jsonify(rooms=db.rooms(g.user), room=room)

    @app.post("/api/<action>")
    def act(action):
        if g.user.is_guest:
            raise ms.MsgError("guest", 403)
        data = request.get_json(silent=True)
        data = data if isinstance(data, dict) else {}
        db.touch(g.user)
        if action != "delete":
            _throttle(g.user.id)
        rid = None
        if action == "send":
            db.send(g.user, _int(data.get("room")), data.get("body"))
        elif action == "edit":
            db.change(g.user, _int(data.get("id")), str(data.get("body") or ""))
        elif action == "delete":
            db.change(g.user, _int(data.get("id")))
        elif action == "create":
            rid = db.create_group(g.user, data.get("name"), data.get("public") is True)
        elif action == "join_code":
            rid = db.join_code(g.user, data.get("code"))
        elif action == "direct":
            rid = db.direct(g.user, data.get("pseudo"))
        elif action == "group":
            what, target = str(data.get("what")), data.get("target")
            if what in ("kick", "promote", "demote"):
                target = _int(target)
            db.group_action(g.user, _int(data.get("room")), what, target)
        else:
            raise ms.MsgError("bad_request")
        return jsonify(ok=True, room=rid)
