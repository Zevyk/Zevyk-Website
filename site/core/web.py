# coding: utf-8
"""Fabrique des applications Flask : chaque service reçoit la même base (session, droits, thème,
langue, sidebar, sécurité). Un service n'écrit que ses propres routes dans register(app, svc)."""
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import replace
from functools import wraps

from flask import (Blueprint, Flask, abort, current_app, g, jsonify, redirect, render_template, request)
from markupsafe import Markup

from . import config, control, fxprefs, i18n, icons, pa, registry, sessions, themes

_PREFIX_RE = re.compile(r"^/s/[A-Za-z0-9_-]{20,64}/[a-z0-9][a-z0-9_-]{0,31}$")
_NEXT_RE = re.compile(r"^[A-Za-z0-9_\-./~%+:,@=&?]*$")
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
_HOST_RE = re.compile(r"^[a-z0-9.-]{1,253}(:[0-9]{1,5})?$")

core_bp = Blueprint("core", __name__, url_prefix="/_core", template_folder="templates")


class PrefixMiddleware:
    """nginx retire /s/<session>/<service> de l'URL et le transmet dans X-Script-Name :
    Flask génère alors tous ses liens avec le bon préfixe (url_for, redirect...)."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        if environ.get("REMOTE_ADDR") in ("127.0.0.1", "::1"):
            prefix = environ.get("HTTP_X_SCRIPT_NAME", "")
            if _PREFIX_RE.match(prefix):
                environ["SCRIPT_NAME"] = prefix
        return self.wsgi_app(environ, start_response)


# ── Sécurité commune ────────────────────────────────────────────────────

def csrf_token(sid=None):
    sid = sid if sid is not None else g.get("sid", "")
    return hmac.new(config.LOCAL_SECRET.encode(), f"csrf|{sid}".encode(), hashlib.sha256).hexdigest()


def csrf_ok():
    sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token", "")
    return hmac.compare_digest(sent.encode(), csrf_token().encode())


def security_headers(resp):
    origin = config.pa_origin() or "'none'"
    nonce = g.get("nonce") or ""
    connect = "'self'"
    svc = g.get("svc")
    if svc is not None and (svc.ws_port or svc.ws_routes) and _HOST_RE.match(request.host or ""):
        connect += f" {'ws' if request.headers.get('X-Channel') == 'lan' else 'wss'}://{request.host}"          # certains navigateurs ne comptent pas les WebSockets dans 'self'
    # xterm.js (terminal du moniteur) injecte des <style> sans nonce : ce service-là déclare style_inline.
    style = "'self' 'unsafe-inline'" if svc is not None and svc.style_inline else f"'self' 'nonce-{nonce}'"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; "
        f"style-src {style}; img-src 'self' data:; connect-src {connect}; "
        f"frame-ancestors {origin}; base-uri 'none'; form-action 'self'; object-src 'none'")
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if "Cache-Control" not in resp.headers:          # une route peut fixer la sienne (photos de profil)
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ── Contexte des templates ──────────────────────────────────────────────

def base_context():
    lang = g.get("lang") or config.DEFAULT_LANG
    svc = g.get("svc")
    theme = g.get("theme") or {}
    fx_mode = _fx_mode(g.get("user"))
    return {
        "t": lambda key, **kw: i18n.t(key, lang, **kw),
        "lang": lang,
        "languages": i18n.available(),
        "site_name": config.SITE_NAME,
        "rescue": bool(getattr(g.get("session"), "channel", None)),
        "pa_url": config.PA_URL,
        "pa_origin": config.pa_origin(),
        "nonce": g.get("nonce", ""),
        "theme_css": themes.css(g.get("theme")),
        "fx_mode": fx_mode,                                   # auto | on | off (réglage du compte)
        "theme_fx": "" if fx_mode == "off" else theme.get("background", ""),
        "theme_fx_image": theme.get("background_image", ""),
        "core_asset": lambda name: f"/_assets/core/{name}",
        "icon": icons.ui,                                     # {{ icon('menu') }} : SVG commun en ligne
        "plain": icons.plain,                                 # texte de langue sans le symbole qui le précède
        "asset": lambda name, service=None: f"/_assets/{service or (svc.id if svc else 'core')}/{name}",
    }


def service_state(service_id):
    """running | stopped | crashed : pour griser les services arrêtés dans le menu et sur l'accueil."""
    unit = control.get(service_id)
    return unit.state_fast if unit else "running"


def _is_guest(user):
    return user is None or user.is_guest or user.role == "guest"


def _sees_all_themes(user):
    """vip, modérateur, admin et owner voient tous les thèmes, même hors saison."""
    return not _is_guest(user) and user.at_least("vip")


def _fx_mode(user):
    """Animations de fond du compte : auto | on | off. Le réglage vit sur le compte PythonAnywhere (invités compris).
    Compte jamais réglé là-bas : on reprend l'ancien réglage local (data/fx_prefs.json), sinon auto."""
    if user is None:
        return "auto"
    if user.fx in fxprefs.MODES:
        return user.fx
    return "auto" if _is_guest(user) else fxprefs.get(user.id)


def _has_fx(theme):
    return bool(theme and (theme.get("background") or theme.get("background_image")))


def _theme_for(user):
    """Thème appliqué : les invités ont toujours le thème par défaut (ou celui de l'événement en cours)."""
    if _is_guest(user):
        return themes.default()
    return themes.resolve(user.theme, all_seasons=_sees_all_themes(user))


