# coding: utf-8
"""Mails du serveur maison (format commun : mailkit) : accès de secours et assistance. Réglages SMTP_* et MAIL_* de site/.env."""
import logging
import os
import re
import threading

from . import config, i18n, mailkit

log = logging.getLogger("core.mail")
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "mail-logo.png")


def build(fn, to, subject, text, lang="fr", **look):
    return mailkit.compose(config, fn, to, subject, i18n.t(f"core.mail.label.{fn}", lang), text, LOGO,
                           contact_label=i18n.t("core.mail.contact", lang), **look)


def send(to, subject, body, fn="security", lang="fr", **look):
    if not (config.SMTP_HOST and mailkit.sender(config, fn) and to):
        log.error("Mail non envoyé : SMTP_HOST, l'adresse d'envoi ou le destinataire manque dans site/.env")
        return False
    code = re.search(r"Code : (\d{6})", body)              # code de secours : affiché en grand
    if code:
        look.update(code=code[1], paragraphs=[p for p in body.split("\n\n") if not p.startswith("Code : ")])
    return mailkit.deliver(config, build(fn, to, subject, body, lang, **look))


def support(to, lang, kind, subject_line):
    """Avis d'assistance (received, reply, closed), envoyé en arrière-plan. Le message lui-même n'est jamais recopié."""
    if not to or not config.SMTP_HOST:
        return
    lang = lang or "en"
    kw = {"subject": subject_line, "site": config.SITE_NAME}
    threading.Thread(target=send, daemon=True, args=(
        to, i18n.t(f"core.mail.{kind}.subject", lang, **kw), i18n.t(f"core.mail.{kind}.body", lang, **kw)),
        kwargs={"fn": "support", "lang": lang,
                "button": (i18n.t("core.mail.open", lang), config.PA_URL + "/support/" if config.PA_URL else "")}).start()
