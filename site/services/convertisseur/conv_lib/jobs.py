# coding: utf-8
"""File d'attente (une conversion à la fois, pour le Pi), quotas du jour et fichiers temporaires (en RAM sur le Pi)."""
import json
import logging
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .check import check_document

log = logging.getLogger("convertisseur")

LIMITS = {"user": 10, "vip": 15, "moderator": 15, "admin": 20, "owner": 20}
MAX_FILE = 99 * 1024 * 1024
MAX_PENDING = 3                      # en attente ou en cours, par compte
TTL = 3600                           # résultat disponible 1 h
TIMEOUT = 1800
MIN_FREE = 300 * 1024 * 1024

# extension d'entrée -> (famille, lecteur imposé à ffmpeg : empêche un fichier déguisé en liste de lecture)
INPUTS = {
    **{e: ("image", None) for e in ("png", "jpg", "jpeg", "webp", "bmp")},
    **{e: ("audio", d) for e, d in (("mp3", "mp3"), ("wav", "wav"), ("ogg", "ogg"), ("flac", "flac"), ("m4a", "mov"))},
    **{e: ("video", d) for e, d in (("mp4", "mov"), ("mov", "mov"), ("webm", "matroska"), ("mkv", "matroska"), ("avi", "avi"), ("gif", "gif"))},
    **{e: ("document", None) for e in ("docx", "odt", "txt")},
}
OUTPUTS = {"image": ["png", "jpg", "webp", "pdf"], "audio": ["mp3", "wav", "ogg", "flac", "m4a"],
           "video": ["mp4", "webm", "gif", "mp3"], "document": ["pdf", "docx", "odt"]}
QUALITIES = ("medium", "high", "light")
_FILTERS = {"docx": "MS Word 2007 XML", "odt": "writer8", "txt": "Text (encoded):UTF8,LF,,,"}


class ConvError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


def office():
    return shutil.which("soffice") or shutil.which("libreoffice")


def ffmpeg_args(src, dst, demuxer, target, quality):
    q = QUALITIES.index(quality)                       # 0 moyenne, 1 haute, 2 légère
    cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-progress", "pipe:1",
           "-protocol_whitelist", "file,pipe", "-f", demuxer, "-i", src]
    bitrate = ("160k", "256k", "96k")[q]
    if target == "mp4":
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", ("24", "20", "30")[q], "-pix_fmt", "yuv420p",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart"]
    elif target == "webm":
        cmd += ["-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "5", "-crf", ("12", "8", "24")[q],
                "-b:v", ("1500k", "3M", "700k")[q], "-c:a", "libopus"]
    elif target == "gif":
        cmd += ["-t", "30", "-vf", "fps=%d,scale='min(iw,%d)':-2" % ((10, 480), (15, 640), (8, 320))[q]]
    elif target in ("mp3", "ogg", "m4a"):
        codec = {"mp3": "libmp3lame", "ogg": "libvorbis", "m4a": "aac"}[target]
        cmd += ["-vn", "-c:a", codec, "-b:a", bitrate]
    else:                                              # wav, flac : sans perte
        cmd += ["-vn"]
    return cmd + ["-threads", "2", "-fs", "500M", dst]


