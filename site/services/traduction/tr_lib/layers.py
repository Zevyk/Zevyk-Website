# coding: utf-8
"""Fichiers de langue des deux arbres (site/lang et pa/lang) : lecture, écriture, états, langues.

    lang/en/<fichier>.json          la source (jamais écrite ici)
    lang/<xx>/<fichier>.json        traduction automatique ; lang/<xx>/_state.json = empreinte de l'anglais traduit, par clé
    lang/manual/<xx>/<fichier>.json corrections à la main ; manual/<xx>/_state.json = empreinte de l'anglais au moment de la correction
    lang/<xx>/_meta.json            {"name", "status": live | draft | disabled, "was"} (« was » : état avant la désactivation)

core/i18n.py (et pa/hub/i18n.py) ignorent toute langue dont l'état n'est pas « live » : « disabled » la retire donc du site
sans rien supprimer. Les clés sont « à plat » dans ce module : « a.b.c » pour {"a": {"b": {"c": ...}}}."""
import hashlib
import json
import os
import re
import tempfile

from core import config

TREES = ("site", "pa")
STATUSES = ("live", "draft", "disabled")
LANG_RE = re.compile(r"^[a-z]{2,3}$")
FILE_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}\.json$")
PH_RE = re.compile(r"\{[^{}]*\}")


def root(tree):
    if tree == "site":
        return config.LANG_DIR
    if tree == "pa":
        return os.environ.get("HOME_PA_LANG_DIR") or os.path.join(os.path.dirname(config.ROOT), "pa", "lang")
    raise ValueError(tree)


def trees():
    return [t for t in TREES if os.path.isdir(os.path.join(root(t), "en"))]


def h(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def placeholders(text):
    return sorted(PH_RE.findall(text))


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def flatten(data, prefix=""):
    out = {}
    for key, val in data.items():
        full = f"{prefix}{key}"
        if isinstance(val, dict):
            out.update(flatten(val, full + "."))
        else:
            out[full] = str(val)
    return out


def unflatten(flat):
    out = {}
    for key, val in flat.items():
        node = out
        parts = key.split(".")
        for p in parts[:-1]:
            nxt = node.get(p)
            if not isinstance(nxt, dict):
                nxt = node[p] = {}
            node = nxt
        node[parts[-1]] = val
    return out


def files(tree):
    folder = os.path.join(root(tree), "en")
    if not os.path.isdir(folder):
        return []
    return sorted(n for n in os.listdir(folder) if n.endswith(".json") and not n.startswith("_") and FILE_RE.match(n))


def source_flat(tree, file):
    return flatten(read_json(os.path.join(root(tree), "en", file)))


def _dir(tree, code, manual):
    return os.path.join(root(tree), "manual", code) if manual else os.path.join(root(tree), code)


def flat(tree, code, file, manual):
    return flatten(read_json(os.path.join(_dir(tree, code, manual), file)))


def languages(tree="site"):
    base = root(tree)
    out = {}
    if not os.path.isdir(base):
        return out
    for code in sorted(os.listdir(base)):
        if not LANG_RE.match(code) or not os.path.isdir(os.path.join(base, code)):
            continue
        meta = read_json(os.path.join(base, code, "_meta.json"))
        status = meta.get("status", "live")
        out[code] = {"name": str(meta.get("name") or code), "status": status if status in STATUSES else "draft",
                     "was": meta.get("was")}
    return out


def ensure_meta(tree, code):
    """Un dossier de langue sans _meta.json compterait comme « live » : on copie celui de l'arbre « site » (sinon brouillon)."""
    path = os.path.join(root(tree), code, "_meta.json")
    if os.path.exists(path):
        return
    ref = languages("site").get(code) or {}
    write_json(path, {"name": ref.get("name") or code, "status": ref.get("status") or "draft"})


def save_flat(tree, code, file, manual, data):
    if not manual:
        ensure_meta(tree, code)
    write_json(os.path.join(_dir(tree, code, manual), file), unflatten(data))


def state(tree, code, manual):
    raw = read_json(os.path.join(_dir(tree, code, manual), "_state.json")).get("files")
    return raw if isinstance(raw, dict) else {}


def save_state(tree, code, manual, files_state):
    write_json(os.path.join(_dir(tree, code, manual), "_state.json"), {"files": files_state})


def set_status(code, status):
    """Change l'état d'une langue dans tous les arbres. « en » (la source) ne change jamais."""
    if code == "en" or status not in STATUSES or code not in languages("site"):
        raise ValueError("lang")
    for tree in trees():
        path = os.path.join(root(tree), code, "_meta.json")
        if not os.path.isdir(os.path.dirname(path)):
            continue
        ensure_meta(tree, code)
        meta = read_json(path)
        cur = meta.get("status", "live")
        if status == "disabled" and cur != "disabled":
            meta["was"] = cur
        if status != "disabled":
            meta.pop("was", None)
        meta["status"] = status
        write_json(path, meta)


def reactivate(code):
    set_status(code, languages("site").get(code, {}).get("was") or "draft")


def create_language(code, name):
    name = (name or "").strip()
    if not LANG_RE.match(code or "") or not name or len(name) > 40 or code in languages("site"):
        raise ValueError("lang")
    for tree in trees():
        write_json(os.path.join(root(tree), code, "_meta.json"), {"name": name, "status": "draft"})


def request_pa_push():
    """Dépose la demande d'envoi du dossier pa/ à PythonAnywhere (le service root de la clé s'en charge). Faux si indisponible."""
    run = os.environ.get("SITE_PA_DIR", "/run/site-pa")
    try:
        with open(os.path.join(run, "request"), "w", encoding="utf-8"):
            pass
        return True
    except OSError:
        return False
