#!/usr/bin/env python3
"""Faux journalctl pour les tests de system/log_bridge.py : rejoue des lignes JSON puis reste ouvert comme « -f ».
FAKE_SERVER_LINES / FAKE_CMD_LINES : fichiers de lignes JSON (flux « server » et « cmd ») ;
FAKE_LATE_LINES : lignes émises 2 s après le début (pour tester le suivi en direct) ;
FAKE_ARGS_LOG : fichier où sont notés les arguments reçus."""
import os
import sys
import time

args = sys.argv[1:]
if os.environ.get("FAKE_ARGS_LOG"):
    with open(os.environ["FAKE_ARGS_LOG"], "a") as f:
        f.write(" ".join(args) + "\n")
cmd = any(a == "SYSLOG_IDENTIFIER=site-term-cmd" for a in args)
for line in open(os.environ["FAKE_CMD_LINES" if cmd else "FAKE_SERVER_LINES"]):
    print(line.rstrip("\n"), flush=True)
if not cmd and os.environ.get("FAKE_LATE_LINES"):
    time.sleep(2)
    for line in open(os.environ["FAKE_LATE_LINES"]):
        print(line.rstrip("\n"), flush=True)
time.sleep(3600)
