# coding: utf-8
"""Proxy de secours en Python, pour tester sans nginx. Mêmes règles de routage que core/nginx.py.
(Pas de WebSocket et pas de streaming : nginx reste recommandé en production.)"""
import http.client
import mimetypes
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from . import config, registry

_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
        "transfer-encoding", "upgrade", "content-length", "host"}
_UNSET = object()
_SID = r"[A-Za-z0-9_-]{20,64}"
_ROOT = re.compile(rf"^/s/({_SID})/?$")
_ROUTE = re.compile(rf"^/s/({_SID})/([a-z0-9][a-z0-9_-]*)(/.*)?$")
_ASSET = re.compile(r"^/_assets/([a-z0-9_-]+)/(.+)$")
_THEME_IMG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}[.](?:png|jpe?g|webp|svg)$")     # data/themes : images seulement


def _asset_path(name, rel):
    if name == "themes":
        base = os.path.join(config.DATA_DIR, "themes") if _THEME_IMG.match(rel) else None
    else:
        base = os.path.join(config.PKG, "static") if name == "core" else \
            (registry.get(name).assets_dir if registry.get(name) else None)
    if not base:
        return None
    full = os.path.realpath(os.path.join(base, rel))
    return full if full.startswith(os.path.realpath(base) + os.sep) and os.path.isfile(full) else None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "hub"

    def log_message(self, *args):
        pass

    def _send(self, status, body=b"", headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _redirect(self, location):
        self._send(302, b"", [("Location", location)])

    def _proxy(self, port, path, extra, rescue=None, body=_UNSET):
        if body is _UNSET:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in _HOP
                   and k.lower() not in ("x-sid", "x-script-name", "x-rescue")}
        headers["Host"] = self.headers.get("Host", "localhost")
        headers["X-Real-IP"] = self.client_address[0]
        headers["X-Forwarded-Proto"] = "https"
        headers.update(extra)
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=300)
            conn.request(self.command, path, body, headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError:
            if rescue:
                return self._proxy(config.GATEWAY_PORT, rescue[0], dict(rescue[1], **{"X-Rescue": "1"}), body=body)
            return self._send(502, b"Bad gateway")
        finally:
            try:
                conn.close()
            except Exception:
                pass
        out = [(k, v) for k, v in resp.getheaders() if k.lower() not in _HOP]
        self._send(resp.status, data, out)

    def _route(self):
        parts = urlsplit(self.path)
        path, query = parts.path, ("?" + parts.query if parts.query else "")
        m = _ASSET.match(path)
        if m:
            f = _asset_path(m.group(1), m.group(2))
            if not f:
                return self._send(404, b"Not found")
            with open(f, "rb") as fh:
                return self._send(200, fh.read(), [("Content-Type", mimetypes.guess_type(f)[0] or "application/octet-stream"),
                                                    ("Cache-Control", "max-age=300")])
        if path.startswith("/_pa/"):
            return self._proxy(config.GATEWAY_PORT, path + query, {})
        m = _ROOT.match(path)
        if m:
            return self._redirect(f"/s/{m.group(1)}/{config.DEFAULT_SERVICE}/")
        m = _ROUTE.match(path)
        if m:
            sid, sid_service, rest = m.groups()
            svc = registry.get(sid_service)
            if not svc:
                return self._send(404, b"Not found")
            if rest is None:
                return self._redirect(f"/s/{sid}/{sid_service}/")
            ident = {"X-Sid": sid, "X-Script-Name": f"/s/{sid}/{sid_service}"}
            # Service arrêté ou planté : la passerelle répond à sa place (page de secours)
            return self._proxy(svc.port, rest + query, ident, rescue=(rest + query, ident))
        self._send(404, b"Not found")

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _route


def create_server(port=None, host="127.0.0.1"):
    return ThreadingHTTPServer((host, port or config.NGINX_PORT), Handler)


def start(port=None):
    srv = create_server(port)
    threading.Thread(target=srv.serve_forever, daemon=True, name="devproxy").start()
    return srv
