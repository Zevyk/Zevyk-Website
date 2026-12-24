# coding: utf-8
"""Moniteur : état du serveur en direct, logs (journal systemd), terminal, comptes, services et fichiers.

Qui voit quoi (rôle minimum, réglable dans service.json > perms) :
  user        vue d'ensemble : CPU, RAM, température, ping, services actifs ou non
  vip         + logs du serveur (journalctl, en direct), filtrables par source et par texte
  moderator   + terminal (vrai shell sous le compte Unix « moderateur »), ses propres lignes de commande, liste des comptes
  admin       + terminal sous le compte Unix « admin » (sudo), toutes les commandes tapées, rôles des comptes,
              onglet Services (arrêt/démarrage, serveur entier, mise à jour de PythonAnywhere), fichiers du site

Les terminaux et le lecteur de journal sont des programmes à part (dossier system/, lancés par systemd sous d'autres
comptes Unix que « site ») : ce service délivre seulement les tickets d'accès et relaie les logs.
Si le moniteur s'arrête ou plante, la passerelle affiche une page de secours (service.json > "rescue") qui permet aux
modérateurs et aux administrateurs de le relancer."""
import json
import logging
import os
import sys
import threading
import time
from urllib.parse import urlencode

from flask import abort, g, jsonify, render_template, request, send_file

from core import netcheck, control, git_push, i18n, pa, registry, termtickets
from core.web import can, require

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from monitor_lib import fs, journal, pa_update, stats  # noqa: E402

log = logging.getLogger("monitor")

ASSIGNABLE_ROLES = ("user", "vip", "moderator", "admin")
_JS = ("start", "stop", "restart", "protected", "cores", "load", "gb", "uptime", "ping_sub", "ping_running", "ping_result",
       "ping_fail", "acc_role", "confirm_stop", "working", "self_restart", "server_restarting", "server_stopping",
       "confirm_restart_server", "confirm_stop_server", "files_root", "edit", "download", "del", "confirm_delete", "saved",
       "uploading", "uploaded", "confirm_zip", "new_prompt", "term_connecting", "term_connected", "term_disconnected",
       "term_elsewhere", "term_denied", "term_busy", "term_unreachable", "term_exited", "term_assets", "term_reattached",
       "logs_unreachable", "readonly", "view", "uploaded_skipped", "guests_count", "guests_unavailable", "confirm_purge_guests",
       "guests_purged", "ban_title", "ban_sub", "ban_btn", "unban_btn", "ban_confirm_unban", "ban_done", "unban_done", "ban_hist_empty", "ban_until", "ban_permanent", "ev_open", "ev_close", "ev_detach", "ev_reattach", "pa_confirm", "pa_requested", "git_confirm", "git_requested", "net_testing", "net_ok", "net_fail", "net_all_ok", "net_no_box", "net_no_internet", "net_no_dns", "net_other")
BAN_REASONS = ("spam", "abuse", "cheating", "content", "fraud", "other")
BAN_DAYS = (0, 1, 7, 30)                   # 0 : définitif
BAN_STATUS = ("active", "lifted", "expired", "deleted")
_STATUS = ("running", "stopped", "crashed")
_PA_STATE = ("unavailable", "idle", "running", "ok", "uptodate", "pending", "error")
_GIT_STATE = ("unavailable", "idle", "running", "ok", "uptodate", "error")
_GIT_CODE = ("git_missing", "unconfigured", "auth", "not_found", "network", "too_big", "rejected", "empty", "interrupted", "other")
_ERR = ("generic", "forbidden", "not_found", "bad_path", "binary", "too_big", "bad_zip", "bad_zip_path", "zip_too_big",
        "bad_name", "protected", "start_failed", "pa_unavailable", "pa_outdated", "bad_request", "read_only", "ignored", "pa_update_unavailable", "pa_update_busy", "already_banned", "not_banned", "git_unavailable", "git_busy")
_FS_STATUS = {"not_found": 404, "too_big": 413, "binary": 415, "read_only": 403, "ignored": 404}
_PA_MISSING = (400, 404, 405, 501)     # PythonAnywhere ne connaît pas encore la route demandée
GUEST_INACTIVE_DAYS = 1          # « inactif » pour le bouton de suppression des comptes invités


