# coding: utf-8
"""Lecture des .gitignore (bibliothèque standard), avec les règles de git : l'onglet Fichiers et l'archive du site
cachent et excluent ce que tes .gitignore excluent.

Gérés : lignes vides et commentaires, « ! » (annule une règle), « / » final (dossiers seulement), « / » de tête ou au milieu
(règle rattachée au dossier du .gitignore), « * », « ? », « [abc] », « ** ». Chaque dossier peut avoir son .gitignore : il ne
s'applique qu'à ce qui est dessous, et la dernière règle qui correspond gagne. Un dossier ignoré cache tout ce qu'il contient."""
import os
import re

_CACHE = {}


def _glob_to_regex(pat):
    i, n, out = 0, len(pat), []
    while i < n:
        c = pat[i]
        if c == "*":
            if pat.startswith("**", i):
                j = i + 2
                if pat[j:j + 1] == "/":                      # « **/ » : zéro, un ou plusieurs dossiers
                    out.append("(?:.*/)?")
                    i = j + 1
                else:
                    out.append(".*")
                    i = j
            else:
                out.append("[^/]*")
                i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pat.find("]", i + 2)
            if j == -1:
                out.append(re.escape(c))
                i += 1
            else:
                body = pat[i + 1:j]
                neg = body[:1] in ("!", "^")
                body = body[1:] if neg else body
                out.append("[" + ("^" if neg else "") + body.replace("\\", "\\\\") + "]")
                i = j + 1
        elif c == "\\" and i + 1 < n:
            out.append(re.escape(pat[i + 1]))
            i += 2
        else:
            out.append(re.escape(c))
            i += 1
    return "".join(out)


def parse(text):
    """Liste de règles (négation, dossiers_seulement, regex) dans l'ordre du fichier."""
    rules = []
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        if not line or line.startswith("#"):
            continue
        while line.endswith(" ") and not line.endswith("\\ "):
            line = line[:-1]
        negate = line.startswith("!")
        if negate:
            line = line[1:]
        elif line.startswith(("\\!", "\\#")):
            line = line[1:]
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        if not line:
            continue
        anchored = "/" in line
        try:
            rx = re.compile(("^" if anchored else "^(?:.*/)?") + _glob_to_regex(line.lstrip("/")) + "$")
        except re.error:
            continue
        rules.append((negate, dir_only, rx))
    return rules


def _rules_of(directory):
    path = os.path.join(directory, ".gitignore")
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return []
    cached = _CACHE.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            rules = parse(f.read())
    except OSError:
        rules = []
    _CACHE[path] = (stamp, rules)
    return rules


def _verdict(root, parts, is_dir):
    result = False
    base = root
    for depth in range(len(parts)):                      # .gitignore de la racine, puis de chaque dossier traversé
        rel = "/".join(parts[depth:])
        for negate, dir_only, rx in _rules_of(base):
            if (is_dir or not dir_only) and rx.match(rel):
                result = not negate
        base = os.path.join(base, parts[depth])
    return result


def is_ignored(root, rel, is_dir):
    """rel : chemin relatif à root, avec des « / ». Vrai si lui, ou un de ses dossiers parents, est ignoré."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if ".git" in parts:
        return True
    for k in range(1, len(parts) + 1):
        if _verdict(root, parts[:k], is_dir if k == len(parts) else True):
            return True
    return False
