# coding: utf-8
"""Pages HTML : connexion, inscription, compte, conditions, et la coque qui affiche ton serveur."""
import re
import time
from functools import wraps
from urllib.parse import quote, urlencode

from flask import (current_app, Blueprint, Response, abort, flash, g, jsonify, redirect, render_template, request,
                   session, url_for)

from . import accounts, config, i18n, security
from .accounts import AccountError

bp = Blueprint("web", __name__)

# Pages accessibles malgré un ban ou des conditions non acceptées
_ALWAYS = {"static", "web.service_worker", "web.manifest", "web.offline",
           "web.robots", "web.google_file", "web.indexnow_key", "web.sitemap"}
_WHEN_BANNED = _ALWAYS | {"web.banned", "web.logout", "web.terms", "web.session_open"}   # session_open ne laisse passer que /support/ (voir plus bas)
_WHEN_TERMS_PENDING = _ALWAYS | {"web.terms", "web.terms_accept", "web.logout"}


# ── Session et contexte ─────────────────────────────────────────────────

def login_session(row):
    lang = session.get("lang")
    session.clear()
    session["uid"] = row["id"]
    session["sv"] = row["session_version"]
    if lang:
        session["lang"] = lang
    session.permanent = True
    security.csrf_token()


def _current_user():
    uid = session.get("uid")
    row = accounts.get_user(uid) if uid else None
    if row and row["session_version"] == session.get("sv"):
        accounts.touch(row)
        return row
    if uid:
        session.pop("uid", None)
    return None


@bp.before_app_request
def _before():
    if request.blueprint == "api":
        return None
    g.user = _current_user()
    wanted = request.args.get("lang")
    if wanted and i18n.is_valid(wanted):
        session["lang"] = wanted
        if g.user:
            accounts.set_lang(g.user["id"], wanted)
    g.lang = i18n.pick(g.user["lang"] if g.user else None, session.get("lang"),
                       request.headers.get("Accept-Language"))
    accounts.maybe_purge()
    if request.method == "POST" and not security.csrf_ok():
        abort(400)
    if g.user and request.endpoint:
        if g.user["banned"] and request.endpoint not in _WHEN_BANNED and not _support_page():
            return redirect(url_for("web.banned"))
        if g.user["terms_version"] != config.TERMS_VERSION and not g.user["banned"] \
                and request.endpoint not in _WHEN_TERMS_PENDING:
            return redirect(url_for("web.terms_accept", go=_requested_go()))
    return None


def _support_page():
    """Un banni garde accès à l'assistance (/support/…) pour contester ou demander son déban."""
    return request.endpoint == "web.deep" and (request.view_args or {}).get("rest", "").split("/", 1)[0] == "support"


@bp.app_context_processor
def _context():
    return {
        "t": lambda key, **kw: i18n.t(key, g.get("lang"), **kw),
        "lang": g.get("lang", config.DEFAULT_LANG),
        "languages": i18n.available(),
        "site_name": config.SITE_NAME,
        "support_email": config.SUPPORT_EMAIL,
        "terms_version": config.TERMS_VERSION,
        "csrf_token": security.csrf_token,
        "me": g.get("user"),
    }


@bp.after_app_request
def _headers(resp):
    if request.blueprint == "api":
        resp.headers["Cache-Control"] = "no-store"
        return resp
    frame = g.get("frame_origin") or "'none'"
    connect = "'self'" + (f" {g.frame_origin}" if g.get("frame_origin") else "")
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        f"connect-src {connect}; frame-src {frame}; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    if request.endpoint != "static":
        resp.headers["Cache-Control"] = "no-store"
    return resp


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.user:
            return redirect(url_for("web.login", go=security.safe_path(request.args.get("go")) or None))
        return view(*a, **kw)
    return wrapped


def _err(e):
    flash(i18n.t(e.key, g.lang, **e.params), "error")


def _ok(key):
    flash(i18n.t(key, g.lang), "ok")


def _home(go=None):
    """Où envoyer l'utilisateur après connexion : directement sur la page demandée (une seule redirection)."""
    go = security.safe_path(go)
    if go and _is_deep(go.lstrip("/").split("?", 1)[0]):
        return go
    return url_for("web.shell", go=go) if go else url_for("web.shell")


# ── Connexion / déconnexion ─────────────────────────────────────────────

@bp.route("/login", methods=["GET", "POST"])
def login():
    go = security.safe_path(request.values.get("go"))
    if g.user and g.user["role"] != "guest" and request.method == "GET":
        return redirect(_home(go))
    if request.method == "POST":
        try:
            row = accounts.authenticate(request.form.get("email"), request.form.get("password"),
                                        security.client_ip())
        except AccountError as e:
            _err(e)
        else:
            login_session(row)
            return redirect(_home(go))
    return render_template("login.html", go=go)


