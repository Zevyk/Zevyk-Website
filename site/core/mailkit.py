# coding: utf-8
"""Format commun des mails : logo + « Zevyk Website », la fonction du mail en dessous, le contenu, le contact.

Fichier identique dans pa/hub et site/core (vérifié par site/tests/test_mails.py). Il ne lit aucune configuration :
on lui passe le module `cfg` (SMTP_*, MAIL_*)."""
import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html import escape

BRAND = "Zevyk Website"
FUNCTIONS = ("account", "security", "noreply", "support")       # « contact » est affiché, il n'envoie rien
log = logging.getLogger("mailkit")


def sender(cfg, fn):
    return getattr(cfg, "MAIL_" + fn.upper(), "") or cfg.SMTP_FROM or cfg.SMTP_USER


def compose(cfg, fn, to, subject, label, text, logo_path, title=None, paragraphs=None, code=None, note=None,
            button=None, contact_label="Contact"):
    """EmailMessage : une version texte (`text`) et une version HTML avec le logo intégré."""
    address, contact = sender(cfg, fn), cfg.MAIL_CONTACT
    msg = EmailMessage()
    msg["From"] = formataddr((BRAND, address)) if address else BRAND
    msg["To"], msg["Subject"] = to, subject
    if contact:
        msg["Reply-To"] = contact
    foot = f"{contact_label} : {contact}" if contact else ""
    msg.set_content("\n\n".join(p for p in (f"{BRAND} - {label}", text, foot) if p))

    body = [f'<h2 style="margin:0 0 14px;font-size:20px">{escape(title or subject)}</h2>']
    body += [f'<p style="margin:0 0 14px">{escape(p).replace(chr(10), "<br>")}</p>' for p in (paragraphs or text.split("\n\n"))]
    if code:
        body.append('<div style="font:700 32px/1 Consolas,monospace;letter-spacing:8px;text-align:center;background:#EFF6FF;'
                    f'border-radius:8px;padding:18px;margin:0 0 14px">{escape(code)}</div>')
    if note:
        body.append(f'<p style="margin:0;font-size:13px;color:#475569">{escape(note)}</p>')
    if button and button[1]:
        body.append(f'<p style="margin:14px 0 0"><a href="{escape(button[1])}" style="display:inline-block;background:#1D4ED8;'
                    f'color:#FFFFFF;text-decoration:none;font-weight:700;border-radius:8px;padding:12px 20px">{escape(button[0])}</a></p>')
    cid = make_msgid(domain="zevyk")
    try:
        with open(logo_path, "rb") as f:
            logo = f.read()
    except OSError:
        logo = None
    img = f'<td style="padding-right:12px"><img src="cid:{cid[1:-1]}" width="44" height="44" alt=""></td>' if logo else ""
    html = ('<!doctype html><html><body style="margin:0;padding:16px;background:#E2E8F0;color:#0F172A;font:15px/1.5 Arial,sans-serif">'
            '<div style="max-width:480px;margin:0 auto;background:#FFFFFF;border:1px solid #CBD5E1;border-radius:8px;overflow:hidden">'
            f'<div style="padding:18px 24px;border-bottom:3px solid #3B82F6"><table role="presentation" cellspacing="0" cellpadding="0"><tr>{img}'
            f'<td><div style="font-size:18px;font-weight:700">{BRAND}</div><div style="font-size:13px;color:#475569">{escape(label)}</div></td>'
            f'</tr></table></div><div style="padding:24px">{"".join(body)}</div>'
            f'<div style="padding:14px 24px;background:#F1F5F9;font-size:12px;color:#475569">{escape(foot)}</div></div></body></html>')
    msg.add_alternative(html, subtype="html")
    if logo:
        msg.get_payload()[1].add_related(logo, "image", "png", cid=cid)
    return msg


def deliver(cfg, msg):
    """Envoie par SMTP. Le contenu (qui peut porter un code) n'est jamais journalisé."""
    ctx = ssl.create_default_context()
    try:
        if cfg.SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(cfg.SMTP_HOST, cfg.SMTP_PORT, timeout=10, context=ctx)
        else:
            server = smtplib.SMTP(cfg.SMTP_HOST, cfg.SMTP_PORT, timeout=10)
        with server:
            if cfg.SMTP_PORT != 465:
                server.starttls(context=ctx)
            if cfg.SMTP_USER:
                server.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:                                     # noqa: BLE001
        log.exception("Échec d'envoi d'un mail à %s", msg["To"])
        return False
