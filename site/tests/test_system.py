# coding: utf-8
"""Teste la partie système (dossier system/ à côté de site/ sur la clé) : synchronisation des fichiers par check_usb.py,
cohérence des versions de site-version, des ports et des unités systemd. Lancer : python tests/test_system.py"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEY = HERE.parent.parent                       # racine de la clé : site-version, system/, site/
SYSTEM = KEY / "system"
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


spec = importlib.util.spec_from_file_location("check_usb", SYSTEM / "check_usb.py")
cu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cu)
version_file = json.loads((KEY / "site-version").read_text(encoding="utf-8"))
wanted = version_file["system"]

check("site-version : chaque fichier système listé existe sur la clé", all((SYSTEM / n).is_file() for n in wanted))
check("site-version : chaque fichier listé est connu de check_usb.py", set(wanted) <= set(cu.SYSTEM_FILES))
check("site-version : check_usb.py annonce la version listée", cu.__version__ == wanted["check_usb.py"])
for prog in ("term_bridge.py", "log_bridge.py"):
    out = subprocess.run([sys.executable, str(SYSTEM / prog), "--version"], capture_output=True, text=True).stdout.strip()
    check(f"site-version : {prog} annonce la version listée", out == wanted[prog])
check("fetch_xterm.py : fait partie de la clé (lancé par install.sh, pas installé sur la machine)", (SYSTEM / "fetch_xterm.py").is_file() and "fetch_xterm.py" not in cu.SYSTEM_FILES)

mon = json.loads((HERE.parent / "services" / "monitor" / "service.json").read_text(encoding="utf-8"))
units = {n: (SYSTEM / n).read_text(encoding="utf-8") for n in wanted if n.endswith(".service")}
check("ports : chaque unité de terminal écoute sur le port déclaré par le moniteur (ws_routes)",
      f"--role admin --port {mon['ws_routes']['term-admin']}" in units["site-term-admin.service"]
      and f"--role moderator --port {mon['ws_routes']['term-mod']}" in units["site-term-mod.service"])
check("unités : le terminal admin tourne sous « admin », le modérateur sous « moderateur », le journal sous « site-logs »",
      "User=admin" in units["site-term-admin.service"] and "User=moderateur" in units["site-term-mod.service"] and "User=site-logs" in units["site-logs.service"])
check("unités : le programme est lancé depuis /usr/local/lib/site (root), jamais depuis la clé que « site » peut modifier",
      all("/usr/local/lib/site/" in units[u] and "/srv/site" not in units[u].replace("# ", "") for u in units if u != "site-server.service" and u != "site-mount.service"))
check("unités : le terminal modérateur peut utiliser sudo (pas de NoNewPrivileges) mais est borné en mémoire et en processus",
      "NoNewPrivileges" not in units["site-term-mod.service"].replace("# Pas de NoNewPrivileges", "") and "MemoryMax=" in units["site-term-mod.service"] and "TasksMax=" in units["site-term-mod.service"])
check("unités : le lecteur de journal est durci et seul à avoir le groupe systemd-journal",
      "systemd-journal" in units["site-logs.service"] and "NoNewPrivileges=yes" in units["site-logs.service"] and "systemd-journal" not in units["site-server.service"]
      and "systemd-journal" not in units["site-term-mod.service"])
check("unités : démarrage avec la machine, indépendant de la clé", all("WantedBy=multi-user.target" in units[u] for u in ("site-term-admin.service", "site-term-mod.service", "site-logs.service")))
inst = (SYSTEM / "install.sh").read_text(encoding="utf-8")
check("install.sh : syntaxe bash valide", subprocess.run(["bash", "-n", str(SYSTEM / "install.sh")]).returncode == 0)
check("install.sh : crée les trois comptes, valide sudoers avec visudo, ne réécrit jamais le fichier du modérateur",
      all(k in inst for k in ("useradd --system --user-group --no-create-home", 'passwd -l "$MOD_USER"', "visudo -cf", "[[ ! -f /etc/sudoers.d/20-site-moderateur ]]")))
check("install.sh : le compte modérateur n'a pas de ligne sudo générale", re.search(r"^\$MOD_USER ALL=\(ALL", inst, re.M) is None)
check("install.sh : xterm.js est téléchargé avant la synchronisation, et les unités sont activées après", inst.index("install_xterm\n") < inst.index("--sync-from") < inst.index('for u in "${BRIDGE_UNITS[@]}"; do\n  if [[ -f'))

# ── sync_system : on remplace systemctl et les dossiers système par des dossiers temporaires ──
tmp = Path(tempfile.mkdtemp())
try:
    inst_dir, unit_dir = tmp / "lib", tmp / "units"
    cu.SYSTEM_FILES = {name: ((unit_dir if is_unit else inst_dir) / dest.name, mode, is_unit, backup)
                       for name, (dest, mode, is_unit, backup) in cu.SYSTEM_FILES.items()}
    calls = []

    def fake_run(cmd, **kw):
        calls.append(" ".join(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    cu.run = fake_run
    cu.say = lambda m: None
    root = tmp / "key"
    shutil.copytree(SYSTEM, root / "system")
    iv = {}
    cu.sync_system(root, version_file, iv)
    check("sync : tous les fichiers système sont installés", all(cu.SYSTEM_FILES[n][0].exists() for n in wanted))
    restarts = [c for c in calls if c.startswith("systemctl restart")]
    check("sync : les trois unités sont activées puis relancées, une seule fois chacune",
          sorted(restarts) == sorted(f"systemctl restart {u}" for u in ("site-term-admin.service", "site-term-mod.service", "site-logs.service"))
          and all(f"systemctl enable {u}" in calls for u in ("site-term-admin.service", "site-term-mod.service", "site-logs.service")))
    check("sync : daemon-reload avant les redémarrages", calls.index("systemctl daemon-reload") < calls.index(restarts[0]))
    check("sync : les programmes sont exécutables, les profils non", oct(cu.SYSTEM_FILES["term_bridge.py"][0].stat().st_mode & 0o777) == "0o755"
          and oct(cu.SYSTEM_FILES["term_rc.sh"][0].stat().st_mode & 0o777) == "0o644")
    calls.clear()
    cu.sync_system(root, version_file, iv)
    check("sync : rien à refaire quand les versions sont à jour", calls == [])
    v2 = json.loads(json.dumps(version_file))
    v2["system"]["term_bridge.py"] = "1.0.1"
    cu.sync_system(root, v2, iv)
    check("sync : mise à jour du pont du terminal -> seuls les deux terminaux redémarrent (pas le lecteur de journal)",
          sorted(c for c in calls if c.startswith("systemctl restart")) == ["systemctl restart site-term-admin.service", "systemctl restart site-term-mod.service"])
    calls.clear()
    v3 = json.loads(json.dumps(v2))
    v3["system"]["term_rc.sh"] = "1.0.1"
    cu.sync_system(root, v3, iv)
    check("sync : mise à jour du profil du shell -> aucun redémarrage (relu à chaque nouveau shell)", not [c for c in calls if "restart" in c])
    (root / "system" / "term_bridge.py").write_text("def casse(:\n", encoding="utf-8")
    v4 = json.loads(json.dumps(v3))
    v4["system"]["term_bridge.py"] = "1.0.2"
    try:
        cu.sync_system(root, v4, iv)
        refused = False
    except cu.PrepareError:
        refused = True
    check("sync : un programme avec une erreur de syntaxe est refusé avant d'être installé", refused
          and "casse" not in cu.SYSTEM_FILES["term_bridge.py"][0].read_text(encoding="utf-8"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{passed} vérifications passées")
