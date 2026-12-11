# coding: utf-8
"""Enveloppe autour de yt-dlp et ffmpeg : validation du lien, téléchargement, métadonnées,
motifs d'erreur courts (codes, traduits côté page), mise à jour de yt-dlp."""
import importlib
import importlib.metadata
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}


class Cancelled(Exception):
    pass


def clean_url(raw):
    raw = (raw or "").strip() if isinstance(raw, str) else ""
    if not raw or len(raw) > 300:
        return None
    u = urlparse(raw)
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in ALLOWED_HOSTS:
        return None
    return raw


# (mots clés cherchés dans le message d'erreur, code du motif)
_REASONS = [
    (("private video", "video unavailable", "this video is unavailable", "has been removed", "no longer available", "does not exist"), "private"),
    (("unsupported url", "is not a valid url", "invalid url"), "invalid"),
    (("ffmpeg", "postprocess", "conversion"), "convert"),
    (("confirm your age", "age-restricted"), "age"),
    (("not available in your country", "geo restrict", "geo-restrict"), "region"),
    (("not a bot",), "bot"),
    (("http error 429", "too many requests"), "rate"),
    (("live event", "this live", "premiere"), "live"),
    (("timed out", "timeout", "unable to download", "connection"), "network"),
]


def reason_code(exc):
    m = str(exc).lower()
    for keys, code in _REASONS:
        if any(k in m for k in keys):
            return code
    return "unknown"


def _clean(v, n=200):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(v or "")).strip()[:n]


def clean_meta(m):
    """Champs avancés -> clés ffmpeg. Les champs vides sont ignorés."""
    out = {}
    m = m if isinstance(m, dict) else {}
    for src, dst in (("title", "title"), ("artist", "artist"), ("album", "album"), ("year", "date"), ("genre", "genre")):
        v = _clean(m.get(src), 4 if src == "year" else 200)
        if src == "year" and v and not re.fullmatch(r"\d{4}", v):
            continue
        if v:
            out[dst] = v
    return out


def _find_output(workdir, ext):
    files = [p for p in Path(workdir).iterdir() if p.suffix == "." + ext and p.is_file()]
    return max(files, key=lambda p: p.stat().st_size) if files else None


def apply_metadata(path, meta):
    tmp = path.with_name(path.stem + ".meta" + path.suffix)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-map", "0", "-c", "copy"]
    for k, v in meta.items():
        cmd += ["-metadata", f"{k}={v}"]
    if path.suffix == ".mp3":
        cmd += ["-id3v2_version", "3"]
    cmd.append(str(tmp))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not tmp.exists():
        raise RuntimeError("ffmpeg : " + r.stderr[-200:])
    tmp.replace(path)


def download(job, workdir, on_progress, should_cancel):
    """Télécharge job['url'] dans workdir. on_progress(pct, speed, eta, title)."""
    import yt_dlp  # importé ici pour pouvoir le recharger après une mise à jour

    fmt, q = job["format"], job["quality"]
    stages = 2 if fmt == "mp4" else 1  # vidéo + audio pour le MP4
    state = {"done": 0}

    def hook(d):
        if should_cancel():
            raise Cancelled()
        title = (d.get("info_dict") or {}).get("title")
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = min((d.get("downloaded_bytes") or 0) / total, 1) if total else 0
            on_progress(min(99.0, (state["done"] + frac) / stages * 100), d.get("speed"), d.get("eta"), title)
        elif d.get("status") == "finished":
            state["done"] += 1
            on_progress(min(99.0, state["done"] / stages * 100), None, None, title)

    opts = {"outtmpl": str(Path(workdir) / "%(id)s.%(ext)s"), "noplaylist": True, "quiet": True, "no_warnings": True,
            "noprogress": True, "progress_hooks": [hook], "socket_timeout": 30, "retries": 3,
            "restrictfilenames": True, "cachedir": False, "overwrites": True}
    pps = []
    if fmt == "mp3":
        opts["format"] = "bestaudio/best"
        pps.append({"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": str(q)})
    else:
        h = int(str(q).rstrip("p"))
        opts["format"] = (f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/b[height<={h}][ext=mp4]/"
                          f"bv*[height<={h}]+ba/b[height<={h}]")
        opts["merge_output_format"] = "mp4"
    pps.append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": False})
    if job.get("cover"):
        opts["writethumbnail"] = True
        pps += [{"key": "FFmpegThumbnailsConvertor", "format": "jpg"}, {"key": "EmbedThumbnail"}]
    opts["postprocessors"] = pps

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(job["url"], download=True)
    if info and info.get("entries"):
        info = info["entries"][0]
    out = _find_output(workdir, "mp3" if fmt == "mp3" else "mp4")
    if out is None:
        raise RuntimeError("fichier introuvable après le téléchargement")
    meta = clean_meta(job.get("meta"))
    if meta:
        apply_metadata(out, meta)
    return {"path": str(out), "title": (info or {}).get("title") or out.stem, "size": out.stat().st_size}


def ytdlp_version():
    try:
        return importlib.metadata.version("yt-dlp")
    except Exception:
        return None


def update_ytdlp():
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
                       capture_output=True, text=True, timeout=300)
    ok = r.returncode == 0
    if ok:
        for n in [m for m in sys.modules if m == "yt_dlp" or m.startswith("yt_dlp.")]:
            del sys.modules[n]
        importlib.invalidate_caches()
    return ok, " ".join((r.stdout + r.stderr).strip().splitlines()[-3:])[:300]
