# coding: utf-8
"""Mails de PythonAnywhere (format commun : mailkit). Sans SMTP configuré, ils sont écrits dans les logs et gardés en mémoire."""
import logging
import os
from collections import deque

from . import config, i18n, mailkit

log = logging.getLogger("hub.mail")
outbox = deque(maxlen=50)   # utile pour les tests et le développement
LOGO = os.path.join(config.PKG, "static", "mail-logo.png")


def send(fn, to, subject, text, lang=None, **look):
    msg = mailkit.compose(config, fn, to, subject, i18n.t(f"mail.label.{fn}", lang), text, LOGO,
                          contact_label=i18n.t("mail.contact", lang), **look)
    if not config.SMTP_HOST:
        outbox.append({"to": to, "subject": subject, "body": text, "fn": fn, "message": msg})
        log.warning("[SMTP non configuré] à %s — %s\n%s", to, subject, text)
        return True
    return mailkit.deliver(config, msg)


def send_code(to, code, purpose, lang):
    kw = {"site": config.SITE_NAME, "code": code, "minutes": config.CODE_TTL // 60}
    return send("account", to, i18n.t(f"mail.{purpose}.subject", lang, **kw), i18n.t(f"mail.{purpose}.body", lang, **kw), lang,
                paragraphs=[i18n.t(f"mail.{purpose}.lead", lang, **kw)], code=code, note=i18n.t("mail.valid", lang, **kw))


def notify(fn, user, key, **kw):
    """Prévient un membre (ligne de la table users) dans sa langue. Ne fait jamais échouer l'action en cours."""
    try:
        if not user or not user["email"]:
            return False
        lang = user["lang"]
        kw.setdefault("site", config.SITE_NAME)
        return send(fn, user["email"], i18n.t(f"mail.{key}.subject", lang, **kw), i18n.t(f"mail.{key}.body", lang, **kw), lang)
    except Exception:                                     # noqa: BLE001
        log.exception("Notification « %s » non envoyée", key)
        return False


def send_already(to, lang):
    return send("account", to, i18n.t("mail.already.subject", lang, site=config.SITE_NAME),
                i18n.t("mail.already.body", lang, site=config.SITE_NAME), lang)
