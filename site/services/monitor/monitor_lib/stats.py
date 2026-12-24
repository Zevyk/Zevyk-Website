# coding: utf-8
"""Statistiques en direct : un thread échantillonne la machine une fois par seconde ; les pages lisent le dernier
échantillon (le coût ne dépend donc pas du nombre de personnes qui regardent)."""
import os
import shutil
import threading
import time

from core import config, control

try:
    import psutil
except ImportError:                      # pip install -r requirements.txt
    psutil = None

_TEMP_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "acpitz")
_lock = threading.Lock()
_thread = [None]
_latest = {"ts": 0, "psutil": psutil is not None, "units": []}


def _temperature():
    try:
        sensors = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    for name in _TEMP_SENSORS:
        vals = [e.current for e in sensors.get(name, []) if e.current]
        if vals:
            return round(max(vals), 1)
    vals = [e.current for entries in sensors.values() for e in entries if e.current]
    return round(max(vals), 1) if vals else None


def _units():
    """État de chaque brique : les serveurs HTTP gérés (control), la porte d'entrée et le tunnel."""
    rows = []
    st = control.state
    if st.get("tunnel_enabled"):                   # le tunnel Cloudflare d'abord : c'est par lui que tout arrive
        rows.append({"id": "tunnel", "kind": "infra", "port": None, "managed": False,
                     "state": "running" if st.get("tunnel_url") else "crashed"})
    if st.get("front") and st.get("front_port"):
        rows.append({"id": "front", "kind": "infra", "port": st["front_port"], "managed": False,
                     "state": "running" if control.port_open(st["front_port"]) else "crashed", "label": st["front"]})
    for u in control.units():
        rows.append({"id": u.id, "kind": u.kind, "port": u.port, "managed": True, "stoppable": u.stoppable,
                     "state": u.status, "since": u.since, "error": u.error})
    return rows


def _sample():
    d = {"ts": time.time(), "psutil": psutil is not None, "units": _units()}
    if psutil:
        vm = psutil.virtual_memory()
        d.update(cpu=round(psutil.cpu_percent(interval=None), 1), cores=psutil.cpu_count(),
                 ram={"used": vm.total - vm.available, "total": vm.total,
                      "percent": round((vm.total - vm.available) * 100 / vm.total, 1)},
                 temp=_temperature(), uptime=int(time.time() - psutil.boot_time()))
    try:
        du = shutil.disk_usage(config.ROOT)
        d["disk"] = round(du.used * 100 / du.total, 1)
    except OSError:
        d["disk"] = None
    try:
        d["load"] = [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        d["load"] = None
    return d


def _loop():
    if psutil:
        psutil.cpu_percent(interval=None)        # amorce : la première mesure est toujours 0
    while True:
        try:
            sample = _sample()
            with _lock:
                _latest.clear()
                _latest.update(sample)
        except Exception:                        # noqa: BLE001  (une mesure ratée ne doit pas tuer le thread)
            pass
        time.sleep(1.0)


def start():
    with _lock:
        if _thread[0] and _thread[0].is_alive():
            return
        _thread[0] = threading.Thread(target=_loop, daemon=True, name="monitor-stats")
        _thread[0].start()
    deadline = time.time() + 2
    while not _latest["ts"] and time.time() < deadline:      # premier échantillon prêt avant la première page
        time.sleep(0.05)


def latest():
    with _lock:
        return dict(_latest)
