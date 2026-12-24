#!/usr/bin/env python3
"""check_usb.py — superviseur de la clé du site.

Tourne en root (site-mount.service). En boucle :
  1. cherche une clé USB (ext4) qui contient le fichier « site-version » ;
  2. la monte sur /srv/site (après e2fsck -p) ;
  3. synchronise les fichiers système et les dépendances Python d'après
     site-version (versions seulement, pas de sha256) ;
  4. démarre site-server.service (utilisateur « site », pas root) ;
  5. surveille la clé : si elle disparaît, arrête le site et démonte.

Mode installation (appelé par install.sh) :
  check_usb.py --sync-from <racine de la clé>
"""
from __future__ import annotations

import json
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

__version__ = "1.4.0"  # doit correspondre à system["check_usb.py"] dans site-version

MOUNT = Path("/srv/site")
MARKER = "site-version"
STATE_DIR = Path("/var/lib/site")
STATE_FILE = STATE_DIR / MARKER          # copie « installée » pour comparer
INSTALL_DIR = Path("/usr/local/lib/site")
UNIT_DIR = Path("/etc/systemd/system")
CONF_FILE = Path("/etc/site/site.conf")
VENV = Path("/opt/site-venv")
VENV_PY = VENV / "bin" / "python"
SITE_USER = "site"
PROBE_BASE = Path("/run/site-probe")
PA_RUN = Path("/run/site-pa")             # échange avec le moniteur : demande du site, état écrit par root
FS_TYPES = ("ext4", "ext3", "ext2")      # il faut des permissions Unix
LOG_MAX = 1_000_000                       # taille max de log.txt (octets)
RETRY_FAIL = 60                           # secondes entre deux essais après une erreur
PROBE_RETRY = 30                          # secondes entre deux sondages d'une clé sans marqueur

# nom dans site-version["system"] -> (destination, mode, est une unité systemd, garder un .bak)
SYSTEM_FILES = {
    "check_usb.py": (INSTALL_DIR / "check_usb.py", 0o755, False, True),
    "site-mount.service": (UNIT_DIR / "site-mount.service", 0o644, True, False),
    "site-server.service": (UNIT_DIR / "site-server.service", 0o644, True, False),
    # terminal web et lecteur de journal du moniteur : programmes lancés sous d'autres comptes que « site »
    "term_bridge.py": (INSTALL_DIR / "term_bridge.py", 0o755, False, True),
    "term_rc.sh": (INSTALL_DIR / "term_rc.sh", 0o644, False, False),
    "log_bridge.py": (INSTALL_DIR / "log_bridge.py", 0o755, False, True),
    "site-term-admin.service": (UNIT_DIR / "site-term-admin.service", 0o644, True, False),
    "site-term-mod.service": (UNIT_DIR / "site-term-mod.service", 0o644, True, False),
    "site-logs.service": (UNIT_DIR / "site-logs.service", 0o644, True, False),
    # mise à jour de PythonAnywhere : programme (lancé par le service, en root) + service oneshot + déclencheur du moniteur
    "pa_push.py": (INSTALL_DIR / "pa_push.py", 0o755, False, True),
    "site-pa-push.service": (UNIT_DIR / "site-pa-push.service", 0o644, True, False),
    "site-pa-push.path": (UNIT_DIR / "site-pa-push.path", 0o644, True, False),
}

# Unités qui tournent indépendamment de la clé (activées au démarrage de la machine) et fichiers dont elles dépendent :
# quand l'un d'eux est mis à jour, l'unité est (ré)activée et relancée.
BRIDGE_UNITS = {
    "site-term-admin.service": ["site-term-admin.service"],
    "site-term-mod.service": ["site-term-mod.service"],
    "site-logs.service": ["site-logs.service"],
    "term_bridge.py": ["site-term-admin.service", "site-term-mod.service"],
    "term_rc.sh": [],                     # relu à chaque nouveau shell : rien à relancer
    "log_bridge.py": ["site-logs.service"],
    # le service d'envoi n'est jamais activé lui-même (lancé par le .path ou par check_usb) ; seul le .path veille en permanence
    "site-pa-push.path": ["site-pa-push.path"],
    "site-pa-push.service": [],
    "pa_push.py": [],                     # relu à chaque lancement : rien à relancer
}

PIP_ENV = {
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    "HOME": "/tmp",
    "LANG": "C.UTF-8",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "PIP_NO_CACHE_DIR": "1",
    "PYTHONUNBUFFERED": "1",
}

