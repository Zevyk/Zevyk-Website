# coding: utf-8
"""Service « traduction » : traduction automatique (admin et owner) et corrections à la main.

  Automatique  admin et owner : choisissent une langue et les dossiers (site/lang, pa/lang) ; seules les clés dont l'anglais a
               changé sont traduites (Lingva, puis MyMemory). Les corrections manuelles ne sont jamais écrasées.
  Manuel       admin et owner : enregistrent tout de suite. Les autres membres ont des drapeaux « traducteur » (une langue, ou
               toutes), avec une date d'expiration facultative : leurs corrections attendent la validation d'un admin.
               On choisit la langue source parmi celles qui sont disponibles (jamais la même que la langue à traduire).
  Langues      créer (brouillon), activer, désactiver (la langue disparaît du site, ses fichiers restent), réactiver.
Les textes du service lui-même sont seulement en anglais (lang/en/traduction.json) : pas de traduction française à ce stade."""
import os
import sys
import time

from flask import g, jsonify, redirect, render_template, request, url_for

from core import i18n, pa
from core.web import require
from urllib.parse import urlencode

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from tr_lib import engine, layers, store  # noqa: E402

JS_KEYS = (
    "generic", "changed_keys", "saved_applied", "saved_proposed", "nothing_to_save", "unsent_staff", "unsent_member", "save", "send_validation",
    "translate_n", "stopped", "up_to_date", "running", "finished", "pa_push_sent", "pa_push_na", "cancelled", "activate", "deactivate",
    "reactivate", "st_live", "st_draft", "st_disabled", "proposals_n", "created", "st_validated", "st_review", "st_pending",
    "st_auto", "st_missing", "st_unsent", "no_rows", "same_lang", "approve", "reject", "approve_all", "current", "proposed",
    "by_user", "stale", "empty", "no_user", "expires_on", "no_expiry", "all_langs", "revoke", "none", "granted", "revoked",
    "pick_user", "err_busy", "err_lang", "err_trees", "err_same_language", "err_placeholders", "err_empty", "err_too_long",
    "err_not_found", "err_past", "err_pa_unavailable", "err_user", "err_forbidden", "err_file", "err_tree", "err_key", "err_not_writable", "read_only",
)


def _staff():
    return g.user.at_least("admin")


def _err(code, status=400, **extra):
    return jsonify(error=code, **extra), status


def _json():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


def _site_langs():
    return layers.languages("site")


def _targets(c):
    """Langues que la personne peut traduire : toutes pour un admin, sinon celles de ses drapeaux actifs (« * » : toutes)."""
    langs = {k for k, v in _site_langs().items() if k != "en" and v["status"] != "disabled"}
    if _staff():
        return langs
    flags = {f["lang"] for f in store.active_flags(c, g.user.id)}
    return langs if "*" in flags else langs & flags


def _sources():
    return {k for k, v in _site_langs().items() if v["status"] != "disabled"}


def _apply(tree, lang, file, changes):
    """Écrit des corrections manuelles : changes = {clé: (texte, empreinte de l'anglais)}."""
    data, st_all = layers.flat(tree, lang, file, True), layers.state(tree, lang, True)
    st = st_all.setdefault(file, {})
    for key, (text, hh) in changes.items():
        data[key], st[key] = text, hh
    try:
        layers.ensure_meta(tree, lang)
        layers.save_flat(tree, lang, file, True, data)
        layers.save_state(tree, lang, True, st_all)
    except OSError:
        raise store.TrError("not_writable", 409)
    i18n.reset()
    if tree == "pa":
        layers.request_pa_push()


def _check_where(c, tree, file, target):
    if tree not in layers.trees():
        raise store.TrError("tree")
    if file not in layers.files(tree):
        raise store.TrError("file")
    if target not in _targets(c):
        raise store.TrError("forbidden", 403)


