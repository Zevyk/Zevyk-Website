# coding: utf-8
"""Traductions : un fichier JSON par langue dans hub/locales/ (ajouter une langue = ajouter un fichier).

Le fichier contient un bloc "_meta": {"name": "Français"} puis des textes imbriqués ;
on y accède avec des clés pointées : t("login.title").
Une clé absente retombe sur l'anglais, puis sur la clé elle-même.
"""
import json
import os
import re

from . import config

DIR = os.path.join(config.PKG, "locales")
_LANG_RE = re.compile(r"^[a-z]{2,3}$")
_langs = {}


def _flatten(data, prefix=""):
    out = {}
    for key, val in data.items():
        full = f"{prefix}{key}"
        if isinstance(val, dict):
            out.update(_flatten(val, full + "."))
        else:
            out[full] = str(val)
    return out


def load():
    _langs.clear()
    for name in sorted(os.listdir(DIR)):
        code = name[:-5]
        if not name.endswith(".json") or not _LANG_RE.match(code):
            continue
        with open(os.path.join(DIR, name), encoding="utf-8") as f:
            data = json.load(f)
        meta = data.pop("_meta", {})
        _langs[code] = {"name": meta.get("name", code), "strings": _flatten(data)}


load()


def available():
    return [(code, info["name"]) for code, info in _langs.items()]


def is_valid(code):
    return code in _langs


def t(key, lang=None, **kw):
    lang = lang if lang in _langs else config.DEFAULT_LANG
    text = (_langs.get(lang, {}).get("strings", {}).get(key)
            or _langs.get("en", {}).get("strings", {}).get(key)
            or key)
    try:
        return text.format(**kw)
    except (KeyError, IndexError, ValueError):
        return text


def from_header(header):
    """Choisit une langue à partir de l'en-tête Accept-Language."""
    scored = []
    for part in (header or "").split(","):
        bits = part.strip().split(";")
        tag = bits[0].strip().lower().split("-")[0]
        q = 1.0
        for b in bits[1:]:
            b = b.strip()
            if b.startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 0.0
        if tag in _langs:
            scored.append((q, tag))
    scored.sort(key=lambda x: -x[0])
    return scored[0][1] if scored else None


def pick(user_lang=None, session_lang=None, header=None):
    for cand in (user_lang, session_lang, from_header(header), config.DEFAULT_LANG):
        if cand in _langs:
            return cand
    return "en"
