# coding: utf-8
"""Journal du serveur : tout ce que le serveur écrit via `logging` (hors commandes exécutées depuis le moniteur,
qui ont leur propre journal) est gardé en mémoire pour l'affichage en direct, et écrit dans data/logs/server.log.

Au démarrage, la fin du fichier est relue : les anciens logs sont donc déjà là dans le conteneur d'affichage.
Format du fichier, une ligne par entrée : <epoch>\\t<NIVEAU>\\t<source>\\t<message>  (les retours à la ligne sont échappés)."""
import logging
import logging.handlers
import os
import threading
import time
from collections import deque

from . import config

RING_SIZE = 2000
FILE_MAX_BYTES = 5 * 1024 * 1024
FILE_BACKUPS = 5
LOG_DIR = os.path.join(config.DATA_DIR, "logs")
LOG_FILE = os.path.join(LOG_DIR, "server.log")

_lock = threading.Lock()
_ring = deque(maxlen=RING_SIZE)
_next_id = [1]
_handler = [None]


def _esc(text):
    return str(text).replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n").replace("\t", " ")


def _unesc(text):
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            out.append("\n" if text[i + 1] == "n" else text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _push(ts, level, source, message):
    with _lock:
        entry = {"id": _next_id[0], "ts": ts, "level": level, "source": source, "message": message}
        _next_id[0] += 1
        _ring.append(entry)
    return entry


def _load_history():
    """Relit la fin du fichier courant (et du précédent s'il faut compléter)."""
    lines = []
    for path in (LOG_FILE + ".1", LOG_FILE):
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 600_000))
                data = f.read().decode("utf-8", "replace").splitlines()
                lines.extend(data[1:] if size > 600_000 else data)
        except OSError:
            continue
    for line in lines[-RING_SIZE:]:
        parts = line.split("\t", 3)
        if len(parts) == 4:
            try:
                _push(float(parts[0]), parts[1], parts[2], _unesc(parts[3]))
            except ValueError:
                continue


class _Handler(logging.Handler):
    def __init__(self, file_handler):
        super().__init__(level=logging.INFO)
        self.file_handler = file_handler

    def emit(self, record):
        try:
            source = record.name.split(".")[0]
            message = record.getMessage()
            if record.exc_info:
                message += "\n" + logging.Formatter().formatException(record.exc_info)
            entry = _push(record.created, record.levelname, source, message)
            if self.file_handler:
                line = f"{entry['ts']:.3f}\t{entry['level']}\t{_esc(source)}\t{_esc(message)}"
                self.file_handler.emit(logging.makeLogRecord({"msg": line, "levelno": logging.INFO, "levelname": "INFO"}))
        except Exception:                                    # noqa: BLE001
            self.handleError(record)


def install():
    """À appeler une fois au démarrage, après logging.basicConfig."""
    if _handler[0]:
        return
    os.makedirs(LOG_DIR, exist_ok=True)
    _load_history()
    fh = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=FILE_MAX_BYTES, backupCount=FILE_BACKUPS, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(message)s"))
    _handler[0] = _Handler(fh)
    logging.getLogger().addHandler(_handler[0])
    logging.getLogger().setLevel(min(logging.getLogger().level or logging.INFO, logging.INFO))


def uninstall():
    h = _handler[0]
    if h:
        logging.getLogger().removeHandler(h)
        if h.file_handler:
            h.file_handler.close()
        _handler[0] = None


def reset():
    """Pour les tests."""
    with _lock:
        _ring.clear()
        _next_id[0] = 1


def read(after=0, limit=500, source="", query=""):
    """Entrées d'id > after (les `limit` dernières), filtrées par source et par texte. Retourne (entrées, dernier id vu)."""
    query = (query or "").strip().lower()
    with _lock:
        snapshot = list(_ring)
        last = _next_id[0] - 1
    out = [e for e in snapshot if e["id"] > after
           and (not source or e["source"] == source)
           and (not query or query in e["message"].lower() or query in e["source"].lower() or query in e["level"].lower())]
    return out[-limit:], last


def sources():
    with _lock:
        return sorted({e["source"] for e in _ring})


def format_time(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))
