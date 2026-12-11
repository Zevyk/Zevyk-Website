# coding: utf-8
"""Envoi des mails (SMTP). Sans SMTP configuré, les mails sont écrits dans les logs et gardés en mémoire."""
import logging
import smtplib
import ssl
from collections import deque
from email.message import EmailMessage

from . import config, i18n

log = logging.getLogger("hub.mail")
outbox = deque(maxlen=50)   # utile pour les tests et le développement


def send(to, subject, body):
    if not config.SMTP_HOST:
        outbox.append({"to": to, "subject": subject, "body": body})
        log.warning("[SMTP non configuré] à %s — %s\n%s", to, subject, body)
        return True
    msg = EmailMessage()
    msg["From"] = config.SMTP_FROM
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    ctx = ssl.create_default_context()
    try:
        if config.SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=10, context=ctx)
        else:
            server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10)
        with server:
            if config.SMTP_PORT != 465:
                server.starttls(context=ctx)
            if config.SMTP_USER:
                server.login(config.SMTP_USER, config.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        log.exception("Échec d'envoi du mail à %s", to)
        return False


def send_code(to, code, purpose, lang):
    minutes = config.CODE_TTL // 60
    return send(
        to,
        i18n.t(f"mail.{purpose}.subject", lang, site=config.SITE_NAME),
        i18n.t(f"mail.{purpose}.body", lang, site=config.SITE_NAME, code=code, minutes=minutes),
    )


def send_already(to, lang):
    return send(
        to,
        i18n.t("mail.already.subject", lang, site=config.SITE_NAME),
        i18n.t("mail.already.body", lang, site=config.SITE_NAME),
    )
