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

_support = os.path.join(os.path.dirname(_here), "support")
if _support not in sys.path:
    sys.path.append(_support)
from support_lib import store as ss  # noqa: E402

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
    support = ss.Store(os.path.join(config.DATA_DIR, "support"))

    def report(mid, why):
        u = g.user
        if u.at_least("moderator"):                    # comme dans l'assistance : le staff ne fait pas de demande
            raise ms.MsgError("forbidden", 403)
        why = ms.clean(why, ms.MAX_BODY) if str(why or "").strip() else ""
        x = db.excerpt(u, mid)
        t = lambda key: i18n.t("messagerie.js." + key, g.lang)          # noqa: E731
        date = lambda at: time.strftime("%d/%m/%Y %H:%M", time.localtime(at))          # noqa: E731
        room = x["room"] or (t("general") if x["kind"] == "public" else t("k_dm"))
        body = "%s %s (%s, %s) :\n%s" % (t("report_msg"), x["pseudo"], room, date(x["created"]), x["body"])
        if why:
            body += "\n\n" + why
        lines = []
        for n in x["lines"]:
            flags = (" [%s]" % t("deleted") if n["deleted"] else "") + "".join("\n    %s %s" % (t("before"), o) for o in n["old"])
            lines.append("%s%s %s : %s%s" % (">>> " if n["target"] else "", date(n["created"]), n["pseudo"], n["body"], flags))
        with support.tx() as c:
            if support.open_count(c, u.id) >= ss.MAX_OPEN:
                raise ms.MsgError("report_limit", 409)
            tid = support.create(c, u.id, u.pseudo, u.role, "report", "%s %s" % (t("report_subject"), x["pseudo"]), body, x["pseudo"])
            support.restrict(c, tid, x["scope"], x["people"])
            support.add(c, tid, u.id, "Export", "user", "note", "\n".join(lines))     # note : jamais envoyée à l'auteur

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
                room = db.open(g.user, _int(request.args["room"]), _int(request.args.get("after", 0)), request.args.get("staff") == "1")
            except ms.MsgError as e:
                if e.code != "not_found":
                    raise
        return jsonify(rooms=db.rooms(g.user), room=room)

    @app.get("/api/people")
    def people():
        if g.user.is_guest:
            raise ms.MsgError("guest", 403)
        return jsonify(people=db.people(g.user))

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
            db.send(g.user, _int(data.get("room")), data.get("body"), _int(data.get("reply") or 0))
        elif action == "edit":
            db.change(g.user, _int(data.get("id")), str(data.get("body") or ""))
        elif action == "delete":
            db.change(g.user, _int(data.get("id")))
        elif action == "erase":
            db.erase(g.user, _int(data.get("id")))
        elif action == "report":
            report(_int(data.get("id")), data.get("why"))
        elif action == "create":
            rid = db.create_group(g.user, data.get("name"), data.get("public") is True)
        elif action == "join_code":
            rid = db.join_code(g.user, data.get("code"))
        elif action == "direct":
            rid = db.direct(g.user, _int(data.get("id")))
        elif action == "group":
            what, target = str(data.get("what")), data.get("target")
            if what in ("invite", "kick", "promote", "demote"):
                target = _int(target)
            db.group_action(g.user, _int(data.get("room")), what, target)
        else:
            raise ms.MsgError("bad_request")
        return jsonify(ok=True, room=rid)
