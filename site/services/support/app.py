# coding: utf-8
"""Assistance : demandes de l'utilisateur, conversation avec l'équipe, prise en charge par un seul modérateur, notes internes.

Catégories : account et unban (admins seulement), report (avec le pseudo concerné), bug, suggestion, other.

Qui voit quoi :
  guest        une page qui l'invite à créer un compte
  user, vip    ses propres demandes et leur conversation (jamais les notes internes)
  banned       uniquement sa demande de déban (une seule à la fois) ; le cœur renvoie les bannis ici (allow_banned)
  moderator    toutes les demandes, lisibles ; il prend une demande pour y répondre (un seul responsable à la fois),
               peut la céder, la résoudre, et écrire des notes internes partout
  admin        comme un modérateur, plus : les catégories « account » et « unban » (seuls admins), reprendre une demande
               prise par un autre, refuser, lever un bannissement (via l'API admin de PythonAnywhere)

Règles : on ne traite jamais sa propre demande (sauf admin) ; les notes ne sont jamais envoyées à l'auteur de la demande ;
chaque message garde le pseudo et le statut de son auteur au moment où il l'a écrit.
Les écrans se mettent à jour par interrogation régulière (comme le moniteur), pas de connexion permanente."""
import json
import logging
import os
import sys
import time
from functools import wraps
from urllib.parse import urlencode

from flask import g, jsonify, render_template, request

from core import config, i18n, mailer, pa

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from support_lib import store as ss  # noqa: E402

log = logging.getLogger("support")

_JS = ("new", "new_title", "category", "subject", "subject_ph", "message", "message_ph", "send", "empty_list", "select_hint",
       "taken_by", "not_taken", "mine", "readonly", "admin_only", "decision_admin", "take", "takeover", "release_btn",
       "resolve_btn", "refuse_btn", "unban_btn", "confirm_unban", "confirm_refuse", "transfer_title", "to_queue", "transfer_ok",
       "no_staff", "note_label", "note_ph", "note_add", "reply_ph", "hint_take", "hint_locked", "hint_admin", "hint_resolved",
       "hint_resolved_staff", "back", "search", "cancel", "created", "sent", "note_saved", "from", "just_now", "own_note_hint",
       "target", "target_ph", "about", "sending", "delete_btn", "confirm_delete", "deleted", "close_btn", "confirm_close", "close_sent",
       "decline_close_btn", "restore_btn", "destroy_btn", "confirm_destroy", "bulk_selected", "bulk_delete", "bulk_restore",
       "bulk_destroy", "bulk_confirm_delete", "bulk_confirm_destroy", "bulk_done", "purge_before", "purge_after", "purge_btn",
       "purge_confirm", "close_flag", "hint_close_asked", "hint_archived", "archived_tag", "select_row", "select_all")
_CATS = ss.CATEGORIES + ss.LEGACY_CATEGORIES
_STATUS = ("open", "progress", "resolved", "refused")
_FILTERS = ("all", "open", "mine", "resolved", "admin", "archived")
_EVENTS = ("take", "takeover", "release", "transfer", "resolve", "refuse", "unban", "reopen", "close_request", "close_declined", "archive", "restore")
_ERR = ("generic", "guest", "forbidden", "not_found", "empty", "too_long", "bad_category", "too_many", "too_fast", "taken",
        "not_allowed", "bad_target", "pa_unavailable", "limit_messages", "bad_request", "self_report", "staff_cannot")
RATE_MAX, RATE_WINDOW = 12, 60
_hits = {}
_staff_seen = {}


def _strings(lang):
    t = lambda key: i18n.t("support.js." + key, lang)          # noqa: E731
    out = {k: t(k) for k in _JS}
    out["cat"] = {k: t("cat." + k) for k in _CATS}
    out["status"] = {k: t("status." + k) for k in _STATUS}
    out["filter"] = {k: t("filter." + k) for k in _FILTERS}
    out["ev"] = {k: t("ev." + k) for k in _EVENTS}
    out["err"] = {k: t("err." + k) for k in _ERR}
    out["roles"] = {r: i18n.t("roles." + r, lang) for r in ("guest", "user", "vip", "moderator", "admin", "owner", "banned")}
    return out


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ss.SupportError("bad_request")


def member(view):
    """Réservé aux comptes (un invité n'a pas accès, sauf s'il est banni : il doit pouvoir contester)."""
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user.is_guest and not g.user.banned:
            raise ss.SupportError("guest", 403)
        return view(*a, **kw)
    return wrapped


