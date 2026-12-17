# coding: utf-8
"""Profil d'un membre : /profil/<id> (pseudo, rôle, mini description, photo) et la photo (/profil/avatar/<id>).

Les profils vivent sur PythonAnywhere avec le compte : ce service ne stocke rien. Il demande le profil à PA avec le jeton
de la personne qui regarde, et c'est PA qui applique la confidentialité :
  profil privé (par défaut)   seuls le titulaire, les admins et le propriétaire le voient ; les autres n'ont que le pseudo
  profil public               visible par tous les membres connectés (les invités n'ont pas accès au service)
Sa propre photo est gardée en mémoire (la version change à chaque nouvelle photo) : la sidebar la demande à chaque page."""
import logging
from collections import OrderedDict

from flask import Response, abort, g, redirect, render_template, request, url_for

from core import pa

log = logging.getLogger("profil")
_own = OrderedDict()                 # (id, version) -> octets WebP : uniquement la photo de la personne connectée
_OWN_MAX = 64


def _remember(key, data):
    _own[key] = data
    _own.move_to_end(key)
    while len(_own) > _OWN_MAX:
        _own.popitem(last=False)


def register(app, svc):
    @app.get("/")
    def mine():
        return redirect(url_for("profile", uid=g.user.id))

    @app.get("/<int:uid>")
    def profile(uid):
        try:
            p = pa.profile(g.session.token, uid)
        except pa.PAError:
            return render_template("profile.html", state="down", p=None), 503
        if p is None:
            return render_template("profile.html", state="missing", p=None), 404
        return render_template("profile.html", state="ok", p=p)

    @app.get("/avatar/<int:uid>")
    def avatar(uid):
        version = request.args.get("v", type=int) or 0
        own = uid == g.user.id and version > 0
        data = _own.get((uid, version)) if own else None
        if data is None:
            try:
                data = pa.avatar(g.session.token, uid)
            except pa.PAError:
                abort(502)
            if data is None:
                abort(404)
            if own:
                _remember((uid, version), data)
        resp = Response(data, mimetype="image/webp")
        resp.headers["Cache-Control"] = "private, max-age=86400" if own else "private, max-age=300"
        return resp