@bp.post("/logout")
def logout():
    # Un invité n'est techniquement pas connecté : rien à fermer (sauf s'il est banni).
    if g.user and g.user["role"] == "guest" and not g.user["banned"]:
        return jsonify(ok=True) if request.headers.get("X-CSRF-Token") else redirect(url_for("web.shell"))
    lang = session.get("lang")
    session.clear()
    if lang:
        session["lang"] = lang
    if request.headers.get("X-CSRF-Token"):
        return jsonify(ok=True)
    # La page d'accueil rouvre toute seule une session invité.
    return redirect(url_for("web.shell"))


# ── Inscription (ou conversion d'un invité) ─────────────────────────────

@bp.route("/register", methods=["GET", "POST"])
def register():
    guest_uid = g.user["id"] if g.user and g.user["role"] == "guest" else None
    if g.user and not guest_uid:
        return redirect(_home())
    if request.args.get("restart"):
        session.pop("pending", None)
        return redirect(url_for("web.register"))
    pending = session.get("pending")
    sent = pending if pending and pending.get("purpose") == "signup" else None
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "send":
                if not request.form.get("terms"):
                    raise AccountError("err.terms_required")
                accounts.start_signup(request.form.get("email"), request.form.get("pseudo"),
                                      request.form.get("password"), g.lang, security.client_ip(), guest_uid)
                session["pending"] = {"purpose": "signup",
                                      "email": accounts.norm_email(request.form.get("email")),
                                      "pseudo": (request.form.get("pseudo") or "").strip()[:40]}
                _ok("msg.code_sent")
                return redirect(url_for("web.register"))
            if action == "resend" and sent:
                accounts.resend_code(sent["email"], "signup", g.lang)
                _ok("msg.code_sent")
                return redirect(url_for("web.register"))
            if action == "create" and sent:
                if not request.form.get("terms"):
                    raise AccountError("err.terms_required")
                row = accounts.finish_signup(sent["email"], request.form.get("code"))
                session.pop("pending", None)
                login_session(row)
                return redirect(_home())
            raise AccountError("err.generic")
        except AccountError as e:
            _err(e)
    return render_template("register.html", guest=bool(guest_uid), form=request.form, sent=sent)


# ── Mot de passe oublié ─────────────────────────────────────────────────

@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        email = accounts.norm_email(request.form.get("email"))
        try:
            accounts.start_reset(email, g.lang, security.client_ip())
        except AccountError as e:
            _err(e)
        else:
            session["pending"] = {"purpose": "reset", "email": email}
            return redirect(url_for("web.reset"))
    return render_template("forgot.html")


@bp.route("/reset", methods=["GET", "POST"])
def reset():
    pending = session.get("pending")
    if not pending or pending.get("purpose") != "reset":
        return redirect(url_for("web.forgot"))
    email = pending["email"]
    if request.method == "POST":
        try:
            if request.form.get("resend"):
                accounts.resend_code(email, "reset", g.lang)
                _ok("msg.code_sent")
            else:
                accounts.finish_reset(email, request.form.get("code"), request.form.get("password"))
                session.pop("pending", None)
                _ok("msg.reset_ok")
                return redirect(url_for("web.login"))
        except AccountError as e:
            _err(e)
    return render_template("reset.html", email=email)


# ── Mon compte ──────────────────────────────────────────────────────────

