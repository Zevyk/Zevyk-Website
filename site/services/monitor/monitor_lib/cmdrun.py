# coding: utf-8
"""Exécution de commandes : celles de command.json (modérateurs) et le terminal libre (admin).

Chaque exécution est une tâche (Job) qui tourne dans son thread ; la page relit sa sortie au fil de l'eau.
Le journal des commandes (data/monitor/commands.jsonl) est séparé du journal du serveur."""
import json
import os
import re
import signal
import subprocess
import threading
import time
import uuid
from collections import deque

from core import config

ROOT = config.ROOT
COMMAND_FILE = os.path.join(ROOT, "command.json")
LOG_DIR = os.path.join(config.DATA_DIR, "monitor")
LOG_FILE = os.path.join(LOG_DIR, "commands.jsonl")
OUTPUT_CAP = 1_000_000
MAX_RUNNING = 8
JOBS_KEPT = 60
TERMINAL_TIMEOUT = 60000
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


class TooMany(Exception):
    pass


# ── command.json ────────────────────────────────────────────────────────

def load_commands(lang):
    """(commandes, erreur). command.json est relu à chaque appel : le modifier agit tout de suite.
    Format : {"commands": [{"id": "disk", "name": {"fr": "Espace disque", "en": "Disk space"}, "cmd": "df -h /", "timeout": 30}]}"""
    try:
        with open(COMMAND_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], ""
    except (OSError, ValueError) as e:
        return [], str(e)
    items = data.get("commands") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return [], "command.json : une liste « commands » est attendue"
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict) or not _ID_RE.match(str(it.get("id", ""))) or it["id"] in seen \
                or not isinstance(it.get("cmd"), str) or not it["cmd"].strip():
            continue
        seen.add(it["id"])
        name = it.get("name")
        if isinstance(name, dict):
            name = name.get(lang) or name.get("en") or next(iter(name.values()), None)
        timeout = it.get("timeout", 60)
        out.append({"id": it["id"], "name": str(name or it["id"]), "cmd": it["cmd"].strip(),
                    "timeout": timeout if isinstance(timeout, int) and 1 <= timeout <= 3600 else 60})
    return out, ""


# ── Journal des commandes ───────────────────────────────────────────────

_log_lock = threading.Lock()
_ring = deque(maxlen=2000)
_next_id = [1]
_loaded = [False]


def _ensure_loaded():
    if _loaded[0]:
        return
    _loaded[0] = True
    try:
        with open(LOG_FILE, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 600_000))
            lines = f.read().decode("utf-8", "replace").splitlines()[(1 if size > 600_000 else 0):]
    except OSError:
        return
    for line in lines[-2000:]:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        entry["id"] = _next_id[0]
        _next_id[0] += 1
        _ring.append(entry)


def log_event(job, event):
    entry = {"ts": time.time(), "user_id": job.user_id, "pseudo": job.pseudo, "source": job.source,
             "label": job.label, "command": job.command[:500], "event": event}
    if event == "end":
        entry.update(code=job.code, status=job.status, duration=round(job.ended - job.started, 2))
    with _log_lock:
        _ensure_loaded()
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        entry["id"] = _next_id[0]
        _next_id[0] += 1
        _ring.append(entry)


def read_log(after=0, user_id=None, query="", limit=500):
    """Entrées d'id > after ; user_id=None -> toutes (admin), sinon seulement celles de cet utilisateur."""
    query = (query or "").strip().lower()
    with _log_lock:
        _ensure_loaded()
        snapshot, last = list(_ring), _next_id[0] - 1
    out = [e for e in snapshot if e["id"] > after
           and (user_id is None or e.get("user_id") == user_id)
           and (not query or query in (e.get("command", "") + " " + e.get("label", "") + " " + e.get("pseudo", "")).lower())]
    return out[-limit:], last


def reset_log():
    """Pour les tests."""
    with _log_lock:
        _ring.clear()
        _next_id[0] = 1
        _loaded[0] = False


# ── Tâches ──────────────────────────────────────────────────────────────

def _safe_decode(raw, final):
    if final:
        return raw.decode("utf-8", "replace"), len(raw)
    for cut in range(4):                                  # ne pas couper un caractère en deux
        try:
            return raw[:len(raw) - cut].decode("utf-8"), len(raw) - cut
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), len(raw)


class Job:
    def __init__(self, user, command, label, source, timeout):
        self.id = uuid.uuid4().hex[:12]
        self.user_id, self.pseudo = user.id, user.pseudo
        self.command, self.label, self.source, self.timeout = command, label, source, timeout
        self.started, self.ended, self.code = time.time(), None, None
        self.status = "running"                           # running | done | killed | timeout | error
        self.truncated = False
        self._buf = bytearray()
        self._lock = threading.Lock()
        self.proc = None

    def _append(self, chunk):
        with self._lock:
            room = OUTPUT_CAP - len(self._buf)
            if room > 0:
                self._buf += chunk[:room]
            if len(chunk) > room:
                self.truncated = True

    def output_from(self, offset):
        with self._lock:
            raw = bytes(self._buf[offset:])
        text, used = _safe_decode(raw, self.status != "running")
        return text, offset + used

    def kill(self, why="killed"):
        if self.status != "running" or not self.proc:
            return
        self.status = why
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            threading.Timer(3, self._hard_kill).start()
        except (OSError, ProcessLookupError):
            pass

    def _hard_kill(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass

    def view(self, offset=0):
        text, new_offset = self.output_from(offset)
        return {"id": self.id, "status": self.status, "code": self.code, "text": text, "offset": new_offset,
                "truncated": self.truncated, "command": self.command, "label": self.label,
                "duration": round((self.ended or time.time()) - self.started, 1)}


_jobs = {}
_jobs_lock = threading.Lock()


def _finish(job, status=None):
    job.ended = time.time()
    if status:
        job.status = status
    elif job.status == "running":
        job.status = "done"
    log_event(job, "end")


def _run(job):
    try:
        job.proc = subprocess.Popen(job.command, shell=True, cwd=ROOT, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        job._append(f"{e}\n".encode())
        _finish(job, "error")
        return
    timer = threading.Timer(job.timeout, job.kill, args=("timeout",))
    timer.start()
    fd = job.proc.stdout.fileno()
    while True:
        chunk = os.read(fd, 8192)
        if not chunk:
            break
        job._append(chunk)
    job.code = job.proc.wait()
    timer.cancel()
    _finish(job)


def start_job(user, command, label, source, timeout):
    with _jobs_lock:
        if sum(1 for j in _jobs.values() if j.status == "running") >= MAX_RUNNING:
            raise TooMany()
        job = Job(user, command, label, source, timeout)
        _jobs[job.id] = job
        done = [j for j in _jobs.values() if j.status != "running"]
        for old in sorted(done, key=lambda j: j.started)[:max(0, len(_jobs) - JOBS_KEPT)]:
            del _jobs[old.id]
    log_event(job, "start")
    threading.Thread(target=_run, args=(job,), daemon=True, name="job-" + job.id).start()
    return job


def get_job(job_id):
    return _jobs.get(job_id)
