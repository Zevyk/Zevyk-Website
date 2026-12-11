# coding: utf-8
"""Envoi du site vers GitHub (bouton « Mettre à jour le dépôt GitHub » du moniteur, onglet Services).

Chaque envoi photographie la clé du site (le dossier qui contient « site-version », ex. /srv/site) comme elle est
maintenant, en respectant les .gitignore, et en fait UN nouveau commit au-dessus de l'historique du dépôt :
  - un fichier supprimé (ou devenu ignoré) sur la clé disparaît du dépôt ;
  - rien à changer = aucun commit (« déjà à jour »).
Le dépôt GitHub doit exister (vide ou non) : le premier envoi crée la branche tout seul, aucune commande git à taper.

Réglages dans site/.env (relus à chaque envoi : pas besoin de redémarrer le site après les avoir changés) :

    GIT_REPO_URL=https://github.com/Zevyk/mon-depot.git
    GIT_TOKEN=github_pat_...            # token « fine-grained » limité à CE dépôt, permission « Contents : Read and write »
    GIT_BRANCH=main                     # facultatif
    GIT_USER_NAME=Zevyk                 # facultatif (auteur des commits)
    GIT_USER_EMAIL=                     # facultatif (par défaut <nom>@users.noreply.github.com)

Fonctionnement : un dépôt git « bare » vit dans data/git (dossier ignoré, rien n'est écrit ailleurs sur la clé) ; l'index est
reconstruit de zéro à chaque envoi (c'est ce qui fait disparaître les fichiers supprimés). Le token n'est jamais écrit sur
le disque : il est transmis à git par variables d'environnement, et il est masqué dans tous les messages.
Sécurités en plus des .gitignore : les fichiers « .env », « lost+found » et le dossier du dépôt lui-même ne partent jamais.
Bibliothèque standard seulement ; il faut le programme « git » (installé par system/install.sh)."""
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time

from core import config

log = logging.getLogger("git_push")

GIT_DIR = os.path.join(config.DATA_DIR, "git")
STATUS_FILE = os.path.join(config.DATA_DIR, "git-status.json")
URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+?(?:\.git)?/?$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]{0,100}$")
STALE = 900                     # un « running » plus vieux que ça : le serveur a été interrompu en plein envoi
ALWAYS_EXCLUDED = (".env", "/lost+found/")

_lock = threading.Lock()
_state = {"state": "idle"}


class Unavailable(Exception):
    """Pas configuré ou git absent. .code : git_missing | unconfigured."""

    def __init__(self, code, missing=()):
        super().__init__(code)
        self.code = code
        self.missing = list(missing)


class GitError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg


# ── Réglages ────────────────────────────────────────────────────────────

def settings():
    """Réglages relus du .env (les variables d'environnement l'emportent)."""
    try:
        file_values = config._parse(config.ENV_FILE)
    except OSError:
        file_values = {}

    def get(key, default=""):
        return (os.environ.get(key) or file_values.get(key) or default).strip()

    name = get("GIT_USER_NAME", "Zevyk")
    url = get("GIT_REPO_URL")
    return {"url": url, "token": get("GIT_TOKEN"), "branch": get("GIT_BRANCH", "main"), "name": name,
            "email": get("GIT_USER_EMAIL") or f"{name}@users.noreply.github.com"}


def _problems(cfg):
    """(code, champs) si quelque chose empêche d'envoyer, sinon None."""
    if not shutil.which("git"):
        return "git_missing", []
    missing = [k for k, v in (("GIT_REPO_URL", cfg["url"]), ("GIT_TOKEN", cfg["token"])) if not v]
    if missing:
        return "unconfigured", missing
    if not URL_RE.match(cfg["url"]):
        return "unconfigured", ["GIT_REPO_URL"]
    if not BRANCH_RE.match(cfg["branch"]) or ".." in cfg["branch"] or cfg["branch"].endswith((".lock", "/", ".")):
        return "unconfigured", ["GIT_BRANCH"]
    return None


def web_url(cfg=None):
    """Adresse de la page du dépôt (sans .git), pour les liens du moniteur."""
    url = (cfg or settings())["url"].rstrip("/")
    return url[:-4] if url.endswith(".git") else url


# ── Appels à git ────────────────────────────────────────────────────────

def _env(cfg):
    basic = base64.b64encode(f"x-access-token:{cfg['token']}".encode()).decode()
    return {
        "PATH": os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin",
        "LC_ALL": "C", "LANG": "C",
        "HOME": GIT_DIR,                                  # aucun ~/.gitconfig, aucun ~/.ssh
        "GIT_TERMINAL_PROMPT": "0",                       # jamais de question : un mauvais token échoue, il ne bloque pas
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_CONFIG_KEY_1": "safe.directory", "GIT_CONFIG_VALUE_1": "*",
        "GIT_AUTHOR_NAME": cfg["name"], "GIT_AUTHOR_EMAIL": cfg["email"],
        "GIT_COMMITTER_NAME": cfg["name"], "GIT_COMMITTER_EMAIL": cfg["email"],
    }


