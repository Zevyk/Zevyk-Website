# coding: utf-8
"""Files d'attente, quotas par jour et fichiers temporaires du service YouTube (sans Flask)."""
import json
import os
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from youtube_lib import ytdl

ROLES = ("user", "vip", "moderator", "admin")
DEFAULT_LIMITS = {"user": 5, "vip": 10, "moderator": 10, "admin": 15}
FORMATS = {"mp4": ["1080p", "720p", "480p", "360p"], "mp3": ["320", "192", "128"]}
DEFAULT_QUALITY = {"mp4": "720p", "mp3": "192"}
TTL_SECONDS = 60 * 60            # un fichier prêt reste disponible 1 h
MAX_PARALLEL = 2
REASON_FR = {"private": "Vidéo privée ou indisponible", "invalid": "Lien invalide",
             "convert": "Échec de la conversion (ffmpeg)", "age": "Vidéo restreinte (âge)",
             "region": "Vidéo bloquée dans cette région", "bot": "YouTube demande une vérification anti-robot",
             "rate": "Trop de requêtes", "live": "Direct ou première pas terminé",
             "network": "Problème de connexion", "unknown": "Erreur inattendue"}


class YtError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def human_size(n):
    return f"{n / 1e6:.1f} Mo".replace(".", ",") if n >= 1e6 else f"{max(1, round(n / 1e3))} Ko"


