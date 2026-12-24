# coding: utf-8
"""Icônes SVG. Chaque service a un fichier icon.svg à la racine de son dossier, chaque jeu à la racine du sien ;
les icônes communes (menu, flèches, cadenas...) sont dans core/static/icons/<nom>.svg, servies aussi à /_assets/core/icons/
pour le JavaScript (<img>). Les couleurs sont fixes dans les fichiers : elles ne dépendent pas du thème.
Les SVG sont insérés tels quels dans la page (en ligne), après un contrôle : pas de script, de style, d'image ni de lien.
Seule exception voulue : dot.svg utilise « currentColor » pour prendre la couleur de l'état (vert, rouge...)."""
import os
import re
import threading

from markupsafe import Markup

from . import config

DIR = os.path.join(config.PKG, "static", "icons")
DEFAULT = os.path.join(DIR, "default.svg")
_MAX_BYTES = 20000
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_OPEN_RE = re.compile(r"<svg\b[^>]*>", re.I)
_BAD_RE = re.compile(r"<\s*(script|style|image|foreignObject|iframe|use|a)\b|\son\w+\s*=|javascript:|href\s*=|<!ENTITY", re.I)
_NOISE_RE = re.compile(r"<\?xml.*?\?>|<!--.*?-->|<!DOCTYPE[^>]*>", re.S | re.I)
_GLYPH_RE = re.compile(r"^[\s\u2190-\u21FF\u2300-\u23FF\u25A0-\u27BF\u2B00-\u2BFF]+")
_cache, _lock = {}, threading.Lock()


def _read(path):
    """Contenu d'un fichier .svg contrôlé, ou None. Relu seulement s'il a changé."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    with _lock:
        hit = _cache.get(path)
        if hit and hit[0] == key:
            return hit[1]
    svg = None
    if st.st_size <= _MAX_BYTES:
        try:
            with open(path, encoding="utf-8") as f:
                raw = _NOISE_RE.sub("", f.read()).strip()
        except (OSError, UnicodeDecodeError):
            raw = ""
        if raw[:4].lower() == "<svg" and raw.lower().endswith("</svg>") and not _BAD_RE.search(raw):
            svg = raw
    with _lock:
        _cache[path] = (key, svg)
    return svg


def _tag(svg, cls):
    head = _OPEN_RE.match(svg).group(0)
    clean = re.sub(r'\s(class|aria-hidden|focusable)\s*=\s*("[^"]*"|\'[^\']*\')', "", head)
    new = clean[:4] + ' class="%s" aria-hidden="true" focusable="false"' % cls + clean[4:]
    return new + svg[len(head):]


def inline(path, cls="ic", fallback=DEFAULT):
    svg = _read(path) or (_read(fallback) if fallback else None)
    return Markup(_tag(svg, cls)) if svg else Markup("")


def ui(name, cls="ic"):
    """Icône commune : ui('menu') → core/static/icons/menu.svg."""
    if not _NAME_RE.match(str(name)):
        return Markup("")
    return inline(os.path.join(DIR, name + ".svg"), cls)


def of_folder(folder, cls="ic"):
    """icon.svg à la racine d'un dossier de service ou de jeu (icône par défaut si absente ou refusée)."""
    return inline(os.path.join(folder, "icon.svg"), cls)


def plain(text):
    """Texte de langue sans le symbole qui le précède (« ⬆ Envoyer » → « Envoyer ») : l'icône SVG le remplace."""
    return _GLYPH_RE.sub("", str(text))
