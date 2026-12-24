# coding: utf-8
"""Convertisseur de fichiers : images (Pillow), audio et vidéo (ffmpeg), documents (LibreOffice)."""
import json
import os
import sys

from flask import g, jsonify, render_template, request, send_file

from core import config, i18n

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)
from conv_lib import jobs as cj  # noqa: E402


def register(app, svc):
    queue = cj.Jobs(os.path.join(config.DATA_DIR, "convertisseur"))
    app.config["MAX_CONTENT_LENGTH"] = svc.max_body_mb * 1024 * 1024

    @app.errorhandler(cj.ConvError)
    def _fail(e):
        return jsonify(error=e.code), e.status

    def member():
        if g.user.is_guest:
            raise cj.ConvError("forbidden", 403)

    @app.get("/")
    def index():
        member()
        data = {"s": i18n.section("convertisseur.js", g.lang), "in": {e: f for e, (f, _) in cj.INPUTS.items()},
                "out": cj.OUTPUTS, "office": bool(cj.office()), "max": cj.MAX_FILE}
        return render_template("index.html", data=json.dumps(data, ensure_ascii=False))

    @app.get("/api/state")
    def state():
        member()
        return jsonify(used=queue.used(g.user.id), limit=cj.LIMITS.get(g.user.role, 0), jobs=queue.listing(g.user.id))

    @app.post("/api/convert")
    def convert():
        member()
        upload = request.files.get("file")
        if not upload:
            raise cj.ConvError("bad_type")
        queue.submit(g.user, upload, request.form.get("target", ""), request.form.get("quality", "medium"))
        return jsonify(ok=True)

    @app.post("/api/cancel/<jid>")
    def cancel(jid):
        member()
        queue.cancel(g.user.id, jid)
        return jsonify(ok=True)

    @app.get("/download/<jid>")
    def download(jid):
        member()
        job = queue.get(g.user.id, jid)
        if job["status"] != "done":
            raise cj.ConvError("not_found", 404)
        return send_file(job["out"], as_attachment=True, download_name=job["name"])
