# coding: utf-8
"""Cloud : stockage personnel (fichiers, dossiers, corbeille, partages, quotas).

Qui voit quoi :
  guest            une page qui l'invite à créer un compte (le service est gratuit avec un compte)
                   + un champ pour entrer un code de partage et recevoir le fichier (rien d'autre)
  user             son espace, quota de 1 Go par défaut (modifiable par l'admin)
  vip, moderator   son espace, sans limite de taille
  admin            son espace sans limite + onglet Quotas (service.json > perms > quota.edit)

Chaque requête est filtrée par l'identifiant du compte connecté : on ne peut jamais toucher aux fichiers d'un autre.
Partage : un « code » à donner à une personne qui a un compte ; elle le colle dans l'onglet Partages
(le site entier demande une connexion, et les adresses contiennent la session : pas de lien public possible).
Envoi : par morceaux de 1 Mo (le cœur limite une requête, et le tunnel Cloudflare environ 100 Mo), reprise possible."""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import time
import zipfile
from functools import wraps
from urllib.parse import urlencode

from flask import g, jsonify, render_template, request, send_file

from core import config, i18n, pa
from core.web import can, require

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from cloud_lib import store as cs  # noqa: E402

MAX_CHUNK = cs.CHUNK
ZIP_MAX = 2 * cs.GIB
_JS = ("unlimited", "left", "used_of", "used_unl", "role_unl", "root", "results", "empty", "empty_trash", "no_share", "no_results",
       "uploading", "upload_done", "cancelled", "preview", "download", "download_zip", "share", "rename", "move", "trash",
       "restore", "purge", "new_prompt", "rename_prompt", "confirm_purge", "confirm_empty", "copy_code", "copied", "stop_share",
       "share_title", "exp_1", "exp_7", "exp_30", "exp_never", "password_opt", "create_share", "share_code", "share_hint",
       "expires", "never", "yes", "no", "move_here", "move_title", "cancel", "unlock", "password", "saved", "reset",
       "truncated", "close", "custom", "default", "expiry", "shared_info", "folder", "more", "units", "trashed_on", "wrong_pw")
_ERR = ("generic", "guest", "forbidden", "not_found", "bad_name", "exists", "bad_move", "quota", "too_many", "too_big",
        "bad_offset", "incomplete", "bad_request", "pa_unavailable", "zip_too_big", "bad_password", "limit_nodes", "too_many_tries")
_fails = {}


def _strings(lang):
    t = lambda key: i18n.t("cloud.js." + key, lang)          # noqa: E731
    out = {k: t(k) for k in _JS}
    out["err"] = {k: t("err." + k) for k in _ERR}
    out["roles"] = {r: i18n.t("roles." + r, lang) for r in ("user", "vip", "moderator", "admin", "owner")}
    return out