def _strings(lang):
    t = lambda key: i18n.t("monitor.js." + key, lang)          # noqa: E731
    out = {k: t(k) for k in _JS}
    out["status"] = {k: t("status." + k) for k in _STATUS}
    out["pa_state"] = {k: t("pa_state." + k) for k in _PA_STATE}
    out["git_state"] = {k: t("git_state." + k) for k in _GIT_STATE}
    out["git_code"] = {k: t("git_code." + k) for k in _GIT_CODE}
    out["err"] = {k: t("err." + k) for k in _ERR}
    out["ban_reason"] = {k: i18n.t("monitor.ban.reason." + k, lang) for k in BAN_REASONS}
    out["ban_status"] = {k: i18n.t("monitor.ban.status." + k, lang) for k in BAN_STATUS}
    out["roles"] = {r: i18n.t("roles." + r, lang) for r in ("guest", "user", "vip", "moderator", "admin", "owner", "banned")}
    return out


def _err(key, status):
    return jsonify(error=key), status


def _int(name, default, lo=0, hi=10 ** 9):
    try:
        return max(lo, min(hi, int(request.args.get(name, default))))
    except ValueError:
        return default


def _unit_name(row, lang):
    if row["id"] == "front":
        return row.get("label") or "nginx"
    if row["id"] in ("gateway", "tunnel"):
        return i18n.t("monitor.infra." + row["id"], lang)
    svc = registry.get(row["id"])
    return svc.name(lang) if svc else row["id"]


