# coding: utf-8
"""Fichiers du site : toute la clé du site (le dossier qui contient « site-version », ex. /srv/site), moins ce que les .gitignore excluent.

- Ce que les .gitignore excluent est invisible, absent de l'archive et intouchable (lecture, écriture, suppression, dépôt).
- Ce que le compte « site » ne peut pas écrire (system/, site-version, log.txt : propriété de root) est visible mais en lecture seule ;
  dans un .zip déposé, ces fichiers-là et les fichiers ignorés sont sautés (et comptés), le reste est extrait."""
import io
import os
import shutil
import tempfile
import zipfile

from core import config
from . import gitignore

EDIT_MAX = 1_000_000
ZIP_MAX_UNPACKED = 2 * 1024 ** 3


def _default_root():
    forced = os.environ.get("SITE_FILES_ROOT")
    if forced:
        return os.path.realpath(forced)
    site = os.path.realpath(config.ROOT)
    parent = os.path.dirname(site)
    return parent if os.path.isfile(os.path.join(parent, "site-version")) else site


ROOT = _default_root()


class FsError(Exception):
    def __init__(self, key):
        super().__init__(key)
        self.key = key


def _writable(path):
    """Le compte du site peut-il écrire dans ce fichier, ou créer dans ce dossier ?"""
    return os.access(path, os.W_OK | (os.X_OK if os.path.isdir(path) else 0))


def can_write(full):
    """Peut-on écrire (ou créer) ce chemin ? Les fichiers sont remplacés par renommage : ce qui compte est leur dossier."""
    if os.path.isdir(full):
        return _writable(full)
    parent = os.path.dirname(full)
    while parent and not os.path.exists(parent):
        parent = os.path.dirname(parent)
    return _writable(parent)


def resolve(rel):
    """Chemin relatif (avec /) -> chemin absolu, toujours à l'intérieur de la racine."""
    rel = (rel or "").replace("\\", "/").strip("/")
    if "\x00" in rel:
        raise FsError("bad_path")
    full = os.path.realpath(os.path.join(ROOT, rel))
    if full != ROOT and not full.startswith(ROOT + os.sep):
        raise FsError("bad_path")
    return full


def rel_of(full):
    return os.path.relpath(full, ROOT).replace(os.sep, "/") if full != ROOT else ""


def ignored(rel, is_dir=False):
    return bool(rel) and gitignore.is_ignored(ROOT, rel, is_dir)


def visible(rel):
    """resolve + refus des chemins que les .gitignore excluent."""
    full = resolve(rel)
    if ignored(rel_of(full), os.path.isdir(full)):
        raise FsError("ignored")
    return full


def listdir(rel):
    full = visible(rel)
    if not os.path.isdir(full):
        raise FsError("not_found")
    here = rel_of(full)
    dir_ro = not _writable(full)
    rows = []
    with os.scandir(full) as it:
        for e in it:
            try:
                is_dir = e.is_dir()
                if ignored((here + "/" + e.name).lstrip("/"), is_dir):
                    continue
                st = e.stat()
                rows.append({"name": e.name, "dir": is_dir, "size": None if is_dir else st.st_size, "mtime": st.st_mtime,
                             "ro": (not _writable(e.path)) if is_dir else dir_ro})
            except OSError:
                continue
    rows.sort(key=lambda r: (not r["dir"], r["name"].lower()))
    return {"path": here, "writable": not dir_ro, "entries": rows}


def read_text(rel):
    """(texte, lecture_seule)"""
    full = visible(rel)
    if not os.path.isfile(full):
        raise FsError("not_found")
    if os.path.getsize(full) > EDIT_MAX:
        raise FsError("too_big")
    with open(full, "rb") as f:
        raw = f.read()
    try:
        return raw.decode("utf-8"), not can_write(full)
    except UnicodeDecodeError:
        raise FsError("binary") from None


def _write_stream(full, stream):
    try:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(full), prefix=".monitor-")
    except PermissionError:
        raise FsError("read_only") from None
    try:
        with os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(stream, out, 1024 * 1024)
        if os.path.exists(full):
            shutil.copymode(full, tmp)
        else:
            os.chmod(tmp, 0o644)
        os.replace(tmp, full)
    except PermissionError:
        raise FsError("read_only") from None
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_text(rel, text):
    full = visible(rel)
    if full == ROOT or os.path.isdir(full):
        raise FsError("bad_path")
    if not can_write(full):
        raise FsError("read_only")
    _write_stream(full, io.BytesIO(text.replace("\r\n", "\n").encode("utf-8")))


def save_upload(rel_dir, filename, stream):
    name = os.path.basename((filename or "").replace("\\", "/"))
    if not name or name in (".", ".."):
        raise FsError("bad_name")
    directory = visible(rel_dir)
    if not os.path.isdir(directory):
        raise FsError("not_found")
    full = visible(os.path.join(rel_dir, name))
    if os.path.isdir(full):
        raise FsError("bad_path")
    if not can_write(full):
        raise FsError("read_only")
    _write_stream(full, stream)
    return rel_of(full)


def extract_zip(stream):
    """Extrait le .zip à la racine : les fichiers existants sont remplacés. Les fichiers ignorés par les .gitignore et ceux que le
    site ne peut pas écrire sont sautés. Retourne (extraits, ignorés, lecture_seule)."""
    try:
        zf = zipfile.ZipFile(stream)
    except zipfile.BadZipFile:
        raise FsError("bad_zip") from None
    with zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if sum(m.file_size for m in members) > ZIP_MAX_UNPACKED:
            raise FsError("zip_too_big")
        targets, skipped_ignored, skipped_ro = [], 0, 0
        for m in members:                                   # on vérifie tout avant d'écrire quoi que ce soit
            name = m.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise FsError("bad_zip_path")
            full = resolve(name)
            if full == ROOT or os.path.isdir(full):
                raise FsError("bad_zip_path")
            if ignored(rel_of(full), False):
                skipped_ignored += 1
            elif not can_write(full):
                skipped_ro += 1
            else:
                targets.append((m, full))
        for m, full in targets:
            with zf.open(m) as src:
                _write_stream(full, src)
    return len(targets), skipped_ignored, skipped_ro


def delete(rel):
    rel = (rel or "").replace("\\", "/").strip("/")
    name = os.path.basename(rel)
    if not name:
        raise FsError("bad_path")
    parent = visible(os.path.dirname(rel))                  # le dossier parent est confiné ; un lien est supprimé lui-même
    path = os.path.join(parent, name)
    if ignored(rel_of(path), os.path.isdir(path) and not os.path.islink(path)):
        raise FsError("ignored")
    if not _writable(parent):
        raise FsError("read_only")
    try:
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
        elif os.path.isdir(path):
            shutil.rmtree(path)
        else:
            raise FsError("not_found")
    except PermissionError:
        raise FsError("read_only") from None


def make_archive():
    """Zip de tout le site, sauf ce que les .gitignore excluent, dans un fichier temporaire anonyme : il disparaît tout seul
    quand il est refermé, même si l'envoi est interrompu."""
    tmp = tempfile.TemporaryFile(suffix=".zip")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for base, dirs, files in os.walk(ROOT):
            rel_base = rel_of(base)
            dirs[:] = [d for d in dirs if not ignored((rel_base + "/" + d).lstrip("/"), True)]
            for name in files:
                rel = (rel_base + "/" + name).lstrip("/")
                full = os.path.join(base, name)
                if ignored(rel, False) or os.path.islink(full) or not os.path.isfile(full):
                    continue
                try:
                    zf.write(full, rel)
                except OSError:
                    continue
    tmp.seek(0)
    return tmp