STOP = False
HINTED: set = set()


class PrepareError(Exception):
    """Erreur qui empêche de lancer le site (écrite dans log.txt)."""


class MountError(Exception):
    pass


# --------------------------------------------------------------------------
# Utilitaires
# --------------------------------------------------------------------------

def say(msg: str) -> None:
    print(f"[site] {msg}", flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def tail(text, n: int = 3) -> str:
    lines = [l.strip() for l in (text or "").strip().splitlines() if l.strip()]
    return " | ".join(lines[-n:])[:600]


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def keylog(root: Path, msg: str) -> None:
    """Ajoute une ligne à log.txt sur la clé (plafonné à ~1 Mo)."""
    path = root / "log.txt"
    try:
        if path.exists() and path.stat().st_size > LOG_MAX:
            data = path.read_bytes()[-LOG_MAX // 2:]
            nl = data.find(b"\n")
            path.write_bytes(data[nl + 1:] if nl >= 0 else data)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def warn(root: Path, msg: str) -> None:
    say(f"attention : {msg}")
    keylog(root, f"ATTENTION : {msg}")


def load_conf() -> dict:
    conf = {"ALLOW_LOOP": "0", "POLL_SECONDS": "5"}
    try:
        for line in CONF_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip()
    except OSError:
        pass
    return conf


def _stop(signum, frame) -> None:
    global STOP
    STOP = True


def sleep(seconds: float) -> None:
    end = time.time() + seconds
    while not STOP and time.time() < end:
        time.sleep(min(1.0, max(0.0, end - time.time())))


# --------------------------------------------------------------------------
# Détection et montage de la clé
# --------------------------------------------------------------------------

def _unescape(s: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def mountinfo() -> list:
    """[(point de montage, type fs, source)]"""
    res = []
    try:
        lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return res
    for line in lines:
        left, _, right = line.partition(" - ")
        lf, rf = left.split(), right.split()
        if len(lf) >= 5 and len(rf) >= 2:
            res.append((_unescape(lf[4]), rf[0], _unescape(rf[1])))
    return res


def _truthy(v) -> bool:
    return v in (True, 1, "1", "true")


def list_candidates(allow_loop: bool) -> list:
    """Partitions ext4 de supports amovibles/USB (+ loop si ALLOW_LOOP, pour tester)."""
    try:
        r = run(["lsblk", "-J", "-o", "PATH,TYPE,FSTYPE,LABEL,UUID,RM,TRAN,HOTPLUG"])
    except OSError:
        return []
    if r.returncode != 0:
        return []
    try:
        tree = json.loads(r.stdout)
    except ValueError:
        return []
    out = []

    def walk(nodes, parent_removable: bool, parent_loop: bool) -> None:
        for n in nodes:
            removable = (parent_removable or _truthy(n.get("rm"))
                         or _truthy(n.get("hotplug")) or n.get("tran") == "usb")
            is_loop = parent_loop or n.get("type") == "loop"
            if (n.get("fstype") in FS_TYPES and n.get("path")
                    and (removable or (is_loop and allow_loop))):
                out.append(n)
            walk(n.get("children") or [], removable, is_loop)

    walk(tree.get("blockdevices") or [], False, False)
    return out


def probe(dev: dict) -> bool:
    """Monte la partition en lecture seule (sans toucher au journal) et cherche le marqueur."""
    PROBE_BASE.mkdir(parents=True, exist_ok=True)
    mp = PROBE_BASE / re.sub(r"[^A-Za-z0-9]+", "_", dev["path"]).strip("_")
    mp.mkdir(exist_ok=True)
    r = run(["mount", "-t", dev["fstype"], "-o", "ro,noload,nosuid,nodev,noexec",
             dev["path"], str(mp)])
    if r.returncode != 0:
        try:
            mp.rmdir()
        except OSError:
            pass
        return False
    try:
        data = json.loads((mp / MARKER).read_text(encoding="utf-8"))
        return isinstance(data, dict) and "site" in data
    except (OSError, ValueError):
        return False
    finally:
        run(["umount", str(mp)])
        try:
            mp.rmdir()
        except OSError:
            pass


def find_key(allow_loop: bool, seen: dict):
    now = time.time()
    mounted = {os.path.realpath(src): mp for mp, _, src in mountinfo()}
    cands = list_candidates(allow_loop)
    paths = {c["path"] for c in cands}
    for k in list(seen):
        if k[0] not in paths:
            del seen[k]
    for c in cands:
        key = (c["path"], c.get("uuid") or "")
        real = os.path.realpath(c["path"])
        if real in mounted:
            mp = mounted[real]
            if (mp != str(MOUNT) and (Path(mp) / MARKER).is_file()
                    and c["path"] not in HINTED):
                HINTED.add(c["path"])
                say(f"clé du site trouvée mais déjà montée sur {mp} : démonte-la, "
                    f"le service la remontera sur {MOUNT}")
            continue
        st = seen.get(key)
        if st and (st["bad"] or now - st["t"] < PROBE_RETRY):
            continue
        if probe(c):
            return c
        seen[key] = {"t": now, "bad": False}
    return None


def adopt_mounted():
    """Si /srv/site est déjà monté (redémarrage du service), on le reprend."""
    for mp, fs, src in mountinfo():
        if mp == str(MOUNT):
            return {"path": src, "fstype": fs}
    return None


def mount_key(dev: dict) -> None:
    r = run(["e2fsck", "-p", dev["path"]])
    if r.returncode & ~3:  # bits 4+ : erreurs non corrigées / erreur d'exécution
        raise MountError("e2fsck : " + tail(r.stdout + "\n" + r.stderr))
    MOUNT.mkdir(parents=True, exist_ok=True)
    r = run(["mount", "-t", dev["fstype"], "-o", "rw,noatime,nosuid,nodev,errors=remount-ro",
             dev["path"], str(MOUNT)])
    if r.returncode != 0:
        raise MountError(tail(r.stderr))


def umount_key() -> None:
    if run(["umount", str(MOUNT)]).returncode != 0:
        run(["umount", "-l", str(MOUNT)])


def key_alive(dev: dict) -> bool:
    try:
        return (os.path.exists(dev["path"]) and os.path.ismount(MOUNT)
                and (MOUNT / MARKER).exists())
    except OSError:
        return False


def ensure_pa_channel() -> None:
    """Dossier d'échange pour la mise à jour de PythonAnywhere : le site y dépose « request », root y écrit « status.json ».
    Bit sticky (1770) : le site peut créer sa demande mais ne peut ni remplacer ni effacer les fichiers de root."""
    try:
        gid = pwd.getpwnam(SITE_USER).pw_gid
    except KeyError:
        return
    try:
        PA_RUN.mkdir(parents=True, exist_ok=True)
        os.chown(PA_RUN, 0, gid)
        os.chmod(PA_RUN, 0o1770)
    except OSError as e:
        say(f"dossier {PA_RUN} : {e}")


def pa_auto() -> None:
    """Après le démarrage du site : envoi de pa/ à PythonAnywhere si sa version (« pa.version » de site-version) a changé.
    Sans attendre : le service décide, journalise et réessaie tout seul si le réseau manque."""
    if (UNIT_DIR / "site-pa-push.service").exists():
        r = run(["systemctl", "start", "--no-block", "site-pa-push.service"])
        if r.returncode != 0:
            say(f"site-pa-push : {tail(r.stderr)}")


def ctl(action: str) -> None:
    r = run(["systemctl", action, "site-server.service"])
    if r.returncode != 0:
        say(f"systemctl {action} site-server : {tail(r.stderr)}")


# --------------------------------------------------------------------------
# Lecture / écriture de site-version
# --------------------------------------------------------------------------

def load_key_version(root: Path) -> dict:
    try:
        data = json.loads((root / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PrepareError(f"{MARKER} illisible : {e}")
    if not isinstance(data, dict) or "site" not in data:
        raise PrepareError(f"{MARKER} invalide (clé « site » manquante)")
    return data


def load_installed() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_installed(iv: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".new")
    tmp.write_text(json.dumps(iv, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def site_ids():
    try:
        p = pwd.getpwnam(SITE_USER)
    except KeyError:
        raise PrepareError(f"utilisateur « {SITE_USER} » absent : lance system/install.sh")
    return p.pw_uid, p.pw_gid


# --------------------------------------------------------------------------
# Propriétaires : tout ce que root exécute reste à root
# --------------------------------------------------------------------------

def fix_root_owned(root: Path) -> None:
    os.chown(root, 0, 0)
    os.chmod(root, 0o755)
    for p in (root / MARKER, root / "log.txt"):
        if p.is_file() and not p.is_symlink():
            os.chown(p, 0, 0)
            os.chmod(p, 0o644)
    sd = root / "system"
    if sd.is_dir() and not sd.is_symlink():
        os.chown(sd, 0, 0)
        os.chmod(sd, 0o755)
        for p in sd.rglob("*"):
            if p.is_symlink():
                continue
            os.chown(p, 0, 0)
            if p.is_dir():
                os.chmod(p, 0o755)
            else:
                os.chmod(p, 0o755 if p.suffix == ".sh" else 0o644)


def lock_pa(root: Path) -> None:
    """pa/ (code envoyé à PythonAnywhere + ses secrets) : à root, jamais modifiable par le site, .env illisible pour lui.
    Exception : pa/lang (sauf pa/lang/en, la source) reste au compte « site », qui y écrit les traductions du service
    « traduction ». Ce ne sont que des textes (JSON) : le code et les secrets de pa/ restent à root."""
    pa = root / "pa"
    if not pa.is_dir() or pa.is_symlink():
        return
    for p in [pa, *pa.rglob("*")]:
        if p.is_symlink():
            continue
        os.chown(p, 0, 0)
        os.chmod(p, (p.stat().st_mode & 0o7777) & ~0o022)
    lang = pa / "lang"
    if lang.is_dir() and not lang.is_symlink():
        uid, gid = site_ids()
        for p in [lang, *lang.rglob("*")]:
            if p.is_symlink() or p.relative_to(lang).parts[:1] == ("en",):
                continue
            os.chown(p, uid, gid)
            os.chmod(p, ((p.stat().st_mode & 0o7777) & ~0o022) | 0o200)
    env = pa / ".env"
    if env.is_file() and not env.is_symlink():
        os.chmod(env, 0o600)


def fix_site_owner(root: Path, kv: dict, iv: dict) -> None:
    uid, gid = site_ids()
    sd = root / "site"
    if not sd.is_dir():
        raise PrepareError(f"dossier {sd} introuvable sur la clé")
    cur = str((kv.get("site") or {}).get("version", ""))
    site_iv = iv.setdefault("site", {})
    if sd.stat().st_uid != uid or site_iv.get("version") != cur:
        say("propriétaire de site/ : mise en conformité…")
        r = run(["chown", "-hR", f"{uid}:{gid}", str(sd)])
        if r.returncode != 0:
            raise PrepareError("chown de site/ impossible : " + tail(r.stderr))
        site_iv["version"] = cur


# --------------------------------------------------------------------------
# Synchronisation des fichiers système
# --------------------------------------------------------------------------

def install_file(src: Path, dest: Path, mode: int, backup: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".new")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    os.chown(tmp, 0, 0)
    if backup and dest.exists():
        shutil.copy2(dest, dest.with_name(dest.name + ".bak"))
    os.replace(tmp, dest)


def sync_system(root: Path, kv: dict, iv: dict) -> bool:
    """Installe les fichiers système dont la version diffère. True si check_usb.py a changé."""
    wanted = kv.get("system") or {}
    have = iv.setdefault("system", {})
    reload_needed = False
    self_updated = False
    restart_units: list = []
    for name, ver in wanted.items():
        if name.startswith("_"):
            continue
        if name not in SYSTEM_FILES:
            warn(root, f"« {name} » listé dans {MARKER} mais inconnu du script (ignoré)")
            continue
        dest, mode, is_unit, backup = SYSTEM_FILES[name]
        ver = str(ver)
        if have.get(name) == ver and dest.exists():
            continue
        src = root / "system" / name
        if src.is_symlink() or not src.is_file():
            raise PrepareError(f"system/{name} listé dans {MARKER} mais absent de la clé")
        if name.endswith(".py"):
            try:
                compile(src.read_text(encoding="utf-8"), str(src), "exec")
            except SyntaxError as e:
                raise PrepareError(f"system/{name} contient une erreur de syntaxe : {e}")
        install_file(src, dest, mode, backup)
        have[name] = ver
        say(f"mis à jour : {name} → {ver}")
        reload_needed = reload_needed or is_unit
        self_updated = self_updated or name == "check_usb.py"
        for unit in BRIDGE_UNITS.get(name, []):
            if unit not in restart_units:
                restart_units.append(unit)
    if reload_needed:
        run(["systemctl", "daemon-reload"])
    for unit in restart_units:
        # enable : démarre avec la machine, sans attendre la clé ; restart : prend la nouvelle version (ou démarre)
        run(["systemctl", "enable", unit])
        r = run(["systemctl", "restart", unit])
        if r.returncode != 0:
            say(f"{unit} : démarrage impossible ({tail(r.stderr)}) — les comptes Unix existent-ils ? (install.sh les crée)")
    return self_updated


# --------------------------------------------------------------------------
# Paquets système (site-version : dependencies > apt)
# --------------------------------------------------------------------------

APT_NAME = re.compile(r"[a-z0-9][a-z0-9+.-]*[a-z0-9+]")     # ni option, ni « paquet- » (suppression)
APT_ENV = {"PATH": PIP_ENV["PATH"], "HOME": "/root", "LANG": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"}


def apt_missing(names: list) -> list:
    r = run(["dpkg-query", "-W", "-f=${Package} ${db:Status-Status}\n", *names])     # code 1 si un paquet est inconnu
    have = {line.split()[0] for line in r.stdout.splitlines() if line.endswith(" installed")}
    return [n for n in names if n not in have]


def apt(args: list):
    cmd = ["apt-get", "-o", "DPkg::Lock::Timeout=300", "-o", "Dpkg::Options::=--force-confold", *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=APT_ENV, timeout=1800)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "délai dépassé")


def sync_apt(root: Path, kv: dict) -> None:
    """Installe les paquets manquants. Un échec (pas de réseau…) n'empêche pas le site de démarrer."""
    wanted = (kv.get("dependencies") or {}).get("apt") or []
    if not wanted or not shutil.which("apt-get"):
        return
    names = [n for n in wanted if isinstance(n, str) and APT_NAME.fullmatch(n)]
    if len(names) != len(wanted):
        warn(root, f"{MARKER} : nom de paquet apt invalide (ignoré)")
    missing = apt_missing(names) if names else []
    if not missing:
        return
    say("paquets système à installer : " + " ".join(missing) + " (peut durer plusieurs minutes, ne pas éteindre)")
    apt(["update"])
    r = apt(["install", "-y", "--no-remove", *missing])
    if r.returncode != 0:
        warn(root, "paquets système non installés (nouvel essai au prochain montage) : " + tail(r.stderr or r.stdout))
        return
    if "nginx" in missing:                       # le site lance le sien : couper celui du système
        run(["systemctl", "disable", "--now", "nginx.service"])
    say("paquets système installés")


# --------------------------------------------------------------------------
# Venv et dépendances Python (pip tourne sous l'utilisateur « site »)
# --------------------------------------------------------------------------

def pip(args, timeout: int = 900):
    cmd = ["runuser", "-u", SITE_USER, "--", str(VENV_PY), "-m", "pip", *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=PIP_ENV, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PrepareError("pip : délai dépassé")


def ensure_venv() -> None:
    uid, gid = site_ids()
    if VENV_PY.exists() and run([str(VENV_PY), "-c", "import sys"]).returncode == 0:
        return
    say("création du venv Python…")
    shutil.rmtree(VENV, ignore_errors=True)
    r = run([sys.executable, "-m", "venv", str(VENV)])
    if r.returncode != 0:
        raise PrepareError("création du venv impossible : " + tail(r.stderr)
                           + " (paquet python3-venv installé ?)")
    run(["chown", "-hR", f"{uid}:{gid}", str(VENV)])


def pip_installed() -> dict:
    r = pip(["list", "--format=json"])
    if r.returncode != 0:
        raise PrepareError("pip list a échoué : " + tail(r.stderr))
    try:
        return {norm(p["name"]): p["version"] for p in json.loads(r.stdout)}
    except (ValueError, KeyError):
        raise PrepareError("pip list : sortie illisible")


def pip_install(args) -> None:
    r = pip(["install", "--no-cache-dir", "--retries", "1", "--timeout", "15", *args])
    if r.returncode != 0:
        raise PrepareError(f"pip install {' '.join(args)} a échoué : "
                           + tail(r.stderr or r.stdout))


def sync_dependencies(root: Path, kv: dict, iv: dict) -> None:
    deps = kv.get("dependencies") or {}
    pinned = {norm(k): (k, str(v)) for k, v in (deps.get("pip") or {}).items()
              if not k.startswith("_")}
    latest = [p for p in (deps.get("pip-latest") or []) if isinstance(p, str)]
    bank = str(deps.get("bank_version", ""))
    have = iv.setdefault("dependencies", {})

    ensure_venv()
    installed = pip_installed()
    mismatch = [o for n, (o, v) in pinned.items() if installed.get(n) != v]
    if mismatch or have.get("bank_version") != bank:
        specs = [f"{o}=={v}" for o, v in pinned.values()]
        if specs:
            say(f"dépendances : installation de {len(specs)} paquet(s)…")
            pip_install(specs)
        have["bank_version"] = bank

    # Paquets « toujours la dernière version » (ex. yt-dlp, mis à jour aussi depuis le site)
    for pkg in latest:
        try:
            say(f"{pkg} : dernière version…")
            pip_install(["-U", pkg])
        except PrepareError as e:
            if norm(pkg) in pip_installed():
                warn(root, f"{pkg} : mise à jour impossible, version existante conservée ({e})")
            else:
                raise


# --------------------------------------------------------------------------
# Préparation complète
# --------------------------------------------------------------------------

def prepare(root: Path, real: bool) -> bool:
    """Retourne True si check_usb.py doit se relancer (il vient d'être mis à jour)."""
    if real:
        fix_root_owned(root)
        lock_pa(root)
    kv = load_key_version(root)
    iv = load_installed()
    if real and not (root / "site" / "start_server.py").is_file():
        raise PrepareError("site/start_server.py introuvable sur la clé")
    need_exec = sync_system(root, kv, iv)
    save_installed(iv)
    if not (need_exec and real):      # sinon la nouvelle version du script s'en charge après sa relance
        sync_apt(root, kv)
    sync_dependencies(root, kv, iv)
    if real:
        fix_site_owner(root, kv, iv)
    save_installed(iv)
    return need_exec and real


def sync_only(root: Path) -> int:
    try:
        prepare(root, False)
    except (PrepareError, OSError) as e:
        say(f"ERREUR : {e}")
        return 1
    say("synchronisation terminée")
    return 0


def run_session(dev: dict) -> None:
    last_err = None
    ready = False
    need_exec = False
    while not STOP and key_alive(dev):
        try:
            need_exec = prepare(MOUNT, True)
            ready = True
            break
        except (PrepareError, OSError) as e:
            msg = str(e)
            say(f"ERREUR : {msg} — le site n'est pas lancé (nouvel essai dans {RETRY_FAIL} s)")
            if msg != last_err:
                keylog(MOUNT, f"ERREUR : {msg}")
                last_err = msg
            sleep(RETRY_FAIL)
    if ready and not STOP and key_alive(dev):
        if need_exec:
            say("check_usb.py mis à jour : relance")
            dest = SYSTEM_FILES["check_usb.py"][0]
            os.execv(sys.executable, [sys.executable, str(dest)])
        say("démarrage du site")
        ctl("start")
        pa_auto()
        while not STOP and key_alive(dev):
            sleep(2)
    if not STOP:
        say("clé retirée : arrêt du site")
        ctl("stop")
        umount_key()


def main() -> int:
    if os.geteuid() != 0:
        print("check_usb.py doit tourner en root", file=sys.stderr)
        return 1
    if len(sys.argv) >= 3 and sys.argv[1] == "--sync-from":
        return sync_only(Path(sys.argv[2]))
    if len(sys.argv) >= 2 and sys.argv[1] == "--version":
        print(__version__)
        return 0

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    ensure_pa_channel()
    cfg = load_conf()
    try:
        poll = max(1, int(cfg.get("POLL_SECONDS", "5")))
    except ValueError:
        poll = 5
    allow_loop = cfg.get("ALLOW_LOOP") == "1"
    seen: dict = {}
    waiting_said = False
    say(f"check_usb.py {__version__} démarré")

    while not STOP:
        dev = adopt_mounted()
        if dev is None:
            dev = find_key(allow_loop, seen)
            if dev is None:
                if not waiting_said:
                    say("en attente de la clé du site (USB ext4 contenant « site-version »)…")
                    waiting_said = True
                sleep(poll)
                continue
            say(f"clé trouvée : {dev['path']}")
            try:
                mount_key(dev)
            except MountError as e:
                say(f"échec du montage de {dev['path']} : {e}")
                seen[(dev["path"], dev.get("uuid") or "")] = {"t": time.time(), "bad": True}
                continue
        waiting_said = False
        run_session(dev)

    if os.path.ismount(MOUNT):
        umount_key()
    return 0


if __name__ == "__main__":
    sys.exit(main())