class Jobs:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.usage_file = os.path.join(data_dir, "usage.json")
        self.tmp = os.path.join(os.environ.get("SITE_TMP_DIR") or tempfile.gettempdir(), "convertisseur")
        shutil.rmtree(self.tmp, ignore_errors=True)    # restes d'un ancien lancement
        os.makedirs(self.tmp, exist_ok=True)
        self.lock = threading.RLock()
        self.jobs = {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="conv")
        try:
            with open(self.usage_file, encoding="utf-8") as f:
                self.usage = json.load(f)
        except (OSError, ValueError):
            self.usage = {}
        threading.Thread(target=self._clean_loop, daemon=True, name="conv-clean").start()

    # ── quotas ──
    def used(self, uid):
        day, count = self.usage.get(str(uid), ["", 0])
        return count if day == time.strftime("%Y-%m-%d") else 0

    def _count(self, uid, delta):
        today = time.strftime("%Y-%m-%d")
        self.usage[str(uid)] = [today, max(0, self.used(uid) + delta)]
        with open(self.usage_file + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.usage, f)
        os.replace(self.usage_file + ".tmp", self.usage_file)

    # ── demandes ──
    def submit(self, user, upload, target, quality):
        name = os.path.basename((upload.filename or "").replace("\\", "/"))
        stem, ext = os.path.splitext(name)
        ext = ext.lower().lstrip(".")
        if ext not in INPUTS:
            raise ConvError("bad_type")
        family, demuxer = INPUTS[ext]
        if target not in OUTPUTS[family] or quality not in QUALITIES:
            raise ConvError("bad_target")
        if family == "document" and not office():
            raise ConvError("no_office", 503)
        with self.lock:
            if self.used(user.id) >= LIMITS.get(user.role, 0):
                raise ConvError("quota", 429)
            if sum(j["user"] == user.id and j["status"] in ("queued", "running") for j in self.jobs.values()) >= MAX_PENDING:
                raise ConvError("pending", 429)
            if shutil.disk_usage(self.tmp).free < MIN_FREE:
                raise ConvError("busy", 503)
            jid = secrets.token_hex(8)
            folder = os.path.join(self.tmp, jid)
            os.makedirs(folder)
            job = {"id": jid, "user": user.id, "name": (stem[:80] or "fichier") + "." + target, "status": "queued",
                   "pct": 0, "folder": folder, "src": os.path.join(folder, "in." + ext), "created": time.time(),
                   "expires": 0, "proc": None, "cancel": False}
            self.jobs[jid] = job
            self._count(user.id, 1)
        try:
            upload.save(job["src"])
            if os.path.getsize(job["src"]) > MAX_FILE:
                raise ConvError("too_big", 413)
            if family == "document":
                check_document(job["src"], ext)
        except (ValueError, OSError):
            self._drop(job, refund=True)
            raise ConvError("unsafe")
        except ConvError:
            self._drop(job, refund=True)
            raise
        self.pool.submit(self._run, job, family, demuxer, ext, target, quality)

    def _drop(self, job, refund=False):
        with self.lock:
            if self.jobs.pop(job["id"], None) and refund:
                self._count(job["user"], -1)
        shutil.rmtree(job["folder"], ignore_errors=True)

    def get(self, uid, jid):
        job = self.jobs.get(jid)
        if not job or job["user"] != uid:
            raise ConvError("not_found", 404)
        return job

    def cancel(self, uid, jid):
        job = self.get(uid, jid)
        job["cancel"] = True
        if job["proc"]:
            job["proc"].kill()
        self._drop(job, refund=job["status"] in ("queued", "running"))

    def listing(self, uid):
        with self.lock:
            mine = sorted((j for j in self.jobs.values() if j["user"] == uid), key=lambda j: -j["created"])
        return [{"id": j["id"], "name": j["name"], "status": j["status"], "pct": j["pct"],
                 "minutes": max(0, int((j["expires"] - time.time()) // 60))} for j in mine]

    # ── conversion ──
    def _run(self, job, family, demuxer, ext, target, quality):
        if job["cancel"]:
            return
        job["status"] = "running"
        dst = os.path.join(job["folder"], "out." + target)
        try:
            if family == "image":
                self._image(job["src"], dst, target, quality)
            elif family == "document":
                self._document(job, dst, ext, target)
            else:
                self._media(job, dst, demuxer, target, quality)
            if not os.path.getsize(dst):
                raise RuntimeError("résultat vide")
        except Exception as e:                                   # noqa: BLE001
            if not job["cancel"]:
                log.warning("conversion %s -> %s impossible : %s", ext, target, str(e)[-300:])
                with self.lock:
                    job["status"] = "error"
                    self._count(job["user"], -1)                 # un échec ne compte pas
                    job["expires"] = time.time() + TTL
            return
        finally:
            try:
                os.remove(job["src"])
            except OSError:
                pass
        job.update(status="done", pct=100, out=dst, expires=time.time() + TTL)

    def _image(self, src, dst, target, quality):
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = 40_000_000
        with Image.open(src, formats=("PNG", "JPEG", "WEBP", "BMP")) as im:
            im = ImageOps.exif_transpose(im)
            if target in ("jpg", "pdf") and im.mode != "RGB":
                rgba = im.convert("RGBA")
                im = Image.new("RGB", im.size, "white")
                im.paste(rgba, mask=rgba.getchannel("A"))
            elif im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGBA")
            level = (85, 95, 65)[QUALITIES.index(quality)]
            im.save(dst, {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "pdf": "PDF"}[target], quality=level)

    def _media(self, job, dst, demuxer, target, quality):
        probe = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-f", demuxer, "-show_entries",
                                "format=duration", "-of", "csv=p=0", job["src"]], capture_output=True, text=True, timeout=60)
        try:
            duration = float(probe.stdout.strip())
        except ValueError:
            duration = 0
        if target == "gif":
            duration = min(duration, 30)
        errors = os.path.join(job["folder"], "errors.txt")
        with open(errors, "w") as err:
            proc = subprocess.Popen(ffmpeg_args(job["src"], dst, demuxer, target, quality),
                                    stdout=subprocess.PIPE, stderr=err, text=True)
            job["proc"] = proc
            killer = threading.Timer(TIMEOUT, proc.kill)
            killer.start()
            try:
                for line in proc.stdout:
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us" and duration and value.isdigit():
                        job["pct"] = min(99, int(int(value) / 1e4 / duration))
                if proc.wait():
                    with open(errors) as f:
                        raise RuntimeError(f.read()[-300:] or "ffmpeg")
            finally:
                killer.cancel()

    def _document(self, job, dst, ext, target):
        folder = job["folder"]
        profile = "file://" + os.path.join(folder, "profile")
        cmd = [office(), f"-env:UserInstallation={profile}", "--headless", "--norestore",
               f"--infilter={_FILTERS[ext]}", "--convert-to", target, "--outdir", os.path.join(folder, "res"), job["src"]]
        # start_new_session : « soffice » est un script qui lance un autre processus, on arrête tout le groupe
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={**os.environ, "HOME": folder}, start_new_session=True)
        job["proc"] = _Group(proc)
        try:
            proc.wait(timeout=600)
        finally:
            job["proc"].kill()
        os.replace(os.path.join(folder, "res", "in." + target), dst)

    def _clean_loop(self):
        while True:
            time.sleep(60)
            now = time.time()
            for job in [j for j in list(self.jobs.values()) if j["expires"] and j["expires"] < now]:
                self._drop(job)


class _Group:
    def __init__(self, proc):
        self.proc = proc

    def kill(self):
        try:
            os.killpg(self.proc.pid, 9)
        except (OSError, AttributeError):
            pass
