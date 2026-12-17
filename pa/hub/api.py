# coding: utf-8
"""API réservée à ton serveur maison. Toutes les routes exigent l'en-tête X-Server-Secret ;
celles qui parlent d'un utilisateur exigent en plus Authorization: Bearer <jeton d'accès>."""
import hmac
from functools import wraps

from flask import Blueprint, Response, g, jsonify, request

from . import accounts, config
from .accounts import AccountError

bp = Blueprint("api", __name__)

_STATUS = {"err.forbidden": 403, "err.not_found": 404}


def _fail(key, status):
    return jsonify(error=key), status


@bp.errorhandler(AccountError)
def _account_error(e):
    return _fail(e.key, _STATUS.get(e.key, 400))


def server_only(view):
    @wraps(view)
    def wrapped(*a, **kw):
        sent = request.headers.get("X-Server-Secret", "")
        if not hmac.compare_digest(sent.encode(), config.SERVER_SECRET.encode()):
            return _fail("unauthorized", 401)
        return view(*a, **kw)
    return wrapped


def user_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        row = accounts.user_for_token(token)
        if not row:
            return _fail("invalid_token", 401)
        g.api_user, g.api_token = row, token
        return view(*a, **kw)
    return wrapped


def _json():
    return request.get_json(silent=True) or {}


# ── Session ─────────────────────────────────────────────────────────────

@bp.post("/exchange")
@server_only
def exchange():
    res = accounts.redeem_exchange_code(str(_json().get("code", "")))
    if not res:
        return _fail("invalid_code", 401)
    token, row = res
    return jsonify(access_token=token, user=accounts.public_user(row))


@bp.get("/me")
@server_only
@user_required
def me():
    return jsonify(user=accounts.public_user(g.api_user))


@bp.post("/me/prefs")
@server_only
@user_required
def prefs():
    data = _json()
    if "theme" in data:
        accounts.set_theme(g.api_user["id"], data["theme"])
    if "lang" in data:
        accounts.set_lang(g.api_user["id"], data["lang"])
    if "fx" in data:
        try:
            accounts.set_fx(g.api_user["id"], data["fx"])
        except accounts.AccountError:
            return _fail("err.generic", 400)
    return jsonify(user=accounts.public_user(accounts.get_user(g.api_user["id"])))


@bp.get("/users/<int:uid>/profile")
@server_only
@user_required
def user_profile(uid):
    """Profil d'un compte, tel que le voit le demandeur : un profil privé ne montre que le pseudo (sauf à lui-même et aux admins)."""
    return jsonify(profile=accounts.profile_for(g.api_user, uid))


@bp.get("/users/<int:uid>/avatar")
@server_only
@user_required
def user_avatar(uid):
    data = accounts.avatar_for(g.api_user, uid)
    if data is None:
        return _fail("err.not_found", 404)
    return Response(data, mimetype="image/webp")


@bp.post("/logout")
@server_only
@user_required
def logout():
    accounts.revoke_token(g.api_token)
    return jsonify(ok=True)


# ── Administration ──────────────────────────────────────────────────────

@bp.get("/admin/users")
@server_only
@user_required
def admin_users():
    if accounts.LEVEL[g.api_user["role"]] < accounts.LEVEL["moderator"] or g.api_user["banned"]:
        return _fail("err.forbidden", 403)
    try:
        limit = int(request.args.get("limit", 50))
    except ValueError:
        limit = 50
    return jsonify(users=accounts.list_users(request.args.get("q", ""), limit,
                                             exclude_guests=request.args.get("exclude_guests") == "1"))


@bp.post("/admin/users/<int:uid>/role")
@server_only
@user_required
def admin_role(uid):
    accounts.set_role(g.api_user, uid, _json().get("role"))
    return jsonify(ok=True)


@bp.post("/admin/users/<int:uid>/ban")
@server_only
@user_required
def admin_ban(uid):
    data = _json()
    accounts.ban(g.api_user, uid, data.get("reason"), str(data.get("comment", "")), data.get("days"))
    return jsonify(ok=True)


@bp.post("/admin/users/<int:uid>/unban")
@server_only
@user_required
def admin_unban(uid):
    accounts.unban(g.api_user, uid)
    return jsonify(ok=True)


@bp.get("/admin/bans")
@server_only
@user_required
def admin_bans():
    def num(name):
        try:
            return float(request.args.get(name)) if request.args.get(name) else None
        except ValueError:
            return None
    a = request.args
    bans, staff = accounts.list_bans(g.api_user, a.get("q", "")[:40], a.get("reason", ""), a.get("kind", ""), a.get("status", ""),
                                     a.get("by", "")[:40], num("since"), num("until"))
    return jsonify(bans=bans, by=staff)


@bp.delete("/admin/users/<int:uid>")
@server_only
@user_required
def admin_delete(uid):
    data = _json()
    accounts.delete_user(g.api_user, uid, bool(data.get("ban_email")), str(data.get("reason", "")))
    return jsonify(ok=True)


@bp.get("/admin/guests")
@server_only
@user_required
def admin_guests():
    return jsonify(accounts.guest_stats(g.api_user, request.args.get("days", "1")))


@bp.post("/admin/guests/purge")
@server_only
@user_required
def admin_guests_purge():
    return jsonify(deleted=accounts.purge_guests(g.api_user, _json().get("days")))


@bp.get("/admin/banned-emails")
@server_only
@user_required
def admin_banned_emails():
    if not accounts.is_admin(g.api_user):
        return _fail("err.forbidden", 403)
    return jsonify(emails=accounts.list_banned_emails())


@bp.delete("/admin/banned-emails")
@server_only
@user_required
def admin_unban_email():
    accounts.unban_email(g.api_user, str(_json().get("email", "")))
    return jsonify(ok=True)


# ── Tunnel ──────────────────────────────────────────────────────────────

@bp.post("/heartbeat")
@server_only
def heartbeat():
    accounts.record_heartbeat(str(_json().get("url", "")))
    return jsonify(ok=True)


@bp.post("/notice")
@server_only
def notice():
    """Motif de l'arrêt affiché aux visiteurs quand le serveur est hors ligne : {"text": "...", "eta": "..."}.
    Un texte vide efface le message."""
    data = _json()
    accounts.set_notice(str(data.get("text", "")), str(data.get("eta", "")))
    return jsonify(ok=True)
