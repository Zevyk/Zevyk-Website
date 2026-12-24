#!/usr/bin/env python3
# coding: utf-8
"""Envoi RÉEL depuis PythonAnywhere (console Bash), avec les réglages du .env de PythonAnywhere.

    python3 test/send_mails.py toi@exemple.com      (depuis le dossier pa)
"""
import os
import sys

if len(sys.argv) != 2 or "@" not in sys.argv[1]:
    sys.exit(__doc__)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub import config, create_app, mailer, mailkit  # noqa: E402

create_app()
if not config.SMTP_HOST:
    sys.exit("SMTP_HOST est vide dans le .env")
bad = 0
for fn in mailkit.FUNCTIONS:
    ok = mailer.send(fn, sys.argv[1], f"Test de l'adresse {fn}", f"Ceci est un test de l'adresse {fn}.", "fr")
    bad += not ok
    print(f"{'envoyé' if ok else 'ÉCHEC '}  {fn:9} depuis {mailkit.sender(config, fn)}")
sys.exit(1 if bad else 0)
