# coding: utf-8
"""Amorceur de mise à jour de la coque PythonAnywhere.

Petit module AUTONOME (il n'importe rien de hub/) : même si une mise à jour casse hub/, il répond encore
et permet d'en envoyer une autre ou de revenir en arrière. Il s'intercale devant l'application WSGI :

    POST /api/update            corps = zip du dossier pa/  -> remplace pa/ d'un bloc (atomique) puis recharge
    GET  /api/update/status     version chargée / sur le disque
    POST /api/update/rollback   revient à la version précédente puis recharge

Sécurité : chaque appel est signé (HMAC-SHA256 avec UPDATE_SECRET du .env, horodatage ±5 min, jamais rejouable)
et limité en essais. Sans UPDATE_SECRET (32 caractères mini), tout est désactivé.

Déroulé d'une mise à jour : le zip est dézippé à côté (pa.new), vérifié (fichiers indispensables, syntaxe,
import à blanc de l'application et ouverture d'une copie de la vraie base avec le nouveau code, dans un sous-processus), puis pa -> pa.prev et pa.new -> pa. data/ et .env
sont conservés ; la base est sauvegardée avant (pa.backups/). Le rechargement part APRÈS l'envoi de la réponse.
"""
import glob
import hashlib
import hmac
import io
import json
import os
import posixpath
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

__version__ = "1.1.0"

MAX_ZIP = 25 * 1024 * 1024          # taille max du zip reçu
MAX_UNPACKED = 80 * 1024 * 1024     # taille max une fois décompressé
MAX_FILES = 3000
SKEW = 300                          # écart d'horloge toléré (secondes)
KEEP_BACKUPS = 5
LOG_MAX = 200_000
REQUIRED = ("hub/__init__.py", "wsgi.py", "updater.py")   # updater.py : sinon on se coupe l'accès pour toujours

_SEEN = {}     # signature -> expiration (anti-rejeu)
_FAILS = {}    # ip -> [nombre, fin de fenêtre]


class UpdateError(Exception):
    def __init__(self, code, detail="", status=400):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail, self.status = code, detail, status


# ── Réglages (relus à chaque appel : un .env remplacé par une mise à jour s'applique tout de suite) ──

def _parse_env(path):
    values = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                values[key.strip()] = val
    except OSError:
        pass
    return values


def _setting(project, key):
    return os.environ.get(key) or _parse_env(os.path.join(project, ".env")).get(key, "")


def sign(secret, method, path, ts, body_sha):
    msg = f"{method.upper()}\n{path}\n{ts}\n{body_sha}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


# ── Outils fichiers ─────────────────────────────────────────────────────

def _tail(text, n=3):
    lines = [l.strip() for l in (text or "").strip().splitlines() if l.strip()]
    return " | ".join(lines[-n:])[:500]