def _clean(text, cfg):
    """Retire le token (et sa forme encodée) de tout texte destiné à l'écran ou aux logs."""
    text = text or ""
    basic = base64.b64encode(f"x-access-token:{cfg['token']}".encode()).decode()
    for secret in (cfg["token"], basic):
        if secret:
            text = text.replace(secret, "***")
    return text.strip()


def _classify(text):
    low = text.lower()
    if "repository not found" in low or "not found" in low and "repo" in low:
        return "not_found"
    if re.search(r"returned error: 40[13]", low) or any(k in low for k in ("authentication failed", "invalid username or password", "permission to", "denied to", "bad credentials", "could not read username")):
        return "auth"
    if any(k in low for k in ("could not resolve host", "unable to access", "timed out", "connection refused", "network is unreachable", "failed to connect")):
        return "network"
    if any(k in low for k in ("gh001", "file size limit", "this exceeds", "large files detected")):
        return "too_big"
    if any(k in low for k in ("non-fast-forward", "[rejected]", "fetch first", "protected branch", "gh006", "gh013")):
        return "rejected"
    return "other"


def _git(args, cfg, root, timeout=120, check=True, git_dir=True):
    cmd = ["git"] + (["--git-dir", GIT_DIR, "--work-tree", root] if git_dir else []) + list(args)
    try:
        r = subprocess.run(cmd, cwd=root, env=_env(cfg), capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GitError("network", f"git {args[0]} : délai dépassé") from None
    except OSError as e:
        raise GitError("git_missing", _clean(str(e), cfg)) from None
    if check and r.returncode != 0:
        text = _clean((r.stderr or r.stdout)[-600:], cfg)
        raise GitError(_classify(text), text[-300:] or f"git {args[0]} a échoué")
    return r


def _site_version(root):
    try:
        with open(os.path.join(root, "site-version"), encoding="utf-8") as f:
            return str(json.load(f).get("site", {}).get("version", "")).strip()[:30]
    except (OSError, ValueError, AttributeError):
        return ""


def _prepare(cfg, root):
    """Dépôt bare dans data/git (créé au premier envoi) + exclusions de sécurité + remote « origin »."""
    os.makedirs(GIT_DIR, exist_ok=True)
    if not os.path.isfile(os.path.join(GIT_DIR, "HEAD")):
        _git(["init", "--bare", "--quiet", "--template=", GIT_DIR], cfg, root, git_dir=False)
    lines = list(ALWAYS_EXCLUDED)
    rel = os.path.relpath(os.path.realpath(GIT_DIR), os.path.realpath(root)).replace(os.sep, "/")
    if not rel.startswith(".."):
        lines.append(f"/{rel}/")
    os.makedirs(os.path.join(GIT_DIR, "info"), exist_ok=True)
    with open(os.path.join(GIT_DIR, "info", "exclude"), "w", encoding="utf-8") as f:
        f.write("# écrit par core/git_push.py à chaque envoi\n" + "\n".join(lines) + "\n")
    _git(["remote", "remove", "origin"], cfg, root, check=False)
    _git(["remote", "add", "origin", cfg["url"]], cfg, root)


def _push_now(root, cfg):
    """Fait l'envoi. Retourne {state, sha, added, modified, deleted}. Lève GitError."""
    branch = cfg["branch"]
    ref = f"refs/heads/{branch}"
    _prepare(cfg, root)

    # 1. Où en est le dépôt GitHub ? (vide = premier envoi ; il doit exister, sinon « not_found »)
    ls = _git(["ls-remote", "--heads", "origin", ref], cfg, root)
    remote_sha = ls.stdout.split()[0] if ls.stdout.strip() else ""
    if remote_sha:
        _git(["fetch", "--quiet", "--no-tags", "origin", f"+{ref}:refs/remotes/origin/{branch}"], cfg, root, timeout=600)
        _git(["update-ref", ref, remote_sha], cfg, root)
    else:
        _git(["update-ref", "-d", ref], cfg, root, check=False)         # dépôt vidé ou recréé : on repart d'un premier commit
    _git(["symbolic-ref", "HEAD", ref], cfg, root)

    # 2. Index reconstruit de zéro : ce qui n'existe plus (ou est devenu ignoré) sort du prochain commit
    _git(["read-tree", "--empty"], cfg, root)
    _git(["add", "-A", "--", "."], cfg, root, timeout=300)
    has_head = _git(["rev-parse", "--verify", "-q", "HEAD"], cfg, root, check=False).returncode == 0
    counts = {"added": 0, "modified": 0, "deleted": 0}
    if has_head:
        diff = _git(["diff", "--cached", "--name-status", "--no-renames", "HEAD"], cfg, root).stdout
        for line in diff.splitlines():
            kind = line[:1]
            counts["added" if kind == "A" else "deleted" if kind == "D" else "modified"] += 1
        if not diff.strip():
            return dict(counts, state="uptodate", sha=_git(["rev-parse", "HEAD"], cfg, root).stdout.strip()[:12])
    else:
        counts["added"] = len(_git(["ls-files", "--cached"], cfg, root).stdout.splitlines())
        if not counts["added"]:
            raise GitError("empty", "aucun fichier à envoyer")

    # 3. Commit puis envoi (sans force : si quelqu'un a poussé entre-temps, GitHub refuse et on le dit)
    version = _site_version(root)
    title = f"Site {version} — {time.strftime('%Y-%m-%d %H:%M')}" if version else f"Mise à jour du site — {time.strftime('%Y-%m-%d %H:%M')}"
    body = f"+{counts['added']} ~{counts['modified']} −{counts['deleted']} fichiers"
    _git(["commit", "--quiet", "--no-verify", "--no-gpg-sign", "-m", title, "-m", body], cfg, root)
    _git(["push", "--quiet", "origin", f"HEAD:{ref}"], cfg, root, timeout=900)
    return dict(counts, state="ok", sha=_git(["rev-parse", "HEAD"], cfg, root).stdout.strip()[:12])


# ── Suivi pour le moniteur ──────────────────────────────────────────────

def _save():
    try:
        os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
        tmp = STATUS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_state, f)
        os.replace(tmp, STATUS_FILE)
    except OSError:
        pass


