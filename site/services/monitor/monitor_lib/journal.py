# coding: utf-8
"""Client du lecteur de journal (system/log_bridge.py) : HTTP sur un socket Unix réservé au groupe « site »."""
import http.client
import json
import os
import socket
from urllib.parse import urlencode

SOCKET = os.environ.get("SITE_LOGS_SOCKET", "/run/site-logs/logs.sock")


class Unavailable(Exception):
    pass


class _Conn(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def fetch(stream, after=0, limit=500, source="", q="", webid=None):
    """Entrées du flux « server » ou « cmd » d'id > after. Lève Unavailable si le lecteur ne répond pas."""
    params = {"stream": stream, "after": after, "limit": limit}
    if source:
        params["source"] = source
    if q:
        params["q"] = q
    if webid is not None:
        params["webid"] = webid
    conn = _Conn(SOCKET, 3)
    try:
        conn.request("GET", "/logs?" + urlencode(params))
        resp = conn.getresponse()
        data = json.loads(resp.read())
        if resp.status != 200:
            raise Unavailable(str(resp.status))
        return data
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise Unavailable(str(e)) from e
    finally:
        conn.close()
