#!/usr/bin/env python3
# coding: utf-8
"""Envoi RÉEL : un mail par adresse (account, security, noreply, support) avec les réglages de site/.env.

    sudo -u site python3 /srv/site/site/tests/send_mails.py toi@exemple.com
"""
import os
import sys

if len(sys.argv) != 2 or "@" not in sys.argv[1]:
    sys.exit(__doc__)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config, mailer, mailkit  # noqa: E402

if not config.SMTP_HOST:
    sys.exit("SMTP_HOST est vide dans " + config.ENV_FILE)
bad = 0
for fn in mailkit.FUNCTIONS:
    ok = mailer.send(sys.argv[1], f"Test de l'adresse {fn}", f"Ceci est un test de l'adresse {fn}.", fn=fn)
    bad += not ok
    print(f"{'envoyé' if ok else 'ÉCHEC '}  {fn:9} depuis {mailkit.sender(config, fn)}")
sys.exit(1 if bad else 0)
