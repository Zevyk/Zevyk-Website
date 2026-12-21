#!/usr/bin/env python3
"""pa_push.py — envoie le dossier pa/ de la clé du site à PythonAnywhere (API /api/update).

À la main (n'importe quel PC où la clé est branchée) :

    python3 pa_push.py                 # zippe pa/ et l'envoie (rien si PythonAnywhere a déjà cette version)
    python3 pa_push.py --dry-run       # zippe, affiche le contenu et l'empreinte, n'envoie rien
    python3 pa_push.py --status        # version chargée / sur le disque côté PythonAnywhere
    python3 pa_push.py --rollback      # revient à la version précédente côté PythonAnywhere
    python3 pa_push.py --force         # envoie même si la version est identique

Sans option, il trouve tout seul : le dossier pa/ (à côté de system/), l'adresse (« pa.url » de site-version, sinon
PA_URL dans site/.env) et le secret (UPDATE_SECRET dans pa/.env). Surcharges : --key, --root, --url, variables PA_URL /
PA_UPDATE_SECRET, ou --secret-file. Aucune dépendance externe.

Sur le serveur (site-pa-push.service, en root, copie installée dans /usr/local/lib/site) :

    python3 pa_push.py --unit --key /srv/site

  - lancé par check_usb.py au démarrage du site : n'envoie que si « pa.version » de site-version diffère de la dernière
    version envoyée avec succès (/var/lib/site/site-version) ;
  - lancé par site-pa-push.path quand le moniteur dépose /run/site-pa/request : envoie toujours (PythonAnywhere ne
    remplace rien si l'empreinte est déjà la sienne).
  Ici l'adresse ne vient QUE de site-version (fichier de root) : un site compromis ne peut pas rediriger l'envoi.
  L'état (running / ok / uptodate / pending / error) est écrit dans /run/site-pa/status.json pour le moniteur.

Codes de sortie : 0 ok, 1 refusé ou en échec, 2 envoyé mais le nouveau code n'est pas (encore) chargé,
75 réseau injoignable (en mode --unit, systemd réessaie 5 minutes plus tard).
"""
import argparse
import hashlib
import hmac
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

__version__ = "1.1.0"  # doit correspondre à system["pa_push.py"] dans site-version

HERE = Path(__file__).resolve().parent
RUN_DIR = Path(os.environ.get("SITE_PA_DIR", "/run/site-pa"))
STATE_FILE = Path(os.environ.get("SITE_STATE_FILE", "/var/lib/site/site-version"))
LOG_MAX = 1_000_000
EX_TEMPFAIL = 75


def say(msg):
    print(f"[pa-push] {msg}", flush=True)


# ── Zip, signature, appels ──────────────────────────────────────────────

def _skip(rel):
    parts = rel.split("/")
    return (parts[0] in ("data", ".git") or "__pycache__" in parts
            or rel.endswith((".pyc", ".pyo", ".swp", ".swo")) or parts[-1] == ".update-info.json")