def _parse_day(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        ts = time.mktime(time.strptime(raw, "%Y-%m-%d")) + 86399        # valable jusqu'à la fin de ce jour
    except ValueError:
        raise store.TrError("past")
    if ts <= time.time():
        raise store.TrError("past")
    return ts


def register(app, svc):
    def page(name):
        with store.tx() as c:
            n = store.pending_count(c) if _staff() else 0
        msgs = {k: i18n.t("traduction.js." + k, g.lang) for k in JS_KEYS}
        return render_template(name + ".html", page=name, staff=_staff(), review_count=n, msgs=msgs)

    @app.errorhandler(store.TrError)
    def _tr_error(e):
        return _err(e.code, e.status)

    # ── pages ──────────────────────────────────────────────────────────
    @app.get("/")
    def index():
        return redirect(url_for("auto_page" if _staff() else "manual_page"))

    @app.get("/auto")
    @require("translate.auto")
    def auto_page():
        return page("auto")

    @app.get("/manual")
    def manual_page():
        return page("manual")

    @app.get("/review")
    @require("translate.review")
    def review_page():
        return page("review")

    @app.get("/flags")
    @require("translate.flags")
    def flags_page():
        return page("flags")

    @app.get("/me")
    def me_page():
        return page("me")

    # ── automatique et langues ─────────────────────────────────────────
    @app.get("/api/overview")
    @require("translate.auto")
    def api_overview():
        with store.tx() as c:
            props = store.pending(c)
        per = {}
        for p in props:
            per[p["lang"]] = per.get(p["lang"], 0) + 1
        out = []
        for code, m in _site_langs().items():
            todo = engine.counts(code) if code != "en" and m["status"] != "disabled" else {}
            out.append({"code": code, "name": m["name"], "status": m["status"], "pending": todo, "proposals": per.get(code, 0)})
        return jsonify(languages=out, trees=layers.trees(), job=engine.status(), writable={t: engine.writable(t) for t in layers.trees()})

    @app.get("/api/auto/status")
    @require("translate.auto")
    def api_auto_status():
        return jsonify(engine.status())

    @app.post("/api/auto/start")
    @require("translate.auto")
    def api_auto_start():
        d = _json()
        try:
            engine.start(str(d.get("lang", "")), [str(t) for t in (d.get("trees") or [])])
        except engine.Busy:
            return _err("busy", 409)
        except engine.NotWritable as e:
            return _err("not_writable", 409, key=e.tree + "/lang")
        except ValueError as e:
            return _err(str(e))
        return jsonify(ok=True)

    @app.post("/api/auto/cancel")
    @require("translate.auto")
    def api_auto_cancel():
        engine.cancel()
        return jsonify(ok=True)

    @app.post("/api/lang")
    @require("translate.langs")
    def api_lang_create():
        d = _json()
        try:
            layers.create_language(str(d.get("code", "")).strip().lower(), str(d.get("name", "")))
        except ValueError:
            return _err("lang")
        i18n.reset()
        return jsonify(ok=True)

    @app.post("/api/lang/<code>/status")
    @require("translate.langs")
    def api_lang_status(code):
        status = _json().get("status")
        try:
            layers.reactivate(code) if status == "reactivate" else layers.set_status(code, status)
        except ValueError:
            return _err("lang")
        i18n.reset()
        return jsonify(ok=True)

    # ── éditeur manuel ─────────────────────────────────────────────────
    @app.get("/api/editor/meta")
    def api_editor_meta():
        with store.tx() as c:
            targets = _targets(c)
        langs = _site_langs()
        pick = lambda codes: [{"code": k, "name": langs[k]["name"], "status": langs[k]["status"]} for k in sorted(codes)]   # noqa: E731
        return jsonify(targets=pick(targets), sources=pick(_sources()), trees=layers.trees(),
                       files={t: layers.files(t) for t in layers.trees()}, staff=_staff())

    @app.get("/api/editor")
    def api_editor():
        a = request.args
        tree, file, target, source, flt = a.get("tree", ""), a.get("file", ""), a.get("target", ""), a.get("source", ""), a.get("filter", "all")
        with store.tx() as c:
            _check_where(c, tree, file, target)
            if source not in _sources():
                return _err("lang")
            if source == target:
                return _err("same_language")
            props = {p["key"]: p for p in store.pending(c, target, tree, file)}
        en = layers.source_flat(tree, file)
        src_text = en if source == "en" else {**en, **layers.flat(tree, source, file, False), **layers.flat(tree, source, file, True)}
        auto, man = layers.flat(tree, target, file, False), layers.flat(tree, target, file, True)
        man_state = layers.state(tree, target, True).get(file, {})
        rows = []
        for key, en_text in en.items():
            hh, prop = layers.h(en_text), props.get(key)
            if prop:
                state = "pending"
            elif key in man:
                state = "validated" if man_state.get(key) == hh else "review"
            else:
                state = "auto" if key in auto else "missing"
            if flt != "all" and flt != state:
                continue
            mine = prop if prop and prop["user_id"] == g.user.id else None
            rows.append({"key": key, "source": src_text.get(key) or en_text, "state": state,
                         "text": mine["text"] if mine else (man.get(key) or auto.get(key) or "")})
        return jsonify(rows=rows[:2000], total=len(rows))

    @app.post("/api/editor/save")
    def api_editor_save():
        d = _json()
        tree, file, target = str(d.get("tree", "")), str(d.get("file", "")), str(d.get("target", ""))
        items = d.get("items")
        if not isinstance(items, list) or not items or len(items) > 200:
            return _err("empty")
        with store.tx() as c:
            _check_where(c, tree, file, target)
        en = layers.source_flat(tree, file)
        clean = {}
        for it in items:
            key, text = (it.get("key"), it.get("text")) if isinstance(it, dict) else (None, None)
            if key not in en:
                return _err("key")
            text = (text or "").strip() if isinstance(text, str) else ""
            if not text:
                return _err("empty", key=key)
            if len(text) > store.MAX_TEXT:
                return _err("too_long", key=key)
            if layers.placeholders(text) != layers.placeholders(en[key]):
                return _err("placeholders", key=key)
            clean[key] = text
        if _staff():
            _apply(tree, target, file, {k: (t, layers.h(en[k])) for k, t in clean.items()})
            return jsonify(applied=len(clean))
        old = {**layers.flat(tree, target, file, False), **layers.flat(tree, target, file, True)}
        with store.tx() as c:
            for k, t in clean.items():
                store.propose(c, tree, target, file, k, t, old.get(k, ""), layers.h(en[k]), g.user.id, g.user.pseudo)
        return jsonify(proposed=len(clean))

    # ── validation ─────────────────────────────────────────────────────
    @app.get("/api/review")
    @require("translate.review")
    def api_review():
        with store.tx() as c:
            props = store.pending(c)
        langs = _site_langs()
        for p in props:
            en = layers.source_flat(p["tree"], p["file"]).get(p["key"], "")
            p["en"], p["stale"] = en, layers.h(en) != p["src_hash"]
            p["lang_name"] = langs.get(p["lang"], {}).get("name", p["lang"])
        return jsonify(proposals=props)

    def _approve(c, props, by):
        groups = {}
        for p in props:
            if p["key"] in layers.source_flat(p["tree"], p["file"]):
                groups.setdefault((p["tree"], p["lang"], p["file"]), {})[p["key"]] = (p["text"], p["src_hash"])
                store.decide(c, p["id"], "approved", by)
            else:
                store.decide(c, p["id"], "rejected", by)               # la clé n'existe plus dans l'anglais
        for (tree, lang, file), changes in groups.items():
            _apply(tree, lang, file, changes)

    @app.post("/api/review/<int:pid>")
    @require("translate.review")
    def api_review_one(pid):
        action = _json().get("action")
        if action not in ("approve", "reject"):
            return _err("lang")
        with store.tx() as c:
            p = store.get_pending(c, pid)
            if action == "approve":
                _approve(c, [p], g.user.pseudo)
            else:
                store.decide(c, pid, "rejected", g.user.pseudo)
        return jsonify(ok=True)

    @app.post("/api/review/all")
    @require("translate.review")
    def api_review_all():
        with store.tx() as c:
            props = store.pending(c)
            _approve(c, props, g.user.pseudo)
        return jsonify(ok=True, n=len(props))

    # ── drapeaux « traducteur » ────────────────────────────────────────
    def _find_user(uid, pseudo):
        try:
            data = pa.admin(g.session.token, "GET", "/users?" + urlencode({"q": pseudo[:60], "limit": 20}))
        except pa.PAError:
            raise store.TrError("pa_unavailable", 502)
        for u in data.get("users", []):
            if u.get("id") == uid and (u.get("base_role") or u.get("role")) != "guest":
                return u
        raise store.TrError("user", 404)

    @app.get("/api/users")
    @require("translate.flags")
    def api_users():
        try:
            data = pa.admin(g.session.token, "GET", "/users?" + urlencode({"q": request.args.get("q", "")[:60], "limit": 20}))
        except pa.PAError:
            return _err("pa_unavailable", 502)
        return jsonify(users=[{"id": u["id"], "pseudo": u["pseudo"]} for u in data.get("users", [])
                              if (u.get("base_role") or u.get("role")) != "guest"])

    @app.get("/api/flags")
    @require("translate.flags")
    def api_flags():
        with store.tx() as c:
            store.purge_expired(c)
            return jsonify(flags=store.active_flags(c), langs=[{"code": k, "name": v["name"]} for k, v in _site_langs().items() if k != "en"])

    @app.post("/api/flags")
    @require("translate.flags")
    def api_flag_grant():
        d = _json()
        lang = str(d.get("lang", ""))
        if lang != "*" and (lang == "en" or lang not in _site_langs()):
            return _err("lang")
        try:
            uid = int(d.get("user_id"))
        except (TypeError, ValueError):
            return _err("user")
        user = _find_user(uid, str(d.get("pseudo", "")))
        expires = _parse_day(d.get("expires"))
        with store.tx() as c:
            store.grant(c, uid, user["pseudo"], lang, expires, g.user.pseudo)
        return jsonify(ok=True)

    @app.post("/api/flags/<int:fid>/revoke")
    def api_flag_revoke(fid):
        with store.tx() as c:
            store.revoke(c, fid, None if _staff() else g.user.id)
        return jsonify(ok=True)

    @app.get("/api/me/flags")
    def api_my_flags():
        langs = _site_langs()
        with store.tx() as c:
            flags = store.active_flags(c, g.user.id)
        for f in flags:
            f["lang_name"] = langs.get(f["lang"], {}).get("name", f["lang"]) if f["lang"] != "*" else ""
        return jsonify(flags=flags)
