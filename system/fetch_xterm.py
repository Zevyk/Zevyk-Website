#!/usr/bin/env python3
"""fetch_xterm.py — télécharge xterm.js et son module « fit » (le terminal du moniteur) depuis le registre npm.

Chaque archive est vérifiée avec l'empreinte SHA-512 publiée par le registre avant d'être extraite. Les fichiers
(xterm.js, xterm.css, addon-fit.js et les licences) vont dans services/monitor/static/vendor/ du site.
Lancé par install.sh ; peut l'être à la main :
    sudo python3 system/fetch_xterm.py --dest /srv/site/site/services/monitor/static/vendor [--force]
Pour changer de version : modifie PACKAGES ci-dessous."""
import argparse
import base64
import hashlib
import io
import json
import os
import sys
import tarfile
import urllib.parse
import urllib.request

__version__ = "1.0.0"

REGISTRY = "https://registry.npmjs.org"
# (paquet npm, version, {nom de fichier voulu: dossier du paquet où le chercher})
PACKAGES = [
    ("@xterm/xterm", "5.5.0", {"xterm.js": "lib", "xterm.css": "css", "LICENSE": ""}),
    ("@xterm/addon-fit", "0.10.0", {"addon-fit.js": "lib", "LICENSE": ""}),
]


def get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "site-fetch-xterm/" + __version__})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_package(name, version, wanted):
    meta = json.loads(get(f"{REGISTRY}/{urllib.parse.quote(name, safe='@')}/{version}"))
    dist = meta["dist"]
    blob = get(dist["tarball"], timeout=120)
    algo, _, expected = dist["integrity"].partition("-")
    if algo != "sha512" or base64.b64encode(hashlib.sha512(blob).digest()).decode() != expected:
        raise ValueError(f"{name}@{version} : empreinte SHA-512 différente de celle du registre")
    found = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            parts = member.name.split("/")[1:]              # on enlève le dossier « package/ »
            base, folder = parts[-1], "/".join(parts[:-1])
            if base in wanted and folder == wanted[base] and base not in found:
                found[base] = tar.extractfile(member).read()
    missing = [n for n in wanted if n not in found]
    if missing:
        raise ValueError(f"{name}@{version} : fichiers introuvables dans l'archive : {', '.join(missing)}")
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", required=True, help="dossier static/vendor du moniteur")
    ap.add_argument("--force", action="store_true", help="retélécharge même si les fichiers sont déjà là")
    args = ap.parse_args()
    needed = ["xterm.js", "xterm.css", "addon-fit.js"]
    if not args.force and all(os.path.isfile(os.path.join(args.dest, n)) for n in needed):
        print("xterm.js déjà présent (utilise --force pour le retélécharger)")
        return 0
    os.makedirs(args.dest, exist_ok=True)
    versions = []
    for name, version, wanted in PACKAGES:
        try:
            files = fetch_package(name, version, wanted)
        except Exception as e:                               # noqa: BLE001
            print(f"ERREUR : {e}", file=sys.stderr)
            return 1
        for fname, data in files.items():
            out = "LICENSE-" + name.split("/")[-1] + ".txt" if fname == "LICENSE" else fname
            tmp = os.path.join(args.dest, out + ".new")
            with open(tmp, "wb") as f:
                f.write(data)
            os.chmod(tmp, 0o644)
            os.replace(tmp, os.path.join(args.dest, out))
        versions.append(f"{name}@{version}")
        print(f"ok : {name}@{version}")
    with open(os.path.join(args.dest, "VERSIONS.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(versions) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
