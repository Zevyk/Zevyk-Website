# coding: utf-8
"""Traductions : un dossier par langue dans lang/ (à la racine du site ; HOME_LANG_DIR pour le changer).

    lang/en/            la source, écrite à la main : common.json (le socle : clés « core.… », « roles.… »)
                        et un fichier par service (<id>.json : ses clés sont préfixées par « <id>. »)
    lang/<xx>/          une langue traduite automatiquement : mêmes fichiers, écrits par le générateur et par personne d'autre
    lang/manual/<xx>/   corrections faites à la main : elles passent avant la traduction automatique et ne sont jamais écrasées
    _meta.json          dans chaque dossier de langue : {"name": "Français", "status": "live" | "draft"}

Un texte se cherche dans cet ordre : correction manuelle -> traduction automatique -> anglais -> la clé elle-même.
Langues disponibles = dossiers de lang/ dont l'état n'est pas « draft » (un brouillon reste invisible jusqu'à son activation).
Un fichier dont le nom commence par « _ » (_meta.json, _state.json, _template.json) n'est jamais lu comme des textes.
Un fichier illisible est ignoré avec un message dans le journal : il ne fait jamais tomber le site."""
import json
import logging
import os
import re

from . import config

log = logging.getLogger("core.i18n")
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


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        log.error("fichier de langue illisible, ignoré : %s (%s)", path, e)
        return {}
    if not isinstance(data, dict):
        log.error("fichier de langue ignoré (un objet JSON est attendu) : %s", path)
        return {}
    return data


def _read_layer(folder):
    """Tous les textes d'un dossier (une couche) : {clé: texte}. common.json n'a pas de préfixe, <service>.json préfixe par « <service>. »."""
    out = {}
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        stem = name[:-5]
        if not name.endswith(".json") or name.startswith("_") or not stem:
            continue
        out.update(_flatten(_read_json(os.path.join(folder, name)), "" if stem == "common" else f"{stem}."))
    return out


def reset():
    """Relit tout le dossier lang/ (au démarrage, et après la mise à jour d'un service)."""
    _langs.clear()
    root = config.LANG_DIR
    if not os.path.isdir(root):
        log.error("dossier des langues introuvable : %s (tous les textes s'afficheront sous forme de clés)", root)
        return
    for code in sorted(os.listdir(root)):
        folder = os.path.join(root, code)
        if not _LANG_RE.match(code) or not os.path.isdir(folder):
            continue                                                    # manual/, glossary.json... : pas des langues
        meta = _read_json(os.path.join(folder, "_meta.json"))
        if meta.get("status", "live") != "live":
            continue
        strings = _read_layer(folder)
        strings.update(_read_layer(os.path.join(root, "manual", code)))     # la correction manuelle l'emporte
        _langs[code] = {"name": str(meta.get("name") or code), "strings": strings}
    if "en" not in _langs:
        log.error("la langue source (lang/en) manque ou n'est pas active : les textes absents s'afficheront sous forme de clés")


def available():
    return [(code, info["name"]) for code, info in _langs.items()]


def is_valid(code):
    return code in _langs


def get(key, lang=None, fallback=True):
    """Le texte de la clé dans cette langue (sinon en anglais si fallback) ; None si la clé n'existe pas."""
    lang = lang if lang in _langs else config.DEFAULT_LANG
    text = _langs.get(lang, {}).get("strings", {}).get(key)
    if not text and fallback:
        text = _langs.get("en", {}).get("strings", {}).get(key)
    return text or None


def section(prefix, lang=None):
    """Toutes les clés « prefix.xxx » sous la forme {xxx: texte} : l'anglais d'abord, puis la langue demandée par-dessus."""
    lang = lang if lang in _langs else config.DEFAULT_LANG
    out, head = {}, prefix + "."
    for code in dict.fromkeys(("en", lang)):
        for key, text in _langs.get(code, {}).get("strings", {}).items():
            if key.startswith(head) and text:
                out[key[len(head):]] = text
    return out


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
