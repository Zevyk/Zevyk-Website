# coding: utf-8
"""État de la connexion, à la demande (moniteur > Services) : box, DNS, internet, tunnel, PythonAnywhere."""
import errno
import socket
import struct
import threading
import urllib.error
import urllib.request

from . import config, control


def _gateway_ip(path="/proc/net/route"):
    try:
        with open(path) as f:
            for line in f.readlines()[1:]:
                p = line.split()
                if p[1] == "00000000" and int(p[3], 16) & 2:
                    return socket.inet_ntoa(struct.pack("<L", int(p[2], 16)))
    except (OSError, ValueError, IndexError):
        pass
    return None


def _box():
    ip = _gateway_ip()
    if not ip:
        return False
    for port in (80, 53, 443):
        s = socket.socket()
        s.settimeout(1)
        code = s.connect_ex((ip, port))
        s.close()
        if code in (0, errno.ECONNREFUSED):              # un refus prouve que la box répond
            return True
    try:                                                 # box muette en TCP : la table ARP dit si elle est là
        with open("/proc/net/arp") as f:
            return any(p[0] == ip and int(p[2], 16) & 2 for p in (l.split() for l in f.readlines()[1:]))
    except (OSError, ValueError, IndexError):
        return False


def _dns():
    socket.getaddrinfo("one.one.one.one", 443)
    return True


def _internet():
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=2).close()
            return True
        except OSError:
            pass
    return False


def _http(url):
    try:
        urllib.request.urlopen(url, timeout=4).close()
    except urllib.error.HTTPError as e:
        return e.code < 500
    return True


def _tunnel():
    url = control.state.get("tunnel_url")
    return bool(url) and _http(url + "/_pa/health")


def _pa():
    return bool(config.PA_URL) and _http(config.PA_URL + "/")


CHECKS = (("box", _box), ("dns", _dns), ("internet", _internet), ("tunnel", _tunnel), ("pa", _pa))


def run(timeout=6):
    """{nom: True/False}. Les tests tournent en parallèle : une résolution DNS bloquée ne retient pas la page."""
    result = {name: False for name, _ in CHECKS}

    def one(name, fn):
        try:
            result[name] = bool(fn())
        except Exception:                                 # noqa: BLE001
            result[name] = False

    threads = [threading.Thread(target=one, args=c, daemon=True) for c in CHECKS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout)
    return dict(result)