def visible(user, t):
    """Un signalement de messagerie : son auteur, le propriétaire, et les admins qui ne sont pas concernés."""
    if not t["scope"] or t["owner"] == user.id or user.at_least("owner"):
        return True
    return t["scope"] == "admin" and user.at_least("admin") and ",%d," % user.id not in t["people"]


def abilities(user, t):
    """Ce que `user` peut faire sur la demande `t`. Sert à la fois à l'écran et au contrôle côté serveur."""
    owner = t["owner"] == user.id
    admin = user.at_least("admin")
    staff = user.at_least("moderator") and (admin or not owner)          # un modérateur ne traite pas sa propre demande
    restricted = t["category"] in ss.ADMIN_CATS
    active = t["status"] != "resolved"
    mine = t["assignee"] == user.id
    free = t["status"] == "open" and t["assignee"] is None
    if t["archived"]:                                                      # archivée : lecture seule, l'admin restaure, le propriétaire détruit
        none = dict.fromkeys(("reply", "note", "take", "release", "transfer", "resolve", "refuse", "unban", "delete", "ask_close", "decline_close"), False)
        return none | {"restore": admin, "destroy": user.at_least("owner")}
    return {
        "delete": bool(admin or (owner and ((t["status"] == "open" and t["assignee"] is None) or t["status"] == "resolved"))),
        "ask_close": bool(owner and t["status"] == "progress" and not t["close_req"]),
        "decline_close": bool(staff and active and t["close_req"] and (mine or admin)),
        "restore": False, "destroy": False,
        "reply": owner or (staff and active and (mine or (admin and free))),
        "note": user.at_least("moderator") and not owner,
        "take": bool(staff and active and ((free and (admin or not restricted)) or (admin and t["assignee"] is not None and not mine))),
        "release": bool(staff and t["status"] == "progress" and (mine or admin)),
        "transfer": bool(staff and not t["scope"] and t["status"] == "progress" and (mine or admin)),
        "resolve": bool(staff and active and (mine or admin)),
        "refuse": bool(staff and admin and active),
        "unban": bool(staff and admin and active and t["category"] == "unban"),
    }