def _load():
    try:
        with open(STATUS_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(raw, dict):
        return
    if raw.get("state") == "running":                       # le serveur s'est arrêté pendant un envoi
        raw.update(state="error", code="interrupted", msg="")
    if raw.get("state") in ("ok", "uptodate", "error"):
        _state.clear()
        _state.update(raw)


_load()


def status():
    """{state, available, code, missing, at, sha, added, modified, deleted, msg, branch, url}.
    state : unavailable | idle | running | ok | uptodate | error."""
    cfg = settings()
    problem = _problems(cfg)
    with _lock:
        st = dict(_state)
    if st.get("state") == "running" and time.time() - st.get("at", 0) > STALE:
        st.update(state="error", code="interrupted", msg="")
    out = {"state": st.get("state", "idle"), "code": str(st.get("code", ""))[:20], "at": int(st.get("at", 0) or 0),
           "sha": str(st.get("sha", ""))[:12], "msg": str(st.get("msg", ""))[:300], "branch": cfg["branch"],
           "added": int(st.get("added", 0) or 0), "modified": int(st.get("modified", 0) or 0), "deleted": int(st.get("deleted", 0) or 0),
           "available": problem is None, "missing": [], "url": ""}
    if problem:
        out.update(state="unavailable", code=problem[0], missing=problem[1])
    else:
        out["url"] = web_url(cfg)
    return out


def _worker(root, cfg):
    try:
        result = _push_now(root, cfg)
        update = dict(result, at=int(time.time()), code="", msg="")
        log.warning("dépôt GitHub : %s (%s) +%d ~%d −%d", result["state"], result["sha"],
                    result["added"], result["modified"], result["deleted"])
    except GitError as e:
        update = {"state": "error", "at": int(time.time()), "code": e.code, "msg": e.msg}
        log.warning("dépôt GitHub : échec (%s) %s", e.code, e.msg)
    except Exception as e:                                   # noqa: BLE001 — un bug ne doit pas laisser « running » pour toujours
        update = {"state": "error", "at": int(time.time()), "code": "other", "msg": _clean(str(e), cfg)[:300]}
        log.exception("dépôt GitHub : erreur inattendue")
    with _lock:
        _state.clear()
        _state.update(update)
        _save()


def request(root):
    """Lance l'envoi en arrière-plan. Retourne « ok » ou « busy ». Lève Unavailable (git absent ou réglages manquants)."""
    cfg = settings()
    problem = _problems(cfg)
    if problem:
        raise Unavailable(*problem)
    with _lock:
        if _state.get("state") == "running" and time.time() - _state.get("at", 0) <= STALE:
            return "busy"
        _state.clear()
        _state.update(state="running", at=int(time.time()), code="", msg="")
    threading.Thread(target=_worker, args=(os.path.realpath(root), cfg), name="git-push", daemon=True).start()
    return "ok"