@core_bp.app_context_processor
def _context():
    ctx = base_context()
    user = g.get("user")
    if user is None:
        return ctx
    svc, sid, lang = g.svc, g.sid, ctx["lang"]
    current = _theme_for(user)
    choices = [] if _is_guest(user) else themes.selectable(all_seasons=_sees_all_themes(user))
    ctx.update({
        "user": user,
        "svc": svc,
        "nav_services": registry.visible_for(user),
        "service_url": lambda service_id, path="/": f"/s/{sid}/{service_id}{path}",
        "csrf_token": csrf_token,
        "fmt_dt": lambda ts: time.strftime("%d/%m/%Y %H:%M" if lang == "fr" else "%Y-%m-%d %H:%M", time.localtime(ts)),
        "csrf_input": lambda: Markup(f'<input type="hidden" name="_csrf" value="{csrf_token()}">'),
        "current_path": request.script_root + request.path,
        "theme_choices": choices,
        "fx_available": any(_has_fx(th) for th in choices) or _has_fx(current),   # un invité : selon le thème appliqué
        "theme_current": current["id"] if current else "",
        "can": can,
        "service_state": service_state,
        "default_service": config.DEFAULT_SERVICE,
        "role_name": i18n.t("roles." + user.role, lang),
    })
    return ctx


def can(perm):
    """Vrai si l'utilisateur courant a le droit nommé (défini dans `perms` du service ; admin par défaut)."""
    role = g.svc.perms.get(perm, "admin")
    return bool(g.get("user")) and g.user.at_least(role)


def require(perm):
    """Décorateur : réserve une route à un droit nommé."""
    def deco(view):
        @wraps(view)
        def wrapped(*a, **kw):
            if not can(perm):
                abort(403)
            return view(*a, **kw)
        return wrapped
    return deco


# ── Contrôle d'accès avant chaque requête ───────────────────────────────

def _wants_json():
    return request.headers.get("X-Requested-With") == "fetch" or "application/json" in request.headers.get("Accept", "")


def _expired(terms=False):
    if _wants_json():
        return jsonify(error="session"), 401
    return render_template("expired.html", terms=terms), 401


@core_bp.before_app_request
def _before():
    g.svc = current_app.config["SVC"]
    g.nonce = secrets.token_urlsafe(12)
    g.sid = request.headers.get("X-Sid", "")
    g.session = sessions.get(g.sid)
    # une session de secours ne change pas de porte : un identifiant vu sur le réseau local ne vaut rien sur internet
    channel = getattr(g.session, "channel", None)
    if channel and request.headers.get("X-Channel", channel) != channel:
        g.session = None
    g.user = g.session.user if g.session else None
    g.lang = i18n.pick(g.user.lang if g.user else None, request.headers.get("Accept-Language"))
    g.theme = _theme_for(g.user)
    if not g.user:
        return _expired()
    if request.method not in _SAFE_METHODS and not csrf_ok():
        abort(400)
    if g.user.banned:
        if not g.svc.allow_banned and request.endpoint != "core.logout":       # un banni peut toujours se déconnecter
            if _wants_json():
                return jsonify(error="banned"), 403
            return render_template("banned.html", support=registry.get("support")), 403
    elif not g.user.terms_ok:
        return _expired(terms=True)
    if not g.svc.can_open(g.user):
        abort(403)
    return None


@core_bp.after_app_request
def _after(resp):
    return security_headers(resp)


def _error(code):
    def handler(_e):
        if _wants_json():
            return jsonify(error=f"http_{code}"), code
        return render_template("error.html", code=code), code
    return handler


# ── Routes communes à tous les services ─────────────────────────────────

def _safe_next(nxt):
    prefix = request.script_root + "/"
    if nxt and nxt.startswith(prefix) and _NEXT_RE.match(nxt):
        return nxt
    return prefix


@core_bp.post("/prefs")
def prefs():
    """Thème, langue et animations de fond : enregistrés sur le compte (PythonAnywhere), donc conservés d'une session à l'autre."""
    data = {}
    if "theme" in request.form and not _is_guest(g.user):      # un invité ne choisit pas son thème
        theme = request.form["theme"]
        if theme == "":
            data["theme"] = None                  # revenir au thème par défaut
        elif themes.exists(theme, all_seasons=_sees_all_themes(g.user)):
            data["theme"] = theme
    if request.form.get("fx") in fxprefs.MODES:                 # animations de fond : auto | on | off (invités compris)
        data["fx"] = request.form["fx"]
    if "lang" in request.form and i18n.is_valid(request.form.get("lang")):
        data["lang"] = request.form["lang"]
    ok = True
    if data and getattr(g.session, "channel", None):                # accès de secours : réglages gardés pour cette session seulement
        g.session.user = replace(g.session.user, **data)
    elif data:
        try:
            sessions.update_user(g.sid, pa.set_prefs(g.session.token, **data))
        except pa.PAError:
            ok = False
    if _wants_json():
        return jsonify(ok=ok), (200 if ok else 502)
    return redirect(_safe_next(request.form.get("next")))


@core_bp.post("/logout")
def logout():
    if g.session.user.is_guest:      # un invité n'est pas connecté : rien à fermer
        return jsonify(ok=True)
    pa.logout(g.session.token)
    sessions.drop(g.sid)
    return jsonify(ok=True)


# ── Fabrique ────────────────────────────────────────────────────────────

def create_app(svc):
    app = Flask(f"service_{svc.id}", root_path=svc.path, static_folder=None, template_folder="templates")
    app.config.update(SVC=svc, JSON_AS_ASCII=False, MAX_CONTENT_LENGTH=2 * 1024 * 1024)
    app.wsgi_app = PrefixMiddleware(app.wsgi_app)
    app.register_blueprint(core_bp)
    for code in (400, 403, 404, 405, 413, 500):
        app.register_error_handler(code, _error(code))
    svc.module.register(app, svc)
    return app