class Manager:
    def __init__(self, data_dir, log):
        self.dir, self.files, self.log = Path(data_dir), Path(data_dir) / "files", log
        self.dir.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(self.files, ignore_errors=True)          # fichiers orphelins d'un ancien lancement
        self.files.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.jobs, self.cancels = {}, {}
        self.usage = self._read("usage.json", {})
        saved = self._read("settings.json", {}).get("limits", {})
        self.limits = {r: self._int(saved.get(r), DEFAULT_LIMITS[r]) for r in ROLES}
        self.pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL, thread_name_prefix="yt")
        threading.Thread(target=self._cleanup_loop, daemon=True, name="yt-cleanup").start()

    # ── fichiers de données ──
    def _read(self, name, default):
        try:
            return json.loads((self.dir / name).read_text(encoding="utf-8"))
        except Exception:
            return default

    def _write(self, name, data):
        tmp = self.dir / (name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.dir / name)

    @staticmethod
    def _int(v, default):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return default
        return v if 0 <= v <= 10000 else default

    # ── quotas ──
    def limit_for(self, role):
        return self.limits.get("admin" if role == "owner" else role, 0)       # le propriétaire a la limite des admins

    def used_today(self, uid):
        d = self.usage.get(str(uid))
        return d["count"] if d and d["date"] == date.today().isoformat() else 0   # remise à zéro à minuit

    def _active(self, uid):
        return sum(1 for j in self.jobs.values() if j["uid"] == uid and j["status"] in ("queued", "running"))

    def quota(self, uid, role):
        lim, used = self.limit_for(role), self.used_today(uid)
        return {"limit": lim, "used": used, "remaining": max(0, lim - used - self._active(uid))}

    def set_limits(self, data):
        new = {}
        for r in ROLES:
            try:
                v = int(data[r])
            except (KeyError, TypeError, ValueError):
                raise YtError("bad_request")
            if not 0 <= v <= 10000:
                raise YtError("bad_request")
            new[r] = v
        with self.lock:
            self.limits = new
            self._write("settings.json", {"limits": new})
        return new

    # ── jobs ──
    @staticmethod
    def _public(j):
        return {k: j.get(k) for k in ("id", "status", "title", "format", "quality", "progress", "speed", "eta",
                                      "size", "reason", "expires")}

    @staticmethod
    def _qlabel(j):
        return j["quality"] if j["format"] == "mp4" else j["quality"] + " kb/s"

    def state(self, uid, role):
        with self.lock:
            mine = sorted((j for j in self.jobs.values() if j["uid"] == uid), key=lambda j: -j["created"])[:10]
            return {"now": time.time(), "quota": self.quota(uid, role), "jobs": [self._public(j) for j in mine]}

    def create(self, uid, pseudo, role, data):
        if self.limit_for(role) <= 0:
            raise YtError("forbidden", 403)
        url = ytdl.clean_url(data.get("url"))
        if not url:
            raise YtError("bad_url")
        fmt, q = data.get("format"), str(data.get("quality", ""))
        if fmt not in FORMATS or q not in FORMATS[fmt]:
            raise YtError("bad_format")
        jid = uuid.uuid4().hex[:16]
        with self.lock:
            if self.quota(uid, role)["remaining"] <= 0:
                raise YtError("limit", 429)
            self.jobs[jid] = {"id": jid, "uid": uid, "pseudo": pseudo, "status": "queued", "url": url, "format": fmt,
                              "quality": q, "meta": data.get("meta") if isinstance(data.get("meta"), dict) else {},
                              "cover": bool(data.get("cover")), "title": None, "progress": 0, "speed": None,
                              "eta": None, "size": None, "reason": None, "path": None, "created": time.time(),
                              "finished": None, "expires": None}
            self.cancels[jid] = threading.Event()
        self.pool.submit(self._run, jid)
        return self.state(uid, role)

    def cancel(self, uid, jid):
        j = self.jobs.get(jid)
        if not j or j["uid"] != uid:
            raise YtError("not_found", 404)
        if j["status"] in ("queued", "running"):
            self.cancels[jid].set()

    def file_for(self, uid, jid):
        j = self.jobs.get(jid)
        if not j or j["uid"] != uid or j["status"] != "done" or not j["path"] or not Path(j["path"]).exists():
            raise YtError("not_found", 404)
        name = re.sub(r"[^\w\-. ()\[\]]+", "_", j["title"] or j["id"]).strip()[:120] or j["id"]
        return j["path"], name + Path(j["path"]).suffix

    def busy(self):
        with self.lock:
            return any(j["status"] in ("queued", "running") for j in self.jobs.values())

    def _end(self, job, status, **kw):
        with self.lock:
            job.update(status=status, finished=time.time(), speed=None, eta=None, **kw)

    def _progress(self, job):
        def cb(pct, speed, eta, title=None):
            with self.lock:
                job["progress"], job["speed"], job["eta"] = round(pct, 1), speed, eta
                if title and not job["title"]:
                    job["title"] = title
        return cb

    def _run(self, jid):
        job, cancel = self.jobs[jid], self.cancels[jid]
        if cancel.is_set():
            return self._end(job, "cancelled")
        with self.lock:
            job["status"] = "running"
        workdir = self.files / jid
        workdir.mkdir(parents=True, exist_ok=True)
        try:
            r = ytdl.download(job, workdir, self._progress(job), cancel.is_set)
        except Exception as e:  # noqa: BLE001 — tout devient un motif court
            shutil.rmtree(workdir, ignore_errors=True)
            if cancel.is_set() or isinstance(e, ytdl.Cancelled):
                return self._end(job, "cancelled")
            code = ytdl.reason_code(e)
            self._end(job, "error", reason=code)
            self.log.warning("%s · %s %s · erreur : %s", job["pseudo"], job["format"].upper(), self._qlabel(job), REASON_FR[code])
            return
        with self.lock:
            job.update(path=r["path"], size=r["size"], title=r["title"], progress=100.0)
            self._end(job, "done", expires=time.time() + TTL_SECONDS)
            self.usage[str(job["uid"])] = {"date": date.today().isoformat(), "count": self.used_today(job["uid"]) + 1}
            self._write("usage.json", self.usage)
        self.log.info("%s · %s %s · %s", job["pseudo"], job["format"].upper(), self._qlabel(job), human_size(r["size"]))

    def sweep(self, now=None):
        now = now or time.time()
        with self.lock:
            for jid, j in list(self.jobs.items()):
                if j["status"] == "done" and j["expires"] < now:
                    shutil.rmtree(self.files / jid, ignore_errors=True)
                    j["status"], j["path"], j["finished"] = "expired", None, now     # la carte « expiré » reste 10 min
                if j["status"] in ("expired", "error", "cancelled") and j["finished"] and now - j["finished"] > 600:
                    self.jobs.pop(jid, None)
                    self.cancels.pop(jid, None)

    def _cleanup_loop(self):
        while True:
            time.sleep(60)
            self.sweep()
