# coding: utf-8
"""Traductions. Le cœur a ses fichiers (core/locales/xx.json) ; chaque service peut avoir les siens
(services/<id>/locales/xx.json) : ses clés sont automatiquement préfixées par « <id>. ».

Langues disponibles = celles qui ont un fichier dans core/locales. Texte absent -> anglais -> clé."""
import json
import os
import re

from . import config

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


def _read_dir(path, prefix=""):
    found = {}
    if not os.path.isdir(path):
        return found
    for name in sorted(os.listdir(path)):
        code = name[:-5]
        if name.endswith(".json") and _LANG_RE.match(code):
            with open(os.path.join(path, name), encoding="utf-8") as f:
                data = json.load(f)
            meta = data.pop("_meta", {})
            found[code] = (meta.get("name", code), _flatten(data, prefix))
    return found


def reset():
    _langs.clear()
    for code, (name, strings) in _read_dir(os.path.join(config.PKG, "locales")).items():
        _langs[code] = {"name": name, "strings": strings}


def register_service(service_id, locales_dir):
    for code, (_name, strings) in _read_dir(locales_dir, f"{service_id}.").items():
        if code in _langs:
            _langs[code]["strings"].update(strings)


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


def pick(user_lang=None, header=None):
    for cand in (user_lang, from_header(header), config.DEFAULT_LANG):
        if cand in _langs:
            return cand
    return "en"


reset()