def build_zip(root):
    """Zip reproductible (ordre et dates fixes) : mêmes fichiers = même empreinte. Retourne (octets, noms)."""
    root = Path(root)
    # pas de lien symbolique : pa/lang est modifiable par le site, un lien ne doit pas faire partir un fichier de la machine
    names = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file() and not p.is_symlink())
    names = [n for n in names if not _skip(n)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in names:
            zi = zipfile.ZipInfo(n, (2020, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, (root / n).read_bytes())
    return buf.getvalue(), names


def sign(secret, method, path, ts, body_sha):         # même formule que pa/updater.py
    msg = f"{method.upper()}\n{path}\n{ts}\n{body_sha}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def parse_env(path):
    values = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                values[k.strip()] = v
    except OSError:
        pass
    return values


def call(url, secret, method, path, body=b"", timeout=30):
    """(code HTTP, JSON). Lève URLError/OSError si PythonAnywhere ne répond pas du tout."""
    ts = str(int(time.time()))
    headers = {"X-Update-Time": ts, "X-Update-Signature": sign(secret, method, path, ts, hashlib.sha256(body).hexdigest()),
               "User-Agent": f"pa-push/{__version__}", "Accept": "application/json"}
    if body:
        headers["Content-Type"] = "application/zip"
    req = urllib.request.Request(url.rstrip("/") + path, data=body if method == "POST" else None, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8") or "{}")
        except ValueError:
            return e.code, {"error": f"HTTP {e.code}"}


def wait_loaded(url, secret, sha, seconds=90):
    """Attend que le nouveau code tourne (loaded == empreinte envoyée). Les erreurs pendant le rechargement sont normales."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(3)
        try:
            status, d = call(url, secret, "GET", "/api/update/status", timeout=10)
        except (urllib.error.URLError, OSError, ValueError):
            continue
        if status == 200 and d.get("loaded") == sha:
            return d
    return None


def _result(state, msg, sha, code, transient=False):
    return {"state": state, "msg": msg, "sha": sha, "exit": code, "transient": transient}


def push(url, secret, root, force=False, wait=True, log=say):
    """Envoie pa/ et attend le rechargement. Retourne {state, msg, sha, exit, transient} ; ne lève rien d'attendu.
    state : ok | uptodate | pending (installé, pas encore chargé) | error."""
    data, names = build_zip(root)
    sha = hashlib.sha256(data).hexdigest()
    log(f"{len(names)} fichiers, {len(data) // 1024} Ko, empreinte {sha[:12]}")
    try:
        code, st = call(url, secret, "GET", "/api/update/status", timeout=15)
        if code == 401:
            return _result("error", "unauthorized (UPDATE_SECRET différent, ou horloge décalée)", sha, 1)
        if code == 200 and st.get("disk") == sha and not force:
            if st.get("loaded") == sha:
                log("PythonAnywhere a déjà cette version : rien à envoyer.")
                return _result("uptodate", "", sha, 0)
            log("Déjà installé côté PythonAnywhere : j'attends le rechargement (rien n'est renvoyé).")
            if wait and wait_loaded(url, secret, sha):
                return _result("ok", "", sha, 0)
            return _result("pending", "installé, pas encore chargé", sha, 2)
        code, d = call(url, secret, "POST", "/api/update", data, timeout=120)
    except (urllib.error.URLError, OSError) as e:
        return _result("error", f"network: {getattr(e, 'reason', e)}", sha, EX_TEMPFAIL, transient=True)
    except ValueError:
        return _result("error", "réponse illisible de PythonAnywhere", sha, 1)
    if code != 200:
        return _result("error", f"{d.get('error', '?')} {d.get('detail', '')}".strip(), sha, 1)
    log(f"Envoyé : {d.get('files')} fichiers installés, sauvegarde de la base : {'oui' if d.get('backup') else 'non'}, "
        f"test d'import : {'ok' if d.get('smoke_test') else 'non fait'}, rechargement : {d.get('reload')}")
    if not wait:
        return _result("ok", "", sha, 0)
    log("Attente du rechargement…")
    if wait_loaded(url, secret, sha):
        return _result("ok", "", sha, 0)
    return _result("pending", "envoyé, mais le nouveau code n'est pas chargé après 90 s", sha, 2)


# ── Clé du site : version attendue, version déjà envoyée, journal ──────

def key_conf(key):
    try:
        data = json.loads((Path(key) / "site-version").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_installed():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_installed(iv):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".new")
    tmp.write_text(json.dumps(iv, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def keylog(key, msg):
    """Ajoute une ligne à log.txt sur la clé (plafonné à ~1 Mo), comme check_usb.py."""
    path = Path(key) / "log.txt"
    try:
        if path.exists() and path.stat().st_size > LOG_MAX:
            data = path.read_bytes()[-LOG_MAX // 2:]
            nl = data.find(b"\n")
            path.write_bytes(data[nl + 1:] if nl >= 0 else data)
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def write_status(**fields):
    """État lu par le moniteur. Fichier temporaire créé en O_EXCL (le site peut écrire dans le dossier) puis renommé."""
    if not RUN_DIR.is_dir():
        return
    try:
        fd, tmp = tempfile.mkstemp(dir=RUN_DIR, prefix=".status-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(fields, f, ensure_ascii=False)
        os.chmod(tmp, 0o644)
        os.replace(tmp, RUN_DIR / "status.json")
    except OSError:
        pass


# ── Mode service (root, lancé par systemd) ─────────────────────────────

def unit_main(key):
    key = Path(key)
    req = RUN_DIR / "request"
    manual = os.path.lexists(req)
    if manual:
        try:
            os.unlink(req)                    # supprime le lien ou le fichier lui-même, jamais sa cible
        except OSError:
            pass
    pa = key_conf(key).get("pa")
    pa = pa if isinstance(pa, dict) else {}
    version, url = str(pa.get("version", "")), str(pa.get("url", ""))
    installed = load_installed()
    done = str((installed.get("pa") or {}).get("version", ""))
    if not manual and (not version or version == done):
        say(f"pa/ {version or '(sans version)'} : déjà envoyée, rien à faire")
        return 0
    base = {"trigger": "manual" if manual else "auto", "version": version, "at": int(time.time())}

    def finish(state, msg, sha="", code=0):
        write_status(**dict(base, state=state, msg=msg, sha=sha[:12], at=int(time.time())))
        if state in ("ok", "uptodate"):
            say(f"terminé ({state})")
        else:
            say(f"ÉCHEC ({state}) : {msg}")
        keylog(key, f"PA : {state}{' — ' + msg if msg else ''}{' (pa ' + version + ')' if version else ''}")
        return code

    if not url.startswith("https://"):
        return finish("error", "adresse manquante : « pa.url » (https://…) dans site-version")
    secret = parse_env(key / "pa" / ".env").get("UPDATE_SECRET", "")
    if len(secret) < 32:
        return finish("error", "UPDATE_SECRET manquant dans pa/.env")
    if not (key / "pa" / "hub" / "__init__.py").is_file():
        return finish("error", "dossier pa/ introuvable sur la clé")
    write_status(**dict(base, state="running", msg="", sha=""))
    res = push(url, secret, key / "pa")
    if res["state"] in ("ok", "uptodate") and version:
        installed["pa"] = {"version": version, "sha256": res["sha"]}
        try:
            save_installed(installed)
        except OSError as e:
            say(f"version envoyée non enregistrée : {e}")
    return finish(res["state"], res["msg"], res["sha"], EX_TEMPFAIL if res["transient"] else 0)


# ── À la main ────────────────────────────────────────────────────────────

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", default=str(HERE.parent), help="racine de la clé du site (contient pa/, site/, site-version)")
    ap.add_argument("--root", help="dossier pa/ à envoyer (défaut : <clé>/pa)")
    ap.add_argument("--url", help="adresse de la coque PythonAnywhere")
    ap.add_argument("--secret-file", help="fichier contenant UPDATE_SECRET seul sur sa ligne")
    ap.add_argument("--unit", action="store_true", help="mode service systemd (voir plus haut)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--rollback", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-wait", action="store_true", help="ne pas attendre le rechargement")
    a = ap.parse_args(argv)
    key = Path(a.key)
    if a.unit:
        return unit_main(key)
    root = Path(a.root) if a.root else key / "pa"

    pa = key_conf(key).get("pa")
    url = (a.url or os.environ.get("PA_URL") or (pa.get("url") if isinstance(pa, dict) else "")
           or parse_env(key / "site" / ".env").get("PA_URL", ""))
    secret = ""
    if a.secret_file:
        secret = Path(a.secret_file).read_text(encoding="utf-8").strip()
    secret = secret or os.environ.get("PA_UPDATE_SECRET") or parse_env(root / ".env").get("UPDATE_SECRET", "")

    if not a.dry_run:
        if not url.startswith("https://"):
            sys.exit("Adresse introuvable : « pa.url » de site-version, PA_URL de site/.env ou --url (https://…).")
        if len(secret) < 32:
            sys.exit("UPDATE_SECRET introuvable (ou trop court) : à mettre dans pa/.env, ou PA_UPDATE_SECRET / --secret-file.")

    if a.status or a.rollback:
        try:
            code, d = call(url, secret, "GET" if a.status else "POST", "/api/update/status" if a.status else "/api/update/rollback")
        except (urllib.error.URLError, OSError) as e:
            sys.exit(f"PythonAnywhere ne répond pas : {getattr(e, 'reason', e)}")
        print(json.dumps(d, ensure_ascii=False, indent=2))
        return 0 if code == 200 else 1

    if not (root / "hub" / "__init__.py").is_file():
        sys.exit(f"{root} ne ressemble pas au dossier pa/ (hub/__init__.py manque).")
    if a.dry_run:
        data, names = build_zip(root)
        print(f"{len(names)} fichiers, {len(data) // 1024} Ko, empreinte {hashlib.sha256(data).hexdigest()[:12]}")
        print("\n".join("  " + n for n in names))
        return 0
    res = push(url, secret, root, force=a.force, wait=not a.no_wait, log=print)
    if res["state"] == "error":
        print(f"Refusé ou échec : {res['msg']}")
    elif res["state"] == "pending":
        print(f"{res['msg']}. Si le site ne répond plus : --rollback, ou recharge l'appli à la main (onglet Web > Reload).")
    elif res["state"] == "ok":
        print("Terminé : le nouveau code tourne.")
    return res["exit"]


if __name__ == "__main__":
    sys.exit(main())