def register(app, svc):
    app.config["MAX_CONTENT_LENGTH"] = svc.max_body_mb * 1024 * 1024
    stats.start()

    @app.errorhandler(fs.FsError)
    def _fs_error(e):
        return _err(e.key, _FS_STATUS.get(e.key, 400))

    # ── Page ────────────────────────────────────────────────────────────
    @app.get("/")
    def index():
        f = {"logs": can("logs.server"), "cmdlogs": can("commands.logs"), "terminal": can("terminal.open"),
             "accounts": can("accounts.view"), "accounts_edit": can("accounts.edit"), "accounts_ban": can("accounts.ban"), "guests_purge": can("guests.purge"),
             "services": can("services.manage"), "files": can("files.manage"), "git": can("git.push")}
        f["rescue"] = bool(getattr(g.session, "channel", None))
        if f["rescue"]:                      # comptes et invités vivent sur PythonAnywhere
            f.update(accounts=False, accounts_edit=False, accounts_ban=False, guests_purge=False)
        return render_template("index.html", f=f, flags=json.dumps(f), strings=json.dumps(_strings(g.lang), ensure_ascii=False),
                               xterm=os.path.isfile(os.path.join(_here, "static", "vendor", "xterm.js")))

    # ── Vue d'ensemble ──────────────────────────────────────────────────
    @app.get("/api/ping")
    def api_ping():
        return jsonify(ok=True, t=time.time())

    @app.get("/api/network")
    @require("services.manage")
    def api_network():
        return jsonify(netcheck.run())

    @app.get("/api/stats")
    def api_stats():
        d = stats.latest()
        admin = can("services.manage")
        units = []
        for row in d.get("units", []):
            row = dict(row, name=_unit_name(row, g.lang))
            if not admin:                        # ports, messages d'erreur et boutons : réservés à l'onglet Services
                for key in ("error", "port", "managed", "stoppable", "since"):
                    row.pop(key, None)
            units.append(row)
        d["units"] = units
        return jsonify(d)

    # ── Logs : lus dans le journal systemd par le lecteur (system/log_bridge.py) ──
    def _journal(stream, **extra):
        try:
            return jsonify(journal.fetch(stream, _int("after", 0), _int("limit", 500, 1, 2000),
                                         request.args.get("source", "")[:40], request.args.get("q", "")[:100], **extra))
        except journal.Unavailable:
            return jsonify(entries=[], last=0, sources=[], epoch=0, error="unreachable")

    @app.get("/api/logs")
    @require("logs.server")
    def api_logs():
        return _journal("server")

    @app.get("/api/cmdlogs")
    @require("commands.logs")
    def api_cmdlogs():
        # un modérateur ne voit que ses propres lignes ; l'admin voit celles de tout le monde
        return _journal("cmd", webid=None if g.user.at_least("admin") else g.user.id)

    # ── Terminal : un ticket à usage unique pour le pont WebSocket du rôle (system/term_bridge.py) ──
    @app.post("/api/terminal/ticket")
    @require("terminal.open")
    def api_terminal_ticket():
        role = "admin" if g.user.at_least("admin") else "moderator"
        ticket = termtickets.issue(role, g.user.id, g.user.pseudo)
        return jsonify(ticket=ticket, path="ws/term-admin" if role == "admin" else "ws/term-mod", role=role)

    # ── Comptes (stockés sur PythonAnywhere) ────────────────────────────
    def _pa_error(e):
        if e.status == 0 or e.status >= 500:
            return _err("pa_unavailable", 502)
        return _err({"err.forbidden": "forbidden", "err.not_found": "not_found", "err.already_banned": "already_banned",
                     "err.not_banned": "not_banned"}.get(e.error, "bad_request"), e.status or 400)

    @app.get("/api/accounts")
    @require("accounts.view")
    def api_accounts():
        try:
            data = pa.admin(g.session.token, "GET", "/users?" + urlencode({"q": request.args.get("q", "")[:60], "limit": 200}))
        except pa.PAError as e:
            return _pa_error(e)
        edit = can("accounts.edit")
        ban = can("accounts.ban")
        owner = g.user.at_least("owner")
        users = [{"id": u["id"], "pseudo": u["pseudo"], "email": u.get("email"), "role": u["role"], "base_role": u["base_role"],
                  "banned": u["banned"], "ban_until": u.get("ban_until"), "created_at": u.get("created_at"), "last_seen": u.get("last_seen"),
                  # seul le propriétaire (perm accounts.edit) change les rôles, y compris celui d'un admin ; jamais le sien ni « owner »
                  "editable": edit and u["base_role"] in ASSIGNABLE_ROLES and u["id"] != g.user.id,
                  # même règle que PythonAnywhere (qui la revérifie) : le propriétaire bannit tout le monde, un admin seulement user et vip
                  "can_ban": ban and u["id"] != g.user.id and u["base_role"] not in ("owner", "guest") and (owner or u["base_role"] in ("user", "vip"))}
                 for u in data.get("users", []) if u["base_role"] != "guest"]          # les invités ont leur compteur (/api/guests)
        return jsonify(users=users, roles=ASSIGNABLE_ROLES)

    @app.post("/api/accounts/<int:uid>/ban")
    @require("accounts.ban")
    def api_account_ban(uid):
        d = request.get_json(silent=True) or {}
        reason, comment = str(d.get("reason", "")), str(d.get("comment", "")).strip()[:500]
        try:
            days = int(d.get("days", 0))
        except (TypeError, ValueError):
            return _err("bad_request", 400)
        if reason not in BAN_REASONS or days not in BAN_DAYS:
            return _err("bad_request", 400)
        try:
            pa.admin(g.session.token, "POST", f"/users/{uid}/ban", {"reason": reason, "comment": comment, "days": days})
        except pa.PAError as e:
            return _pa_error(e)
        log.warning("%s a banni le compte n°%d (%s, %s)", g.user.pseudo, uid, reason, f"{days} j" if days else "définitif")
        return jsonify(ok=True)

    @app.post("/api/accounts/<int:uid>/unban")
    @require("accounts.ban")
    def api_account_unban(uid):
        try:
            pa.admin(g.session.token, "POST", f"/users/{uid}/unban", {})
        except pa.PAError as e:
            return _pa_error(e)
        log.warning("%s a levé le bannissement du compte n°%d", g.user.pseudo, uid)
        return jsonify(ok=True)

    def _day_ts(value, end=False):
        """« 2026-12-09 » → début (ou fin) de cette journée, heure du serveur ; rien si la date est invalide."""
        try:
            t = time.mktime(time.strptime(str(value), "%Y-%m-%d"))
        except ValueError:
            return None
        return t + 86399 if end else t

    @app.get("/api/bans")
    @require("accounts.ban")
    def api_bans():
        a = request.args
        params = {"q": a.get("q", "")[:40], "by": a.get("by", "")[:40]}
        if a.get("reason") in BAN_REASONS:
            params["reason"] = a["reason"]
        if a.get("kind") in ("temporary", "permanent"):
            params["kind"] = a["kind"]
        if a.get("status") in BAN_STATUS:
            params["status"] = a["status"]
        since, until = _day_ts(a.get("since")), _day_ts(a.get("until"), end=True)
        if since is not None:
            params["since"] = since
        if until is not None:
            params["until"] = until
        try:
            d = pa.admin(g.session.token, "GET", "/bans?" + urlencode({k: v for k, v in params.items() if v != ""}))
        except pa.PAError as e:
            if e.status in _PA_MISSING:
                return _err("pa_outdated", 501)
            return _pa_error(e)
        return jsonify(bans=d.get("bans", []), by=d.get("by", []))

    @app.get("/api/guests")
    @require("accounts.view")
    def api_guests():
        """Nombre de comptes invités et d'inactifs (aucun e-mail : seulement des chiffres)."""
        try:
            d = pa.admin(g.session.token, "GET", "/guests?" + urlencode({"days": GUEST_INACTIVE_DAYS}))
        except pa.PAError as e:
            if e.status in _PA_MISSING:           # PythonAnywhere n'a pas encore cette fonction
                return jsonify(available=False)
            return _pa_error(e)
        return jsonify(available=True, total=int(d.get("total", 0)), inactive=int(d.get("inactive", 0)), days=GUEST_INACTIVE_DAYS)

    @app.post("/api/guests/purge")
    @require("guests.purge")
    def api_guests_purge():
        try:
            d = pa.admin(g.session.token, "POST", "/guests/purge", {"days": GUEST_INACTIVE_DAYS})
        except pa.PAError as e:
            if e.status in _PA_MISSING:
                return _err("pa_outdated", 501)
            return _pa_error(e)
        deleted = int(d.get("deleted", 0))
        log.warning("%s a supprimé %d compte(s) invité(s) inactif(s) depuis plus de %d jour(s)", g.user.pseudo, deleted, GUEST_INACTIVE_DAYS)
        return jsonify(ok=True, deleted=deleted)

    @app.post("/api/accounts/<int:uid>/role")
    @require("accounts.edit")
    def api_account_role(uid):
        role = str((request.get_json(silent=True) or {}).get("role", ""))
        if role not in ASSIGNABLE_ROLES:
            return _err("bad_request", 400)
        try:
            pa.admin(g.session.token, "POST", f"/users/{uid}/role", {"role": role})
        except pa.PAError as e:
            return _pa_error(e)
        log.warning("%s a donné le rôle « %s » au compte n°%d", g.user.pseudo, role, uid)
        return jsonify(ok=True)

    # ── Services et serveur entier ──────────────────────────────────────
    @app.post("/api/services/<uid>/<action>")
    @require("services.manage")
    def api_service(uid, action):
        unit = control.get(uid)
        if not unit or action not in ("start", "stop", "restart"):
            return _err("not_found", 404)
        if action == "stop" and not unit.stoppable:
            return _err("protected", 400)
        log.warning("%s : %s de « %s »", g.user.pseudo, {"start": "démarrage", "stop": "arrêt", "restart": "redémarrage"}[action], uid)
        if uid == svc.id:                        # le moniteur se coupe lui-même : après avoir répondu
            def later():
                try:
                    getattr(unit, action)()
                except OSError:
                    pass
            threading.Timer(0.6, later).start()
            return jsonify(ok=True, deferred=True)
        try:
            getattr(unit, action)()
        except OSError:
            return _err("start_failed", 500)
        return jsonify(ok=True)

    @app.post("/api/server/<action>")
    @require("services.manage")
    def api_server(action):
        if action not in ("restart", "stop"):
            return _err("not_found", 404)
        log.warning("%s demande %s du serveur entier", g.user.pseudo, "le redémarrage" if action == "restart" else "l'arrêt")
        control.request_exit(action)
        return jsonify(ok=True)

    # ── Mise à jour de PythonAnywhere (le travail est fait par le service root system/pa_push.py) ──
    @app.get("/api/pa/status")
    @require("services.manage")
    def api_pa_status():
        return jsonify(pa_update.status())

    @app.post("/api/pa/update")
    @require("services.manage")
    def api_pa_update():
        try:
            result = pa_update.request()
        except pa_update.Unavailable:
            return _err("pa_update_unavailable", 503)
        if result == "busy":
            return _err("pa_update_busy", 409)
        log.warning("%s demande la mise à jour de PythonAnywhere", g.user.pseudo)
        return jsonify(ok=True)

    # ── Dépôt GitHub : le serveur pousse lui-même (core/git_push.py, réglages dans site/.env) ──
    @app.get("/api/git/status")
    @require("git.push")
    def api_git_status():
        return jsonify(git_push.status())

    @app.post("/api/git/push")
    @require("git.push")
    def api_git_push():
        try:
            result = git_push.request(fs.ROOT)
        except git_push.Unavailable:
            return _err("git_unavailable", 503)
        if result == "busy":
            return _err("git_busy", 409)
        log.warning("%s demande la mise à jour du dépôt GitHub", g.user.pseudo)
        return jsonify(ok=True)

    # ── Fichiers du site ────────────────────────────────────────────────
    @app.get("/api/files")
    @require("files.manage")
    def api_files():
        return jsonify(fs.listdir(request.args.get("path", "")))

    @app.get("/api/file")
    @require("files.manage")
    def api_file_read():
        content, readonly = fs.read_text(request.args.get("path", ""))
        return jsonify(content=content, readonly=readonly)

    @app.put("/api/file")
    @require("files.manage")
    def api_file_write():
        content = (request.get_json(silent=True) or {}).get("content")
        if not isinstance(content, str):
            return _err("bad_request", 400)
        fs.write_text(request.args.get("path", ""), content)
        log.info("%s a modifié le fichier « %s »", g.user.pseudo, request.args.get("path", ""))
        return jsonify(ok=True)

    @app.delete("/api/file")
    @require("files.manage")
    def api_file_delete():
        fs.delete(request.args.get("path", ""))
        log.warning("%s a supprimé « %s »", g.user.pseudo, request.args.get("path", ""))
        return jsonify(ok=True)

    @app.get("/api/download")
    @require("files.manage")
    def api_download():
        full = fs.visible(request.args.get("path", ""))
        if not os.path.isfile(full):
            return _err("not_found", 404)
        return send_file(full, as_attachment=True)

    @app.get("/api/archive")
    @require("files.manage")
    def api_archive():
        archive = fs.make_archive()
        log.info("%s a téléchargé l'archive du site", g.user.pseudo)
        return send_file(archive, as_attachment=True, mimetype="application/zip", download_name=time.strftime("site-%Y%m%d-%H%M.zip"))

    @app.post("/api/upload")
    @require("files.manage")
    def api_upload():
        files = request.files.getlist("file")
        if not files:
            return _err("bad_request", 400)
        if request.form.get("mode") == "zip":
            count, skipped_ignored, skipped_ro = fs.extract_zip(files[0].stream)
            log.warning("%s a déposé un .zip : %d fichier(s) extraits (%d ignorés par .gitignore, %d en lecture seule)",
                        g.user.pseudo, count, skipped_ignored, skipped_ro)
            return jsonify(ok=True, count=count, skipped=skipped_ignored + skipped_ro)
        saved = [fs.save_upload(request.form.get("dir", ""), f.filename, f.stream) for f in files]
        log.info("%s a envoyé %d fichier(s)", g.user.pseudo, len(saved))
        return jsonify(ok=True, count=len(saved), skipped=0, saved=saved)