def _log(project, msg):
    path = project + ".update.log"
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
            with open(path, "rb") as f:
                data = f.read()[-LOG_MAX // 2:]
            with open(path, "wb") as f:
                f.write(data)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def info(project):
    """Ce qu'on sait de la version installée (écrit par la dernière mise à jour)."""
    try:
        with open(os.path.join(project, ".update-info.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _skip(rel):
    parts = rel.split("/")
    return (parts[0] in ("data", ".git") or "__pycache__" in parts
            or rel.endswith((".pyc", ".pyo", ".swp", ".swo")) or parts[-1] == ".update-info.json")


def _extract(data, dest):
    """Dézippe `data` dans `dest` en refusant tout ce qui sort du dossier. Retourne (fichiers écrits, ignorés)."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UpdateError("bad_zip")
    infos = [i for i in zf.infolist() if not i.filename.endswith("/")]
    if not infos:
        raise UpdateError("empty_zip")
    if len(infos) > MAX_FILES:
        raise UpdateError("too_many_files")
    if sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise UpdateError("too_big")
    names = [i.filename.replace("\\", "/") for i in infos]
    firsts = {n.split("/", 1)[0] for n in names}
    strip = len(firsts) == 1 and all("/" in n for n in names) and "hub/__init__.py" not in names
    os.makedirs(dest)
    written, skipped, total = 0, [], 0
    for i, name in zip(infos, names):
        if (i.external_attr >> 16) & 0o170000 == 0o120000:
            raise UpdateError("symlink_refused", name)
        rel = posixpath.normpath(name.split("/", 1)[1] if strip else name)
        if rel.startswith(("/", "../")) or rel == ".." or ":" in rel.split("/")[0]:
            raise UpdateError("unsafe_path", name)
        if _skip(rel):
            skipped.append(rel)
            continue
        target = os.path.join(dest, *rel.split("/"))
        if os.path.commonpath([os.path.realpath(dest), os.path.realpath(target)]) != os.path.realpath(dest):
            raise UpdateError("unsafe_path", name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with zf.open(i) as src, open(target, "wb") as out:
            while True:
                chunk = src.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UNPACKED:
                    raise UpdateError("too_big")
                out.write(chunk)
        os.chmod(target, 0o755 if (i.external_attr >> 16) & 0o111 else 0o644)
        written += 1
    return written, skipped


def _python():
    for cand in (os.path.join(sys.prefix, "bin", "python3"), os.path.join(sys.prefix, "bin", "python"),
                 shutil.which("python3") or ""):
        if cand and os.path.isfile(cand):
            return cand
    return None


def _smoke(new, project):
    """Importe l'application neuve dans un sous-processus et ouvre une COPIE de la vraie base avec le nouveau code
    (les migrations s'y jouent d'abord) : détecte presque toutes les casses avant de toucher à quoi que ce soit."""
    py = _python()
    if not py:
        return False
    tmp = tempfile.mkdtemp(prefix="hubsmoke")
    data = os.path.join(tmp, "data")
    os.makedirs(data)
    live = os.path.join(project, "data", "hub.sqlite")
    if os.path.isfile(live):
        try:
            src = sqlite3.connect(f"file:{live}?mode=ro", uri=True)
            dst = sqlite3.connect(os.path.join(data, "hub.sqlite"))
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
        except sqlite3.Error:
            pass
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "PYTHONPATH": new,
           "HUB_DATA_DIR": data, "HUB_ENV_FILE": os.path.join(new, ".env"),
           "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
    code = ("from hub import create_app\ncreate_app()\n"
            "try:\n    from hub import db\nexcept ImportError:\n    db = None\n"
            "if db is not None:\n    db.connect().close()\n")
    try:
        r = subprocess.run([py, "-c", code], cwd=new, env=env, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise UpdateError("smoke_timeout")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if r.returncode != 0:
        raise UpdateError("smoke_failed", _tail(r.stderr))
    return True


def _validate(new, project):
    for rel in REQUIRED:
        if not os.path.isfile(os.path.join(new, *rel.split("/"))):
            raise UpdateError("missing_file", rel)
    for root, _dirs, files in os.walk(new):
        for fn in files:
            if fn.endswith(".py"):
                path = os.path.join(root, fn)
                with open(path, "rb") as f:
                    source = f.read()
                try:
                    compile(source, path, "exec", dont_inherit=True)       # syntaxe seulement, rien n'est exécuté
                except (SyntaxError, ValueError) as e:
                    raise UpdateError("syntax_error", f"{os.path.relpath(path, new)} : {e}")
    cur_env = os.path.join(project, ".env")
    new_env = os.path.join(new, ".env")
    if os.path.isfile(new_env):
        if len(_parse_env(new_env).get("UPDATE_SECRET", "")) < 32:
            raise UpdateError("update_secret_missing", "le .env du zip n'a pas d'UPDATE_SECRET : plus aucune mise à jour possible ensuite")
        os.chmod(new_env, 0o600)
    elif os.path.isfile(cur_env):
        shutil.copy2(cur_env, new_env)             # le zip n'a pas de .env : on garde l'actuel
        os.chmod(new_env, 0o600)
    return _smoke(new, project)


def _backup_db(project):
    db = os.path.join(project, "data", "hub.sqlite")
    if not os.path.isfile(db):
        return False
    folder = project + ".backups"
    try:
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, time.strftime("hub-%Y%m%d-%H%M%S.sqlite"))
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        dst = sqlite3.connect(dest)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        for old in sorted(glob.glob(os.path.join(folder, "hub-*.sqlite")))[:-KEEP_BACKUPS]:
            os.remove(old)
        return True
    except (OSError, sqlite3.Error):
        return False


def _swap(project, new):
    prev = project + ".prev"
    shutil.rmtree(prev, ignore_errors=True)
    os.rename(project, prev)
    try:
        os.rename(new, project)
        data = os.path.join(prev, "data")
        if os.path.isdir(data):
            os.rename(data, os.path.join(project, "data"))   # les données suivent toujours la version active
    except OSError:
        shutil.rmtree(project, ignore_errors=True)
        os.rename(prev, project)                              # on remet tout comme avant
        raise


def rollback(project, reason=""):
    """pa.prev redevient pa (les données restent). False s'il n'y a pas de version précédente."""
    project = os.path.realpath(project)
    prev, failed = project + ".prev", project + ".failed"
    if not os.path.isdir(prev):
        return False
    shutil.rmtree(failed, ignore_errors=True)
    if os.path.isdir(project):
        os.rename(project, failed)
    os.rename(prev, project)
    data = os.path.join(failed, "data")
    if os.path.isdir(data) and not os.path.exists(os.path.join(project, "data")):
        os.rename(data, os.path.join(project, "data"))
    _log(project, f"retour à la version précédente ({reason or 'demandé'})")
    return True


# ── Rechargement ────────────────────────────────────────────────────────

def wsgi_file(project):
    forced = _setting(project, "UPDATE_WSGI_FILE")
    if forced:
        return forced
    found = sorted(glob.glob("/var/www/*_wsgi.py"))
    return found[0] if found else None


def reload_plan(project):
    if wsgi_file(project):
        return "touch"
    try:
        import uwsgi  # noqa: F401
        return "uwsgi"
    except ImportError:
        return "kill"


def reload_now(project):
    """Tue l'ancien processus pour que le nouveau charge le nouveau code (touch du fichier WSGI = bouton Reload)."""
    path = wsgi_file(project)
    if path:
        try:
            os.utime(path, None)
            return "touch"
        except OSError:
            pass
    try:
        import uwsgi
        uwsgi.reload()
        return "uwsgi"
    except Exception:                                          # noqa: BLE001
        pass
    os.kill(os.getpid(), signal.SIGTERM)
    return "kill"


class _Reply:
    """Corps de réponse dont close() (appelé après l'envoi) lance le rechargement."""

    def __init__(self, body, after=None):
        self.body, self.after = body, after

    def __iter__(self):
        yield self.body

    def close(self):
        if self.after:
            try:
                self.after()
            except Exception:                                  # noqa: BLE001
                pass


# ── Le middleware ───────────────────────────────────────────────────────

class Updater:
    def __init__(self, app, project=None, reload_fn=None):
        self.app = app
        self.project = os.path.realpath(project or os.path.dirname(os.path.abspath(__file__)))
        self.reload_fn = reload_fn or reload_now
        self.lock = threading.Lock()
        self.loaded = info(self.project).get("sha256", "")
        self.started = time.time()

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/api/update" or path.startswith("/api/update/"):
            return self.handle(environ, start_response)
        if self.lock.locked():                                 # échange de dossiers en cours : quelques millisecondes
            return self._json(start_response, 503, {"error": "update_in_progress"}, [("Retry-After", "2")])
        return self.app(environ, start_response)

    @staticmethod
    def _json(start_response, status, data, extra=(), after=None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        start_response(f"{status} X", [("Content-Type", "application/json; charset=utf-8"),
                                       ("Content-Length", str(len(body))), ("Cache-Control", "no-store")] + list(extra))
        return _Reply(body, after)

    def _fail(self, ip):
        now = time.time()
        row = _FAILS.get(ip)
        if not row or row[1] < now:
            row = _FAILS[ip] = [0, now + 600]
        row[0] += 1

    def _throttled(self, ip):
        row = _FAILS.get(ip)
        return bool(row and row[1] >= time.time() and row[0] >= 10)

    def handle(self, environ, start_response):
        send = lambda status, data, **kw: self._json(start_response, status, data, **kw)   # noqa: E731
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "").rstrip("/")
        ip = (environ.get("HTTP_X_REAL_IP") or environ.get("REMOTE_ADDR") or "?")[:64]
        routes = {("POST", "/api/update"), ("GET", "/api/update/status"), ("POST", "/api/update/rollback")}
        if (method, path) not in routes:
            return send(405, {"error": "method_not_allowed"})
        if self._throttled(ip):
            return send(429, {"error": "too_many_attempts"})
        secret = _setting(self.project, "UPDATE_SECRET")
        if len(secret) < 32:
            return send(503, {"error": "update_disabled"})
        ts = environ.get("HTTP_X_UPDATE_TIME", "")
        sig = environ.get("HTTP_X_UPDATE_SIGNATURE", "")
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_ZIP:
            return send(413, {"error": "too_big"})
        if not ts.isdigit() or abs(time.time() - int(ts)) > SKEW or len(sig) != 64:
            self._fail(ip)
            return send(401, {"error": "unauthorized"})
        body = environ["wsgi.input"].read(length) if length else b""
        good = sign(secret, method, path, ts, hashlib.sha256(body).hexdigest())
        now = time.time()
        for k in [k for k, exp in _SEEN.items() if exp < now]:
            del _SEEN[k]
        if not hmac.compare_digest(sig.lower(), good) or sig.lower() in _SEEN:
            self._fail(ip)
            return send(401, {"error": "unauthorized"})
        _SEEN[sig.lower()] = now + 2 * SKEW
        try:
            if path == "/api/update/status":
                return send(200, self.status())
            if path == "/api/update/rollback":
                return self.do_rollback(send, ip)
            return self.do_update(send, body, ip)
        except UpdateError as e:
            _log(self.project, f"refusé ({ip}) : {e}")
            return send(e.status, {"error": e.code, "detail": e.detail})

    def status(self):
        disk = info(self.project)
        return {"updater": __version__, "loaded": self.loaded, "disk": disk.get("sha256", ""),
                "at": disk.get("at", 0), "files": disk.get("files", 0), "has_previous": os.path.isdir(self.project + ".prev"),
                "pid": os.getpid(), "started": int(self.started), "reload": reload_plan(self.project),
                "python": sys.version.split()[0]}

    def _after(self):
        return lambda: self.reload_fn(self.project)

    def do_update(self, send, body, ip):
        sha = hashlib.sha256(body).hexdigest()
        if not self.lock.acquire(blocking=False):
            raise UpdateError("busy", status=409)
        new = self.project + ".new"
        try:
            shutil.rmtree(new, ignore_errors=True)
            try:
                written, skipped = _extract(body, new)
                smoke = _validate(new, self.project)
                with open(os.path.join(new, ".update-info.json"), "w", encoding="utf-8") as f:
                    json.dump({"sha256": sha, "at": int(time.time()), "files": written, "updater": __version__,
                               "previous": info(self.project).get("sha256", "")}, f)
                backup = _backup_db(self.project)
                _swap(self.project, new)
            except UpdateError:
                shutil.rmtree(new, ignore_errors=True)
                raise
            except OSError as e:
                shutil.rmtree(new, ignore_errors=True)
                raise UpdateError("write_failed", str(e), 500)
        finally:
            self.lock.release()
        _log(self.project, f"mise à jour ok sha={sha[:12]} fichiers={written} ignorés={len(skipped)} depuis {ip}")
        return send(200, {"ok": True, "sha256": sha, "files": written, "skipped": skipped, "backup": backup,
                          "smoke_test": smoke, "reload": reload_plan(self.project)}, after=self._after())

    def do_rollback(self, send, ip):
        if not self.lock.acquire(blocking=False):
            raise UpdateError("busy", status=409)
        try:
            if not rollback(self.project, f"demandé par {ip}"):
                raise UpdateError("no_previous", status=409)
        finally:
            self.lock.release()
        return send(200, {"ok": True, "now": info(self.project).get("sha256", ""), "reload": reload_plan(self.project)},
                    after=self._after())


def wrap(app, project=None, reload_fn=None):
    return Updater(app, project, reload_fn)
