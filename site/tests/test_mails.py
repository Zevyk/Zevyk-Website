#!/usr/bin/env python3
# coding: utf-8
"""Test théorique des mails : rien n'est envoyé. Vérifie l'adresse de chaque fonction, le logo, les textes, et écrit un
aperçu HTML de chaque mail. Lancer : python3 site/tests/test_mails.py"""
import os
import sys
import tempfile

SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(SITE)
TMP = tempfile.mkdtemp(prefix="mails-")
ENV = os.path.join(TMP, ".env")
with open(ENV, "w") as f:
    f.write("SMTP_HOST=smtp.invalid\nSMTP_USER=base@exemple.invalid\nMAIL_CONTACT=contact@exemple.invalid\n"
            + "".join(f"MAIL_{n.upper()}={n}@exemple.invalid\n" for n in ("account", "security", "noreply", "support")))
os.environ.update(HOME_ENV_FILE=ENV, HOME_DATA_DIR=os.path.join(TMP, "data"))
sys.path.insert(0, SITE)

from core import config, i18n, mailer, mailkit  # noqa: E402

fails = []


def check(name, ok):
    print(("ok  " if ok else "ÉCHEC :"), name)
    if not ok:
        fails.append(name)


with open(os.path.join(SITE, "core", "mailkit.py"), "rb") as a, open(os.path.join(ROOT, "pa", "hub", "mailkit.py"), "rb") as b:
    check("mailkit identique sur les deux serveurs", a.read() == b.read())
for fn in mailkit.FUNCTIONS:
    msg = mailer.build(fn, "toi@exemple.invalid", "Sujet", "Premier paragraphe.\n\nSecond.", "fr", code="482913")
    html = msg.get_body(("html",)).get_content()
    check(f"{fn} : expéditeur et réponse", f"<{fn}@exemple.invalid>" in msg["From"] and msg["Reply-To"] == "contact@exemple.invalid")
    check(f"{fn} : marque, fonction, logo intégré", "Zevyk Website" in html and i18n.t(f"core.mail.label.{fn}", "fr") in html
          and "cid:" in html and any(p.get_content_type() == "image/png" for p in msg.walk()))
    with open(os.path.join(TMP, fn + ".html"), "w", encoding="utf-8") as f:
        f.write(html)
for lang in ("fr", "en"):
    for kind in ("received", "reply", "closed"):
        key = f"core.mail.{kind}.body"
        check(f"texte {lang} {kind}", i18n.t(key, lang, subject="X") != key)
config.MAIL_NOREPLY, config.SMTP_FROM = "", "base@exemple.invalid"
check("adresse vide : reprise de SMTP_FROM", mailkit.sender(config, "noreply") == "base@exemple.invalid")
print(f"\nAperçus (sans les images) : {TMP}")
print("TOUT EST BON" if not fails else f"{len(fails)} échec(s)")
sys.exit(1 if fails else 0)