# Section du compte (menu déroulant) à garder ouverte après chaque action.
_ACCOUNT_SECTIONS = {"lang": "lang", "fx": "fx", "pseudo": "profile", "password": "password", "email": "email", "email_code": "email",
                     "email_cancel": "email", "logout_all": "sessions", "delete": "danger",
                     "profile": "profile", "avatar": "profile", "avatar_remove": "profile"}


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    uid = g.user["id"]
    form = request.form
    pending_email = session.get("pending_email")
    if request.method == "POST":
        action = form.get("action")
        try:
            if action == "pseudo":
                accounts.change_pseudo(uid, form.get("pseudo"))
                _ok("msg.pseudo_changed")
            elif action == "password":
                row = accounts.change_password(uid, form.get("current"), form.get("new"))
                login_session(row)                 # la session actuelle reste valide
                _ok("msg.password_changed")
            elif action == "email":
                accounts.start_email_change(uid, form.get("email"), form.get("password"), g.lang,
                                            security.client_ip())
                session["pending_email"] = accounts.norm_email(form.get("email"))
                pending_email = session["pending_email"]
            elif action == "email_code" and pending_email:
                accounts.finish_email_change(uid, pending_email, form.get("code"))
                session.pop("pending_email", None)
                pending_email = None
                _ok("msg.email_changed")
            elif action == "email_cancel":
                session.pop("pending_email", None)
                pending_email = None
            elif action == "lang":
                if i18n.is_valid(form.get("lang")):
                    accounts.set_lang(uid, form.get("lang"))
                    session["lang"] = form.get("lang")
                    return redirect(url_for("web.account"))
            elif action == "fx":
                if form.get("fx") in accounts.FX_MODES:
                    accounts.set_fx(uid, form.get("fx"))
            elif action == "profile":
                accounts.set_profile(uid, form.get("bio"), form.get("private") != "1")
                _ok("msg.profile_saved")
            elif action == "avatar":
                accounts.set_avatar(uid, form.get("avatar"))
                _ok("msg.avatar_saved")
            elif action == "avatar_remove":
                accounts.clear_avatar(uid)
                _ok("msg.avatar_removed")
            elif action == "logout_all":
                accounts.logout_everywhere(uid)
                login_session(accounts.get_user(uid))
                _ok("msg.sessions_closed")
            elif action == "delete":
                accounts.delete_account(uid, form.get("password"))
                session.clear()
                return redirect(url_for("web.shell"))
        except AccountError as e:
            _err(e)
        return redirect(url_for("web.account", open=_ACCOUNT_SECTIONS.get(action)))
    user = accounts.get_user(uid)
    opened = request.args.get("open")
    return render_template("account.html", user=user, pending_email=pending_email, role_name=_role_name(user),
                           opened="email" if pending_email else (opened if opened in _ACCOUNT_SECTIONS.values() else ""))


@bp.get("/account/avatar")
@login_required
def my_avatar():
    """Ma propre photo (aperçu dans « Mon compte »). Les autres la voient par le serveur maison."""
    data = accounts.avatar_bytes(g.user["id"])
    if data is None:
        abort(404)
    return Response(data, mimetype="image/webp")


def _role_name(user):
    return i18n.t("roles." + ("banned" if user["banned"] else user["role"]), g.lang)


# ── Conditions d'utilisation ────────────────────────────────────────────

@bp.get("/terms")
def terms():
    return render_template("terms.html", version=config.TERMS_VERSION)


@bp.route("/terms/accept", methods=["GET", "POST"])
@login_required
def terms_accept():
    go = security.safe_path(request.values.get("go"))
    if request.method == "POST":
        if request.form.get("terms"):
            accounts.accept_terms(g.user["id"])
            return redirect(_home(go))
        flash(i18n.t("err.terms_required", g.lang), "error")
    return render_template("terms_accept.html", go=go)


# ── Compte banni ────────────────────────────────────────────────────────

@bp.get("/banned")
@login_required
def banned():
    if not g.user["banned"]:
        return redirect(_home())
    code = g.user["ban_reason"]
    reason = i18n.t("banned.reasons." + code, g.lang) if code in accounts.BAN_REASONS else code      # anciens motifs : texte libre
    until = g.user["ban_until"]
    until_text = time.strftime("%d/%m/%Y %H:%M" if g.lang == "fr" else "%Y-%m-%d %H:%M", time.gmtime(until)) + " UTC" if until else ""
    return render_template("banned.html", reason=reason, until=until_text,
                           support_url=config.SUPPORT_URL,
                           support_email=config.SUPPORT_EMAIL)


# ── Coque : vérifie le serveur maison, ouvre la session, puis affiche l'iframe ──

_OFFLINE_WHY = {"check", "limit", "cookies", "offline"}


# Chemins « profonds » : /cloud/dossier?x=1 sur PythonAnywhere ouvre le même chemin dans l'iframe.
# Le premier segment est un service du serveur maison ; ces noms-là restent à la coque.
_DEEP_RESERVED = {"api", "static", "login", "logout", "session", "register", "forgot",
                  "reset", "account", "terms", "banned", "offline", "about"}
_DEEP_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}(/.*)?$")


def _is_deep(path):
    """path : chemin sans « / » initial ni query. Vrai si ça ressemble à /<service>/..."""
    return bool(_DEEP_RE.match(path)) and path.split("/", 1)[0] not in _DEEP_RESERVED


def _deep_go(rest):
    """Chemin à transmettre au serveur maison (« go »), ou None s'il n'est pas valide."""
    if not _is_deep(rest):
        return None
    go = "/" + quote(rest, safe="/~:,@=&+-._")
    if "/" not in rest:
        go += "/"
    qs = request.query_string.decode("utf-8", "ignore")
    if qs:
        go += "?" + qs
    return security.safe_path(go)


def _requested_go():
    if request.endpoint == "web.deep":
        return _deep_go((request.view_args or {}).get("rest", ""))
    return security.safe_path(request.args.get("go")) or None


def _offline_page(why=None):
    why = why if why in _OFFLINE_WHY else ""
    return render_template("offline.html", why=why, notice=accounts.get_notice())