def _int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        if default is None:
            raise cs.CloudError("bad_request")
        return default


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def member(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if g.user.is_guest:
            raise cs.CloudError("guest", 403)
        return view(*a, **kw)
    return wrapped


def _ticket(token, exp):
    return f"{exp}." + hmac.new(config.LOCAL_SECRET.encode(), f"dl|{token}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def _ticket_ok(token, ticket):
    try:
        exp = int(str(ticket).split(".")[0])
    except ValueError:
        return False
    return exp > time.time() and hmac.compare_digest(str(ticket), _ticket(token, exp))


def register(app, svc):
    app.config["MAX_CONTENT_LENGTH"] = MAX_CHUNK + 64 * 1024       # un morceau d'envoi, rien de plus
    st = cs.Store(os.path.join(config.DATA_DIR, "cloud"))

    @app.errorhandler(cs.CloudError)
    def _cloud_error(e):
        return jsonify(error=e.code), e.status

    def uid():
        return g.user.id

    def quota_info(c):
        return {"used": st.used(c, uid()), "quota": st.quota(c, uid(), g.user.base_role)}

    def send_blob(r, inline=False):
        path = st.blob_path(r["owner"], r["blob"])
        if not os.path.isfile(path):
            raise cs.CloudError("not_found", 404)
        mime = cs.INLINE.get(cs.ext_of(r["name"]))
        return send_file(path, mimetype=mime if (inline and mime) else "application/octet-stream",
                         as_attachment=not (inline and mime), download_name=r["name"], conditional=True, max_age=0)

    def send_zip(c, r):
        files = st.tree_files(c, r["owner"], r)
        if sum(f[2] for f in files) > ZIP_MAX:
            raise cs.CloudError("zip_too_big", 413)
        tmp = tempfile.NamedTemporaryFile(dir=st.tmp, suffix=".zip", delete=False)
        tmp.close()
        with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(r["name"] + "/", "")
            for rel, path, _size in files:
                if path is None:
                    z.writestr(rel, "")
                elif os.path.isfile(path):
                    z.write(path, rel)
        resp = send_file(tmp.name, mimetype="application/zip", as_attachment=True, download_name=r["name"] + ".zip", max_age=0)
        resp.call_on_close(lambda: os.path.exists(tmp.name) and os.remove(tmp.name))
        return resp

    # ── Pages ───────────────────────────────────────────────────────────
    @app.get("/")
    def index():
        if g.user.is_guest:
            return render_template("guest.html", strings=json.dumps(_strings(g.lang), ensure_ascii=False))
        return render_template("index.html", strings=json.dumps(_strings(g.lang), ensure_ascii=False), chunk=MAX_CHUNK,
                               quota_edit=can("quota.edit"))

    # ── Fichiers et dossiers ────────────────────────────────────────────
    @app.get("/api/list")
    @member
    def api_list():
        with st.tx() as c:
            data = st.listing(c, uid(), _int(request.args.get("parent"), 0), request.args.get("q", "").strip()[:100])
            data.update(quota_info(c), view=st.get_view(c, uid()))
        return jsonify(data)

    @app.post("/api/folder")
    @member
    def api_folder():
        d = _body()
        with st.tx() as c:
            return jsonify(id=st.mkdir(c, uid(), _int(d.get("parent"), 0), d.get("name")))

    @app.post("/api/rename")
    @member
    def api_rename():
        d = _body()
        with st.tx() as c:
            st.rename(c, uid(), _int(d.get("id")), d.get("name"))
        return jsonify(ok=True)

    @app.post("/api/move")
    @member
    def api_move():
        d = _body()
        with st.tx() as c:
            st.move(c, uid(), _int(d.get("id")), _int(d.get("parent"), 0))
        return jsonify(ok=True)

    @app.post("/api/view")
    @member
    def api_view():
        view = _body().get("view")
        if view not in ("list", "grid"):
            raise cs.CloudError("bad_request")
        with st.tx() as c:
            st.set_view(c, uid(), view)
        return jsonify(ok=True)

    @app.get("/api/file/<int:nid>")
    @member
    def api_file(nid):
        with st.tx() as c:
            r = st.node(c, uid(), nid, False)
        return send_blob(r, request.args.get("inline") == "1")

    @app.get("/api/zip/<int:nid>")
    @member
    def api_zip(nid):
        with st.tx() as c:
            return send_zip(c, st.node(c, uid(), nid, True))

    @app.get("/api/text/<int:nid>")
    @member
    def api_text(nid):
        with st.tx() as c:
            r = st.node(c, uid(), nid, False)
        if cs.ext_of(r["name"]) not in cs.TEXT_EXT:
            raise cs.CloudError("bad_request")
        with open(st.blob_path(uid(), r["blob"]), "rb") as f:
            raw = f.read(200001)
        return jsonify(text=raw[:200000].decode("utf-8", "replace"), truncated=len(raw) > 200000)

    # ── Corbeille ───────────────────────────────────────────────────────
    @app.post("/api/trash")
    @member
    def api_trash():
        with st.tx() as c:
            st.trash(c, uid(), _int(_body().get("id")))
        return jsonify(ok=True)

    @app.get("/api/trash")
    @member
    def api_trash_list():
        with st.tx() as c:
            return jsonify(items=st.trash_list(c, uid()))

    @app.post("/api/restore")
    @member
    def api_restore():
        with st.tx() as c:
            st.restore(c, uid(), _int(_body().get("id")))
        return jsonify(ok=True)

    @app.post("/api/purge")
    @member
    def api_purge():
        with st.tx() as c:
            st.purge(c, uid(), _int(_body().get("id")))
        return jsonify(ok=True)

    @app.post("/api/trash/empty")
    @member
    def api_empty():
        with st.tx() as c:
            st.empty_trash(c, uid())
        return jsonify(ok=True)

    # ── Envoi par morceaux ──────────────────────────────────────────────
    @app.post("/api/upload/start")
    @member
    def api_up_start():
        d = _body()
        with st.tx() as c:
            return jsonify(id=st.upload_start(c, uid(), g.user.base_role, _int(d.get("parent"), 0), d.get("name"), _int(d.get("size"))))

    @app.get("/api/upload/<upload_id>")
    @member
    def api_up_status(upload_id):
        with st.tx() as c:
            return jsonify(received=st.upload_status(c, uid(), upload_id))

    @app.put("/api/upload/<upload_id>/<int:offset>")
    @member
    def api_up_chunk(upload_id, offset):
        data = request.get_data()
        with st.tx() as c:
            st.upload_chunk(c, uid(), upload_id, offset, data)
        return jsonify(ok=True)

    @app.post("/api/upload/<upload_id>/finish")
    @member
    def api_up_finish(upload_id):
        with st.tx() as c:
            return jsonify(id=st.upload_finish(c, uid(), g.user.base_role, upload_id))

    @app.delete("/api/upload/<upload_id>")
    @member
    def api_up_cancel(upload_id):
        with st.tx() as c:
            st.upload_cancel(c, uid(), upload_id)
        return jsonify(ok=True)

    # ── Partages ────────────────────────────────────────────────────────
    @app.get("/api/shares")
    @member
    def api_shares():
        with st.tx() as c:
            return jsonify(items=st.shares_of(c, uid()))

    @app.post("/api/share")
    @member
    def api_share():
        d = _body()
        days = d.get("days")
        with st.tx() as c:
            token = st.share_create(c, uid(), _int(d.get("id")), None if days in (None, "", 0) else _int(days), str(d.get("password") or "")[:100])
        return jsonify(token=token)

    @app.post("/api/share/stop")
    @member
    def api_share_stop():
        with st.tx() as c:
            st.share_stop(c, uid(), str(_body().get("token", "")))
        return jsonify(ok=True)

    @app.get("/api/shared/<token>")
    def api_shared(token):
        with st.tx() as c:
            s, r = st.share_get(c, token)
        return jsonify(name=r["name"], dir=bool(r["is_dir"]), size=r["size"], locked=bool(s["pw"]), expires=s["expires"])

    @app.post("/api/shared/<token>/unlock")
    def api_shared_unlock(token):
        key = str(token)[:40]
        recent = [t for t in _fails.get(key, []) if t > time.time() - 600]
        if recent:
            _fails[key] = recent
        else:
            _fails.pop(key, None)
        if len(recent) >= 20:
            raise cs.CloudError("too_many_tries", 429)
        with st.tx() as c:
            s, _r = st.share_get(c, token)
        if s["pw"] and not cs.check_pw(s["pw"], str(_body().get("password") or "")):
            _fails[key] = recent + [time.time()]
            raise cs.CloudError("bad_password", 403)
        return jsonify(ticket=_ticket(token, int(time.time()) + 300))

    @app.get("/api/shared/<token>/download")
    def api_shared_download(token):
        if not _ticket_ok(token, request.args.get("ticket", "")):
            raise cs.CloudError("forbidden", 403)
        with st.tx() as c:
            _s, r = st.share_get(c, token)
            return send_zip(c, r) if r["is_dir"] else send_blob(r)

    # ── Quotas (admin) ──────────────────────────────────────────────────
    @app.get("/api/quotas")
    @require("quota.edit")
    def api_quotas():
        try:
            data = pa.admin(g.session.token, "GET", "/users?" + urlencode({"q": request.args.get("q", "")[:60], "limit": 100}))
        except pa.PAError as e:
            raise cs.CloudError("pa_unavailable" if e.status in (0,) or e.status >= 500 else "forbidden", e.status or 502)
        with st.tx() as c:
            used, custom = st.usage_map(c)
        users = []
        for u in data.get("users", []):
            role = u.get("base_role") or u.get("role")
            if role == "guest":
                continue
            unl = role in cs.UNLIMITED_ROLES
            users.append({"id": u["id"], "pseudo": u["pseudo"], "role": role, "used": used.get(u["id"], 0), "unlimited": unl,
                          "quota": None if unl else custom.get(u["id"], cs.DEFAULT_QUOTA), "custom": u["id"] in custom})
        return jsonify(users=users, default=cs.DEFAULT_QUOTA)

    @app.post("/api/quotas/<int:user_id>")
    @require("quota.edit")
    def api_quota_set(user_id):
        gb = _body().get("gb")
        with st.tx() as c:
            if gb is None:
                st.set_quota(c, user_id, None)
            else:
                try:
                    value = int(round(float(gb) * cs.GIB))
                except (TypeError, ValueError):
                    raise cs.CloudError("bad_request")
                if not 0 <= value <= 100000 * cs.GIB:
                    raise cs.CloudError("bad_request")
                st.set_quota(c, user_id, value)
        return jsonify(ok=True)
