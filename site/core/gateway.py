# coding: utf-8
"""Porte d'entrée : /_pa/enter?code=...&go=/service/chemin
Échange le code à usage unique (donné par la coque PythonAnywhere) contre une session, puis redirige
vers /s/<session>/<service>/..."""
import hmac
import logging
import re
import secrets

from flask import Flask, Blueprint, abort, g, jsonify, redirect, render_template, request

from . import config, control, i18n, pa, registry, sessions, termtickets, themes, web

log = logging.getLogger("gateway")
_SCRIPT_RE = re.compile(r"^/s/([A-Za-z0-9_-]{20,64})/([a-z0-9][a-z0-9_-]{0,31})$")
_ALL = ["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"]

_GO_RE = re.compile(r"^/([a-z0-9][a-z0-9_-]{0,31})/[A-Za-z0-9_\-./~%+:,@=&?]*$")

# Les templates du cœur (bare.html, enter_failed.html...) sont partagés avec les services.
_gw_bp = Blueprint("gateway_core", __name__, template_folder="templates")


def safe_go(go):
    m = _GO_RE.match(go or "")
    if m and ".." not in go and registry.get(m.group(1)):
        return go
    return f"/{config.DEFAULT_SERVICE}/"


def create_app():
    app = Flask("gateway", root_path=config.PKG, static_folder=None, template_folder="templates")
    app.register_blueprint(_gw_bp)

    @app.before_request
    def _before():
        g.nonce = secrets.token_urlsafe(12)
        g.lang = i18n.pick(None, request.headers.get("Accept-Language"))
        g.theme = themes.default()
        g.svc = None

    @app.context_processor
    def _context():
        return web.base_context()

    @app.after_request
    def _after(resp):
        return web.security_headers(resp)

    @app.get("/_pa/enter")
    def enter():
        try:
            res = pa.exchange(request.args.get("code", "")[:200])
        except pa.PAError:
            return render_template("enter_failed.html", unavailable=True), 503
        if not res:
            return render_template("enter_failed.html", unavailable=False), 401
        token, user = res
        sid = sessions.create(token, user)
        return redirect(f"/s/{sid}{safe_go(request.args.get('go'))}")

    @app.get("/_pa/health")
    def health():
        resp = jsonify(ok=True, sessions=sessions.count())
        origin = config.pa_origin()
        if origin:
            # La page de vérification de PythonAnywhere lit cette réponse depuis le navigateur du visiteur.
            # Une page d'erreur de cloudflare n'a pas cet en-tête : le navigateur la refuse, le test échoue.
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
        return resp

    # ── Page de secours : nginx / le proxy envoient ici les requêtes d'un service arrêté ou planté ──
    def _wants_json():
        return request.headers.get("X-Requested-With") == "fetch" or "application/json" in request.headers.get("Accept", "")

    @app.route("/", defaults={"rest": ""}, methods=_ALL)
    @app.route("/<path:rest>", methods=_ALL)
    def down(rest):
        m = _SCRIPT_RE.match(request.headers.get("X-Script-Name", ""))
        sid = request.headers.get("X-Sid", "")
        if request.headers.get("X-Rescue") != "1" or not m or m.group(1) != sid:
            abort(404)
        svc, session = registry.get(m.group(2)), sessions.get(sid)
        if not svc:
            abort(404)
        if not session:
            if _wants_json():
                return jsonify(error="session"), 401
            return render_template("expired.html", terms=False), 401
        user = session.user
        if not svc.can_open(user):
            abort(403)
        unit = control.get(svc.id)
        status = unit.status if unit else "stopped"
        if _wants_json():
            return jsonify(error="unavailable", status=status), 503
        nav = []
        for s in registry.visible_for(user):
            u = control.get(s.id)
            nav.append({"id": s.id, "icon": s.icon, "name": s.name(g.lang), "url": f"/s/{sid}/{s.id}/", "active": s.id == svc.id,
                        "state": u.state_fast if u else "running"})
        return render_template("rescue.html", svc_id=svc.id, svc_name=svc.name(g.lang), status=status, sid=sid,
                               csrf=web.csrf_token(sid), nav=nav, home_id=config.DEFAULT_SERVICE, home_url=f"/s/{sid}/{config.DEFAULT_SERVICE}/",
                               home_down=svc.id == config.DEFAULT_SERVICE,
                               can_restart=bool(svc.rescue) and user.at_least(svc.rescue)), 503

    @app.post("/_pa/rescue/restart")
    def rescue_restart():
        data = request.get_json(silent=True) or {}
        sid = str(data.get("sid", ""))
        if not sessions.SID_RE.match(sid) or not hmac.compare_digest(
                request.headers.get("X-CSRF-Token", "").encode(), web.csrf_token(sid).encode()):
            return jsonify(error="csrf"), 400
        session, svc = sessions.get(sid), registry.get(str(data.get("service", "")))
        unit = control.get(svc.id) if svc else None
        if not session or not svc or not unit:
            return jsonify(error="not_found"), 404
        if not svc.rescue or not session.user.at_least(svc.rescue):
            return jsonify(error="forbidden"), 403
        log.warning("Redémarrage de secours de « %s » demandé par %s", svc.id, session.user.pseudo)
        try:
            unit.restart()
        except OSError:
            return jsonify(error="start_failed"), 500
        return jsonify(ok=True)

    # ── Terminal : vérification d'un ticket par le programme du terminal (system/term_bridge.py) ──
    _PROXY_HEADERS = ("X-Forwarded-For", "X-Real-IP", "Cf-Connecting-Ip", "X-Sid")

    @app.post("/_pa/term/verify")
    def term_verify():
        # Réservé aux appels directs depuis cette machine : tout ce qui vient de nginx ou du tunnel porte
        # ces en-têtes et est refusé (un ticket n'a de toute façon aucune valeur sans être présenté ici par le terminal).
        if request.remote_addr not in ("127.0.0.1", "::1") or any(request.headers.get(h) for h in _PROXY_HEADERS):
            abort(404)
        data = request.get_json(silent=True) or {}
        who = termtickets.consume(data.get("ticket"), str(data.get("role", "")))
        if not who:
            return jsonify(error="invalid"), 403
        return jsonify(who)

    return app