def _render_shell(go):
    st = accounts.server_status()
    if not st["online"]:
        return _offline_page()
    g.frame_origin = st["url"]
    return render_template("shell.html", origin=st["url"], go=go)


@bp.get("/offline")
def offline():
    if request.args.get("app"):   # copie gardée par l'application : ni compte ni motif (il serait vite périmé)
        return render_template("offline.html", why="", notice=None, me=None)
    return _offline_page(request.args.get("why"))


@bp.get("/sw.js")
def service_worker():
    # servi à la racine pour couvrir tout le site
    return current_app.send_static_file("sw.js")


@bp.get("/manifest.webmanifest")
def manifest():
    icon = lambda f, s, p="any": {"src": url_for("static", filename=f), "sizes": s, "type": "image/png", "purpose": p}
    resp = jsonify(id="/", name=config.SITE_NAME, short_name=config.SITE_NAME, start_url="/", scope="/",
                   display="standalone", background_color="#0B0F19", theme_color="#0B0F19",
                   icons=[icon("icon-192.png", "192x192"), icon("icon-512.png", "512x512"),
                          icon("icon-maskable.png", "512x512", "maskable")])
    resp.mimetype = "application/manifest+json"
    return resp


@bp.get("/about")
def about():
    # page publique, lisible même serveur maison éteint (c'est elle qu'on référence)
    return render_template("about.html")


@bp.get("/robots.txt")
def robots():
    url = url_for("web.sitemap", _external=True, _scheme="https")
    return current_app.response_class(f"User-agent: *\nAllow: /\nSitemap: {url}\n", mimetype="text/plain")


@bp.get("/googlecda2c705d099f4f8.html")
def google_file():
    # preuve de propriété pour Google Search Console (à garder en place)
    return "google-site-verification: googlecda2c705d099f4f8.html"


@bp.get("/f1dbf7e1a3d055e9277f3c74af1fc6cb.txt")
def indexnow_key():
    # clé IndexNow (publique) : prouve aux moteurs que le signalement vient de ce site
    return current_app.response_class("f1dbf7e1a3d055e9277f3c74af1fc6cb", mimetype="text/plain")


@bp.get("/sitemap.xml")
def sitemap():
    url = url_for("web.about", _external=True, _scheme="https")
    return current_app.response_class('<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{url}</loc></url></urlset>',
        mimetype="application/xml")


@bp.post("/session")
def session_open():
    """Appelée par la page de vérification, une fois le serveur confirmé : ouvre une session invité si
    le visiteur n'est pas connecté, puis donne l'adresse d'entrée (code à usage unique) de l'iframe."""
    if re.search(r"bot|crawl|spider|slurp|Google-InspectionTool", request.user_agent.string, re.I):
        abort(403)   # les robots ne créent pas de comptes invités
    st = accounts.server_status()
    if not st["online"]:
        return jsonify(error="offline"), 503
    if not g.user:
        if security.too_many(f"guest:{security.client_ip()}", 10, 3600):
            return jsonify(error="limit"), 429
        login_session(accounts.create_guest(g.lang))
        g.user = accounts.get_user(session["uid"])
    go = security.safe_path((request.get_json(silent=True) or {}).get("go")) or "/"
    if g.user["banned"] and go.lstrip("/").split("?", 1)[0].split("/", 1)[0] != "support":
        return jsonify(redirect=url_for("web.banned")), 403
    if g.user["terms_version"] != config.TERMS_VERSION and not g.user["banned"]:
        return jsonify(redirect=url_for("web.terms_accept")), 403
    code = accounts.issue_exchange_code(g.user["id"])
    entry = st["url"] + config.ENTRY_PATH + "?" + urlencode({"code": code, "go": go})
    return jsonify(entry=entry, csrf=security.csrf_token())


@bp.get("/")
def shell():
    go = security.safe_path(request.args.get("go")) or "/"
    if _is_deep(go.lstrip("/").split("?", 1)[0]):
        return redirect(go)          # ancien format /?go=/cloud/ -> adresse propre /cloud/
    return _render_shell(go)


@bp.get("/<path:rest>")
def deep(rest):
    go = _deep_go(rest)
    if not go:
        abort(404)
    return _render_shell(go)


# ── Erreurs ─────────────────────────────────────────────────────────────

def _error_page(code):
    def handler(_e):
        if request.path.startswith("/api/"):
            return jsonify(error=f"http_{code}"), code
        if "lang" not in g:
            g.lang = i18n.pick(None, session.get("lang"), request.headers.get("Accept-Language"))
            g.user = None
        return render_template("error.html", code=code), code
    return handler


@bp.record_once
def _register_errors(state):
    for code in (400, 403, 404, 405, 413, 429, 500):
        state.app.register_error_handler(code, _error_page(code))