def register(app, svc):
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    st = ss.Store(os.path.join(config.DATA_DIR, "support"))

    @app.errorhandler(ss.SupportError)
    def _support_error(e):
        return jsonify(error=e.code), e.status

    def _pa_error(e):
        raise ss.SupportError("pa_unavailable", 502)

    def rate():
        now = time.time()
        hits = [h for h in _hits.get(g.user.id, []) if now - h < RATE_WINDOW]
        if len(hits) >= RATE_MAX:
            raise ss.SupportError("too_fast", 429)
        hits.append(now)
        _hits[g.user.id] = hits

    def seen_staff(c):
        """Retient les modérateurs et admins qui passent par ici : ce sont les cibles possibles d'une cession."""
        u = g.user
        if not u.at_least("moderator"):
            return
        key = (u.pseudo, u.role)
        if _staff_seen.get(u.id, (None, 0))[0] == key and time.time() - _staff_seen[u.id][1] < 600:
            return
        st.see_staff(c, u.id, u.pseudo, u.role)
        _staff_seen[u.id] = (key, time.time())

    def load(c, tid):
        """La demande, si l'utilisateur a le droit de la voir (sinon 404 : on ne révèle pas son existence)."""
        t = st.get(c, tid)
        if not visible(g.user, t):
            raise ss.SupportError("not_found", 404)
        if t["archived"] and not g.user.at_least("admin"):
            raise ss.SupportError("not_found", 404)                    # supprimée pour l'auteur et les modérateurs : seuls les admins la retrouvent
        if t["owner"] != g.user.id and not g.user.at_least("moderator"):
            raise ss.SupportError("not_found", 404)
        if t["owner"] != g.user.id and t["target"] and t["target"].casefold() == g.user.pseudo.casefold() and not g.user.at_least("admin"):
            raise ss.SupportError("not_found", 404)                    # un modérateur signalé ne voit pas le signalement qui le vise
        return t

    def ticket_json(t, full=False):
        d = {"id": t["id"], "subject": t["subject"], "category": t["category"], "status": t["status"], "outcome": t["outcome"],
             "owner": {"id": t["owner"], "pseudo": t["owner_pseudo"]},
             "assignee": {"id": t["assignee"], "pseudo": t["assignee_pseudo"]} if t["assignee"] is not None else None,
             "target": t["target"], "created": t["created"], "updated": t["updated"], "restricted": t["category"] in ss.ADMIN_CATS,
             "archived": bool(t["archived"]), "close_req": bool(t["close_req"]),
             "mine": t["assignee"] == g.user.id, "own": t["owner"] == g.user.id}
        if full:
            d["can"] = abilities(g.user, t)
        return d

    def message_json(m):
        return {"id": m["id"], "author": m["author"], "pseudo": m["pseudo"], "role": m["role"], "kind": m["kind"],
                "body": m["body"], "extra": m["extra"], "created": m["created"], "mine": m["author"] == g.user.id}

    def say(c, t, kind, body, extra=""):
        st.add(c, t["id"], g.user.id, g.user.pseudo, g.user.role, kind, body, extra)

    def must(ok, code="taken", status=409):
        if not ok:
            raise ss.SupportError(code, status)

    # ── Page ────────────────────────────────────────────────────────────
    @app.get("/")
    def index():
        if g.user.is_guest and not g.user.banned:
            return render_template("guest.html")
        if g.user.at_least("moderator"):
            with st.tx() as c:
                seen_staff(c)
        return render_template("index.html", strings=json.dumps(_strings(g.lang), ensure_ascii=False),
                               staff=g.user.at_least("moderator"), admin=g.user.at_least("admin"), owner=g.user.at_least("owner"), banned=g.user.banned)

    # ── Liste et lecture ────────────────────────────────────────────────
    @app.get("/api/tickets")
    @member
    def api_list():
        see_all = g.user.at_least("moderator")
        filt = request.args.get("filter", "all")
        filt = filt if filt in _FILTERS else "all"
        if filt == "archived" and not g.user.at_least("admin"):
            raise ss.SupportError("forbidden", 403)
        with st.tx() as c:
            seen_staff(c)
            rows = st.listing(c, g.user.id, see_all, filt, request.args.get("q", "").strip()[:60],
                           hide=g.user.pseudo if see_all and not g.user.at_least("admin") else None)
        return jsonify(tickets=[ticket_json(t) for t in rows if visible(g.user, t)])

    @app.get("/api/tickets/<int:tid>")
    @member
    def api_get(tid):
        after = max(0, _int(request.args.get("after", 0) or 0))
        with st.tx() as c:
            t = load(c, tid)
            ab = abilities(g.user, t)
            msgs = st.messages(c, tid, after, notes=ab["note"])
        return jsonify(ticket=ticket_json(t, full=True), messages=[message_json(m) for m in msgs])

    @app.get("/api/staff")
    @member
    def api_staff():
        if not g.user.at_least("moderator"):
            raise ss.SupportError("forbidden", 403)
        with st.tx() as c:
            t = load(c, _int(request.args.get("ticket")))
            rows = st.staff(c, g.user.id, admin_only=t["category"] in ss.ADMIN_CATS)
        return jsonify(staff=[{"id": r["user_id"], "pseudo": r["pseudo"], "role": r["role"]} for r in rows])

    # ── Écriture ────────────────────────────────────────────────────────
    @app.post("/api/tickets")
    @member
    def api_create():
        d = _body()
        cat = d.get("category")
        banned = g.user.banned
        if g.user.at_least("moderator"):                               # le staff ne fait pas de demande : il traite celles des autres
            raise ss.SupportError("staff_cannot", 403)
        if cat not in ss.CATEGORIES or (cat == "unban") != banned:     # un banni ne peut écrire que « déban » (et personne d'autre)
            raise ss.SupportError("bad_category")
        target = ss.clean_text(d.get("target"), 40, one_line=True) if cat == "report" else ""
        if target and target.casefold() == g.user.pseudo.casefold():
            raise ss.SupportError("self_report")
        rate()
        body = ss.clean_text(d.get("body"), ss.MAX_BODY)
        subject = ss.clean_text(d.get("subject"), ss.MAX_SUBJECT, one_line=True, required=not banned) if not banned or d.get("subject") else ""
        if not subject:
            subject = i18n.t("support.unban_subject", g.lang)
        with st.tx() as c:
            if st.open_count(c, g.user.id, unban=banned) >= (1 if banned else ss.MAX_OPEN):
                raise ss.SupportError("too_many", 409)
            tid = st.create(c, g.user.id, g.user.pseudo, g.user.role, cat, subject, body, target)
            # adresse de l'auteur, pour les avis par mail : jamais renvoyée par l'API
            c.execute("UPDATE tickets SET mail=?, mail_lang=? WHERE id=?", (g.user.email or "", g.lang, tid))
        mailer.support(g.user.email, g.lang, "received", subject)
        log.info("%s a ouvert la demande n°%d (%s)", g.user.pseudo, tid, cat)
        return jsonify(id=tid)

    @app.post("/api/tickets/<int:tid>/messages")
    @member
    def api_reply(tid):
        rate()
        body = ss.clean_text(_body().get("body"), ss.MAX_BODY)
        with st.tx() as c:
            t = load(c, tid)
            ab = abilities(g.user, t)
            if not ab["reply"]:
                raise ss.SupportError("not_allowed", 403)
            if st.message_count(c, tid) >= ss.MAX_MESSAGES:
                raise ss.SupportError("limit_messages", 409)
            if t["status"] == "resolved":                              # l'auteur répond à une demande résolue : elle se rouvre
                if t["owner"] == g.user.id and st.reopen(c, tid):
                    say(c, t, "event", "reopen")
            elif t["owner"] != g.user.id and t["assignee"] is None:    # un admin répond à une demande libre : il la prend
                must(st.claim(c, tid, g.user.id, g.user.pseudo))
                say(c, t, "event", "take")
            say(c, t, "msg", body)
            # réponse du staff : un avis à l'auteur, au plus un toutes les 10 minutes par demande
            notify = t["owner"] != g.user.id and time.time() - t["mail_at"] > 600
            if notify:
                c.execute("UPDATE tickets SET mail_at=? WHERE id=?", (time.time(), tid))
        if notify:
            mailer.support(t["mail"], t["mail_lang"], "reply", t["subject"])
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/notes")
    @member
    def api_note(tid):
        rate()
        body = ss.clean_text(_body().get("body"), ss.MAX_BODY)
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["note"]:
                raise ss.SupportError("not_allowed", 403)
            if st.message_count(c, tid) >= ss.MAX_MESSAGES:
                raise ss.SupportError("limit_messages", 409)
            say(c, t, "note", body)
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/take")
    @member
    def api_take(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["take"]:
                raise ss.SupportError("not_allowed", 403)
            takeover = t["assignee"] is not None
            must(st.claim(c, tid, g.user.id, g.user.pseudo, force=takeover))
            say(c, t, "event", "takeover" if takeover else "take")
        if takeover:
            log.warning("%s (admin) a repris la demande n°%d à %s", g.user.pseudo, tid, t["assignee_pseudo"])
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/release")
    @member
    def api_release(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["release"]:
                raise ss.SupportError("not_allowed", 403)
            must(st.release(c, tid, g.user.id, g.user.at_least("admin")))
            say(c, t, "event", "release")
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/transfer")
    @member
    def api_transfer(tid):
        to = _int(_body().get("to"))
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["transfer"]:
                raise ss.SupportError("not_allowed", 403)
            target = next((r for r in st.staff(c, g.user.id, admin_only=t["category"] in ss.ADMIN_CATS) if r["user_id"] == to), None)
            if target is None:
                raise ss.SupportError("bad_target")
            try:                                                       # le rôle est revérifié auprès de PythonAnywhere
                data = pa.admin(g.session.token, "GET", "/users?" + urlencode({"q": target["pseudo"], "limit": 20}))
            except pa.PAError as e:
                return _pa_error(e)
            fresh = next((u for u in data.get("users", []) if u["id"] == to), None)
            role_ok = ("admin",) if t["category"] in ss.ADMIN_CATS else ("moderator", "admin")
            if not fresh or fresh.get("banned") or fresh.get("base_role") not in role_ok:
                raise ss.SupportError("bad_target")
            must(st.transfer(c, tid, to, fresh["pseudo"], g.user.id, g.user.at_least("admin")))
            say(c, t, "event", "transfer", fresh["pseudo"])
        return jsonify(ok=True)

    def _finish(tid, outcome, action):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)[action]:
                raise ss.SupportError("not_allowed", 403)
            if t["assignee"] is None:                                  # un admin clôt une demande libre : il la prend d'abord
                must(st.claim(c, tid, g.user.id, g.user.pseudo))
            must(st.resolve(c, tid, outcome, g.user.id, g.user.at_least("admin")))
            say(c, t, "event", "refuse" if outcome == "refused" else "resolve")
        if t["owner"] != g.user.id:
            mailer.support(t["mail"], t["mail_lang"], "closed", t["subject"])
        return t

    @app.post("/api/tickets/<int:tid>/resolve")
    @member
    def api_resolve(tid):
        _finish(tid, "resolved", "resolve")
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/refuse")
    @member
    def api_refuse(tid):
        t = _finish(tid, "refused", "refuse")
        log.warning("%s a refusé la demande n°%d (%s)", g.user.pseudo, tid, t["category"])
        return jsonify(ok=True)

    # ── Suppression (archivage), fermeture, archives ────────────────────
    @app.post("/api/tickets/<int:tid>/delete")
    @member
    def api_delete(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["delete"]:
                raise ss.SupportError("not_allowed", 403)
            st.archive(c, [tid])
        log.info("%s a supprimé (archivé) la demande n°%d", g.user.pseudo, tid)
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/restore")
    @member
    def api_restore(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["restore"]:
                raise ss.SupportError("not_allowed", 403)
            st.restore(c, [tid])
            say(c, t, "event", "restore")
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/destroy")
    @member
    def api_destroy(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["destroy"]:
                raise ss.SupportError("not_allowed", 403)
            st.destroy(c, [tid])
        log.warning("%s (propriétaire) a détruit définitivement la demande n°%d", g.user.pseudo, tid)
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/ask-close")
    @member
    def api_ask_close(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["ask_close"]:
                raise ss.SupportError("not_allowed", 403)
            must(st.ask_close(c, tid))
            say(c, t, "event", "close_request")
        return jsonify(ok=True)

    @app.post("/api/tickets/<int:tid>/decline-close")
    @member
    def api_decline_close(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["decline_close"]:
                raise ss.SupportError("not_allowed", 403)
            must(st.decline_close(c, tid))
            say(c, t, "event", "close_declined")
        return jsonify(ok=True)

    @app.post("/api/tickets/bulk")
    @member
    def api_bulk():
        d = _body()
        action, ids = d.get("action"), d.get("ids")
        if action not in ("delete", "restore", "destroy") or not isinstance(ids, list) or not ids or len(ids) > 200:
            raise ss.SupportError("bad_request")
        ids = [_int(i) for i in ids]
        if not g.user.at_least("owner" if action == "destroy" else "admin"):
            raise ss.SupportError("forbidden", 403)
        with st.tx() as c:
            marks = ",".join("?" * len(ids))
            hidden = {r["id"] for r in c.execute("SELECT * FROM tickets WHERE id IN (%s)" % marks, ids) if not visible(g.user, r)}
            ids = [i for i in ids if i not in hidden]
            n = {"delete": st.archive, "restore": st.restore, "destroy": st.destroy}[action](c, ids)
        log.warning("%s : %s sur %d demande(s)", g.user.pseudo, action, n)
        return jsonify(ok=True, n=n)

    @app.post("/api/tickets/archive-old")
    @member
    def api_archive_old():
        if not g.user.at_least("admin"):
            raise ss.SupportError("forbidden", 403)
        days = max(1, min(3650, _int(_body().get("days"))))
        with st.tx() as c:
            n = st.archive_old(c, days)
        log.warning("%s a archivé %d demande(s) résolue(s) de plus de %d jour(s)", g.user.pseudo, n, days)
        return jsonify(ok=True, n=n)

    @app.post("/api/tickets/<int:tid>/unban")
    @member
    def api_unban(tid):
        with st.tx() as c:
            t = load(c, tid)
            if not abilities(g.user, t)["unban"]:
                raise ss.SupportError("not_allowed", 403)
            if t["assignee"] not in (None, g.user.id):
                raise ss.SupportError("taken", 409)                    # prends-la d'abord (reprise explicite)
            try:
                pa.admin(g.session.token, "POST", f"/users/{t['owner']}/unban")
            except pa.PAError as e:
                if e.status == 403:                                    # ex. : un admin ne lève pas le bannissement d'un modérateur
                    raise ss.SupportError("forbidden", 403)
                return _pa_error(e)
            if t["assignee"] is None:
                st.claim(c, tid, g.user.id, g.user.pseudo)
            say(c, t, "event", "unban")
            st.resolve(c, tid, "resolved", g.user.id, True)
            say(c, t, "event", "resolve")
        log.warning("%s a levé le bannissement du compte n°%d (demande n°%d)", g.user.pseudo, t["owner"], tid)
        return jsonify(ok=True)
