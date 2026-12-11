# coding: utf-8
"""YouTube : télécharge une vidéo (MP4) ou son audio (MP3), avec métadonnées facultatives.

Qui voit quoi :
  guest                  une page qui l'invite à créer un compte
  user, vip, moderator   le téléchargeur ; limites par jour : 5, 10, 10 (réglables)
  admin                  idem (15 par jour) + page Administration : limites par rôle, mise à jour de yt-dlp

Règles : un téléchargement raté ne compte pas dans la limite ; un fichier prêt reste 1 h ; chacun ne voit que ses fichiers.
Les téléchargements terminés (avec leur taille) et les erreurs (avec le motif) vont dans les logs du serveur, donc dans le moniteur
(filtre « youtube »). L'écran se met à jour par interrogation régulière, comme le moniteur."""
import json
import logging
import os
import sys
import time
from functools import wraps

from flask import abort, g, jsonify, render_template, request, send_file

from core import config, i18n

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from youtube_lib import manager as mg  # noqa: E402
from youtube_lib import ytdl  # noqa: E402

log = logging.getLogger("youtube")

_JS = ("sub", "quota_title", "quota_reset", "link", "link_ph", "format", "mp4", "mp3", "q_video", "q_audio", "kbps",
       "download", "advanced", "m_title", "m_title_ph", "m_artist", "m_artist_ph", "m_album", "m_year", "m_genre",
       "m_cover", "starting", "queued", "eta", "cancel", "get_file", "avail", "failed", "cancelled", "expired",
       "admin_btn", "a_title", "a_sub", "a_limits", "r_user", "r_vip", "r_moderator", "r_admin", "save", "saved",
       "a_maint", "a_version", "a_update", "updating", "updated", "back", "not_installed")
_ERR = ("generic", "guest", "forbidden", "bad_url", "bad_format", "limit", "too_fast", "not_found", "bad_request", "busy")
_REASONS = tuple(mg.REASON_FR)
RATE_MAX, RATE_WINDOW = 10, 60
_hits = {}


def _strings(lang):
    t = lambda key: i18n.t("youtube.js." + key, lang)          # noqa: E731
    out = {k: t(k) for k in _JS}
    out["err"] = {k: t("err." + k) for k in _ERR}
    out["reason"] = {k: t("reason." + k) for k in _REASONS}
    return out


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def member(view):
    """Réservé aux comptes. L'invité voit seulement la page d'invitation."""
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user.is_guest:
            raise mg.YtError("guest", 403)
        if mg_limit(g.user.role) <= 0:
            raise mg.YtError("forbidden", 403)
        return view(*a, **kw)
    return wrapped


def admin_only(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user.is_guest or not g.user.at_least("admin"):
            raise mg.YtError("forbidden", 403)
        return view(*a, **kw)
    return wrapped


mg_limit = lambda role: 0                                      # remplacé dans register()  # noqa: E731


def register(app, svc):
    global mg_limit
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    mgr = mg.Manager(os.path.join(config.DATA_DIR, "youtube"), log)
    mg_limit = mgr.limit_for

    @app.errorhandler(mg.YtError)
    def _yt_error(e):
        return jsonify(error=e.code), e.status

    def rate():
        now = time.time()
        hits = [h for h in _hits.get(g.user.id, []) if now - h < RATE_WINDOW]
        if len(hits) >= RATE_MAX:
            raise mg.YtError("too_fast", 429)
        hits.append(now)
        _hits[g.user.id] = hits

    # ── Pages ───────────────────────────────────────────────────────────
    @app.get("/")
    def index():
        if g.user.is_guest:
            return render_template("guest.html")
        if mgr.limit_for(g.user.role) <= 0:
            abort(403)
        cfg = {"formats": mg.FORMATS, "default": mg.DEFAULT_QUALITY}
        return render_template("index.html", strings=json.dumps(_strings(g.lang), ensure_ascii=False),
                               cfg=json.dumps(cfg), admin=g.user.at_least("admin"))

    @app.get("/admin")
    def admin_page():
        if g.user.is_guest or not g.user.at_least("admin"):
            abort(403)
        return render_template("admin.html", strings=json.dumps(_strings(g.lang), ensure_ascii=False),
                               limits=mgr.limits)

    # ── Téléchargements ─────────────────────────────────────────────────
    @app.get("/api/state")
    @member
    def api_state():
        return jsonify(mgr.state(g.user.id, g.user.role))

    @app.post("/api/jobs")
    @member
    def api_create():
        rate()
        return jsonify(mgr.create(g.user.id, g.user.pseudo, g.user.role, _body())), 202

    @app.post("/api/jobs/<jid>/cancel")
    @member
    def api_cancel(jid):
        mgr.cancel(g.user.id, jid)
        return jsonify(ok=True)

    @app.get("/api/jobs/<jid>/file")
    @member
    def api_file(jid):
        path, name = mgr.file_for(g.user.id, jid)
        return send_file(path, as_attachment=True, download_name=name)

    # ── Administration ──────────────────────────────────────────────────
    @app.get("/api/admin/info")
    @admin_only
    def api_admin_info():
        return jsonify(ytdlp=ytdl.ytdlp_version(), limits=mgr.limits)

    @app.post("/api/admin/limits")
    @admin_only
    def api_admin_limits():
        new = mgr.set_limits(_body())
        log.info("%s a modifié les limites par jour : %s", g.user.pseudo, new)
        return jsonify(ok=True, limits=new)

    @app.post("/api/admin/update-ytdlp")
    @admin_only
    def api_admin_update():
        if mgr.busy():
            raise mg.YtError("busy", 409)
        ok, tail = ytdl.update_ytdlp()
        log.log(logging.INFO if ok else logging.WARNING, "%s a lancé la mise à jour de yt-dlp : %s (%s) %s",
                g.user.pseudo, "ok" if ok else "échec", ytdl.ytdlp_version(), "" if ok else tail)
        return jsonify(ok=ok, version=ytdl.ytdlp_version(), detail="" if ok else tail), (200 if ok else 500)
