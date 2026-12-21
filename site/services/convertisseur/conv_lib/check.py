# coding: utf-8
"""Contrôle des documents avant LibreOffice : un fichier piégé pourrait pointer vers un fichier du serveur
(image liée, champ INCLUDETEXT, section liée) et le recopier dans le résultat. Tout lien externe est refusé,
sauf les liens hypertextes ordinaires."""
import posixpath
import re
import zipfile
from xml.etree import ElementTree as ET

MAX_UNPACKED = 200 * 1024 * 1024
_XLINK = "{http://www.w3.org/1999/xlink}href"
_ODT_TEXT_A = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}a"
_DRAW_A = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}a"
_FIELDS = re.compile(r"INCLUDE|DDE|LINK|IMPORT|DATABASE", re.I)


def _xml(z, name):
    raw = z.read(name)
    if b"<!DOCTYPE" in raw or raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise ValueError("xml")
    return ET.fromstring(raw)


def _docx(z, names):
    if "word/document.xml" not in names:
        raise ValueError("docx")
    for name in names:
        low = name.lower()
        if low.endswith(".rels"):
            for rel in _xml(z, name):
                if rel.get("TargetMode", "").lower() == "external" and not rel.get("Type", "").endswith("/hyperlink"):
                    raise ValueError("external")
        elif low.endswith(".xml"):
            code = []
            for node in _xml(z, name).iter():
                tag = node.tag.rsplit("}", 1)[-1]
                if tag == "instrText":
                    code.append(node.text or "")
                elif tag == "fldSimple":
                    code += [v for k, v in node.attrib.items() if k.endswith("}instr")]
                elif tag == "altChunk":
                    raise ValueError("external")
            joined = re.sub(r"HYPERLINK", "", "".join(code), flags=re.I)
            if _FIELDS.search(joined):
                raise ValueError("external")


def _odt(z, names):
    if "content.xml" not in names or z.read("mimetype").strip() != b"application/vnd.oasis.opendocument.text":
        raise ValueError("odt")
    for name in names:
        if not name.lower().endswith(".xml"):
            continue
        for node in _xml(z, name).iter():
            if "dde" in node.tag.lower():
                raise ValueError("external")
            href = node.get(_XLINK)
            if href is None or href.startswith("#") or node.tag in (_ODT_TEXT_A, _DRAW_A):
                continue
            inner = posixpath.normpath(href)
            if not (inner in names or any(n.startswith(inner + "/") for n in names)):
                raise ValueError("external")


def check_document(path, ext):
    """Lève ValueError si le document est invalide ou contient un lien externe."""
    if ext == "txt":
        return
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise ValueError("too_big")
            names = set(z.namelist())
            (_docx if ext == "docx" else _odt)(z, names)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, NotImplementedError) as e:
        raise ValueError("invalid") from e
