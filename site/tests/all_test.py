#!/usr/bin/env python3
# coding: utf-8
"""Lance tous les tests (site/tests et pa/test) et affiche le bilan. Aucun mail réel n'est envoyé (send_mails.py est à part).

    python3 site/tests/all_test.py            tous les tests
    python3 site/tests/all_test.py mails pa   seulement ceux dont le chemin contient « mails » ou « pa/ »
"""
import glob
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def find(filters):
    files = sorted(glob.glob(os.path.join(ROOT, "site", "tests", "test_*.py")) + glob.glob(os.path.join(ROOT, "pa", "test", "test_*.py")))
    wanted = ["pa/test/" if f == "pa" else f for f in filters]
    return [f for f in files if not wanted or any(w in os.path.relpath(f, ROOT).replace(os.sep, "/") for w in wanted)]


def run(path, timeout=300):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    try:
        p = subprocess.run([sys.executable, path], cwd=os.path.dirname(os.path.dirname(path)), env=env,
                           capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, [f"arrêté après {timeout} s"]
    if p.returncode == 0:
        return True, []
    lines = (p.stdout + "\n" + p.stderr).splitlines()
    # ce qui explique l'échec : les lignes « ÉCHEC » et « …Error », sinon la fin de la sortie
    why = [l for l in lines if "ÉCHEC" in l or l.split(":")[0].endswith("Error")]
    return False, (why or [l for l in lines if l.strip()])[-4:]


def main():
    files = find(sys.argv[1:])
    if not files:
        sys.exit("Aucun test trouvé")
    failed = []
    for path in files:
        name = os.path.relpath(path, ROOT)
        print(f"…      {name}", end="\r", flush=True)
        start = time.time()
        ok, why = run(path)
        print(f"{'ok   ' if ok else 'ÉCHEC'}  {name}  ({time.time() - start:.0f} s)")
        for line in why:
            print("         " + line[:200])
        if not ok:
            failed.append(name)
    print(f"\n{len(files) - len(failed)} réussis, {len(failed)} en échec sur {len(files)}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
