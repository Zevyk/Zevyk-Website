# coding: utf-8
"""Toute la logique des comptes. Aucune dépendance à Flask : les erreurs sont des AccountError
portant une clé de traduction."""
import base64
import binascii
import io
import json
import os
import re
import secrets
import sqlite3
import time

from werkzeug.security import check_password_hash, generate_password_hash

from . import config, db, i18n, mailer, security

ROLES = ("guest", "user", "vip", "moderator", "admin", "owner")
LEVEL = {r: i for i, r in enumerate(ROLES)}
BAN_REASONS = ("spam", "abuse", "cheating", "content", "fraud", "other")   # liste fixe des motifs de bannissement
BAN_DAYS_MAX = 3650
ASSIGNABLE = ("user", "vip", "moderator", "admin")   # jamais « guest » (géré par le système) ni « owner » (un seul, désigné par OWNER_EMAIL)

_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_PSEUDO_RE = re.compile(r"^[\w.\-]{3,20}$")
_THEME_RE = re.compile(r"^[a-z0-9_\-]{1,40}$")
BIO_MAX, BIO_LINES = 160, 4
AVATAR_PX = 256                    # la photo est stockée en carré de 256 px (WebP)
AVATAR_DATA_MAX = 400_000          # taille maximale du texte reçu : le navigateur envoie déjà une image réduite
AVATAR_PIXELS_MAX = 25_000_000     # refuse les images démesurées avant de les décoder
_DATA_URL_RE = re.compile(r"^data:image/(?:png|jpeg|webp);base64,([A-Za-z0-9+/=\s]+)$")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
RESERVED = {"admin", "administrator", "administrateur", "root", "moderator", "moderateur",
            "modérateur", "support", "system", "staff"}
_DUMMY = generate_password_hash(secrets.token_hex(8))


class AccountError(Exception):
    def __init__(self, key, **params):
        super().__init__(key)
        self.key = key
        self.params = params


# ── Validation ──────────────────────────────────────────────────────────

def norm_email(email):
    return (email or "").strip().lower()


def check_email(email):
    if len(email) > 254 or not _EMAIL_RE.match(email):
        raise AccountError("err.invalid_email")


def check_pseudo(pseudo, email=""):
    if not _PSEUDO_RE.match(pseudo):
        raise AccountError("err.invalid_pseudo")
    low = pseudo.lower()
    if low.startswith(("guest-", "invité-", "invite-")):
        raise AccountError("err.pseudo_reserved")
    if low in RESERVED and email not in config.ADMIN_EMAILS and email != config.OWNER_EMAIL:
        raise AccountError("err.pseudo_reserved")


def check_password(pw):
    if len(pw or "") < 10:
        raise AccountError("err.password_short")
    if len(pw) > 128:
        raise AccountError("err.password_long")


# ── Lecture ─────────────────────────────────────────────────────────────

def get_user(uid):
    return _fresh(db.one("SELECT * FROM users WHERE id=?", (uid,))) if uid else None


def _fresh(row):
    """Un bannissement temporaire se lève tout seul : dès qu'on relit le compte après la date de fin."""
    if row and row["banned"] and row["ban_until"] and row["ban_until"] <= time.time():
        _end_ban(row["id"], "expired", "")
        return db.one("SELECT * FROM users WHERE id=?", (row["id"],))
    return row


def _end_ban(uid, kind, by_pseudo):
    """Termine le bannissement en cours : compte réactivé, ligne d'historique close, adresse e-mail libérée."""
    with db.tx() as c:
        row = c.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()
        c.execute("UPDATE users SET banned=0, ban_reason='', banned_at=NULL, ban_until=NULL WHERE id=?", (uid,))
        c.execute("UPDATE ban_log SET ended_at=?, end_kind=?, ended_by=? WHERE user_id=? AND ended_at IS NULL",
                  (time.time(), kind, by_pseudo, uid))
        if row and row["email"]:
            c.execute("DELETE FROM banned_emails WHERE email=?", (row["email"],))


def expire_bans():
    for r in db.many("SELECT id FROM users WHERE banned=1 AND ban_until IS NOT NULL AND ban_until<=?", (time.time(),)):
        _end_ban(r["id"], "expired", "")


def public_user(row):
    """Ce que le serveur maison a le droit de savoir d'un compte."""
    banned = bool(row["banned"])
    return {
        "id": row["id"],
        "pseudo": row["pseudo"],
        "email": row["email"],
        "role": "banned" if banned else row["role"],
        "base_role": row["role"],
        "is_guest": row["role"] == "guest",
        "lang": row["lang"],
        "theme": row["theme"],
        "fx": row["fx"] if "fx" in row.keys() else None,
        "avatar": (row["avatar_v"] or None) if "avatar_v" in row.keys() else None,
        "banned": banned,
        "ban_reason": row["ban_reason"] if banned else "",
        "ban_until": row["ban_until"] if banned else None,
        "terms_ok": row["terms_version"] == config.TERMS_VERSION,
    }


def touch(row):
    now = time.time()
    if now - row["last_seen"] > 600:
        db.run("UPDATE users SET last_seen=? WHERE id=?", (now, row["id"]))


# ── Codes par mail ──────────────────────────────────────────────────────

def issue_code(email, purpose, payload=None, lang=None):
    """Crée et envoie un code. Retourne les secondes à attendre si un code vient d'être envoyé."""
    now = time.time()
    row = db.one("SELECT sent_at,payload FROM codes WHERE email=? AND purpose=?", (email, purpose))
    if row and now - row["sent_at"] < config.CODE_COOLDOWN:
        return int(config.CODE_COOLDOWN - (now - row["sent_at"])) + 1
    if payload is None and row and row["payload"]:
        payload = json.loads(row["payload"])
    code = f"{secrets.randbelow(10 ** 6):06d}"
    db.run("INSERT OR REPLACE INTO codes(email,purpose,code_hash,expires_at,sent_at,attempts,payload) "
           "VALUES(?,?,?,?,?,0,?)",
           (email, purpose, security.code_hash(email, purpose, code), now + config.CODE_TTL, now,
            json.dumps(payload) if payload is not None else None))
    mailer.send_code(email, code, purpose, lang)
    return 0


def verify_code(email, purpose, code):
    """Retourne le contenu associé au code ou lève une AccountError."""
    code = re.sub(r"\D", "", code or "")
    with db.tx() as c:
        row = c.execute("SELECT * FROM codes WHERE email=? AND purpose=?", (email, purpose)).fetchone()
        if not row:
            raise AccountError("err.code_none")
        if row["expires_at"] < time.time():
            raise AccountError("err.code_expired")
        if row["attempts"] >= config.CODE_MAX_TRY:
            raise AccountError("err.code_locked")
        if not security.hmac.compare_digest(row["code_hash"], security.code_hash(email, purpose, code)):
            c.execute("UPDATE codes SET attempts=attempts+1 WHERE email=? AND purpose=?", (email, purpose))
            c.commit()
            raise AccountError("err.code_locked" if row["attempts"] + 1 >= config.CODE_MAX_TRY
                               else "err.code_bad")
        c.execute("DELETE FROM codes WHERE email=? AND purpose=?", (email, purpose))
        return json.loads(row["payload"]) if row["payload"] else {}


def resend_code(email, purpose, lang):
    row = db.one("SELECT payload FROM codes WHERE email=? AND purpose=?", (email, purpose))
    if not row:
        return                                   # on ne révèle rien
    if row["payload"] and json.loads(row["payload"]).get("decoy"):
        return
    if security.too_many(f"mail:{email}", 6, 3600):
        raise AccountError("err.too_many")
    wait = issue_code(email, purpose, lang=lang)
    if wait:
        raise AccountError("err.code_wait", seconds=wait)


# ── Invités ─────────────────────────────────────────────────────────────

def create_guest(lang):
    now = time.time()
    for _ in range(10):
        pseudo = "Guest-" + secrets.token_hex(2)
        try:
            cur = db.run("INSERT INTO users(pseudo,pseudo_key,role,lang,terms_version,terms_at,created_at,last_seen) "
                         "VALUES(?,?,'guest',?,?,?,?,?)",
                         (pseudo, pseudo.lower(), lang, config.TERMS_VERSION, now, now, now))
            return get_user(cur.lastrowid)
        except Exception:
            continue
    raise AccountError("err.generic")


# ── Inscription (ou conversion d'un invité) ─────────────────────────────

def start_signup(email, pseudo, password, lang, ip, guest_uid=None):
    email, pseudo = norm_email(email), (pseudo or "").strip()
    check_email(email)
    check_pseudo(pseudo, email)
    check_password(password)
    if security.too_many(f"signup:{ip}", 10, 3600):
        raise AccountError("err.too_many")
    taken = db.one("SELECT id FROM users WHERE pseudo_key=?", (pseudo.lower(),))
    if taken and taken["id"] != guest_uid:
        raise AccountError("err.pseudo_taken")
    if db.one("SELECT 1 FROM banned_emails WHERE email=?", (email,)):
        _decoy_code(email)                       # même réponse que d'habitude, rien n'est envoyé
        return
    if db.one("SELECT 1 FROM users WHERE email=?", (email,)):
        _decoy_code(email)
        if not security.too_many(f"mail:{email}", 6, 3600):
            mailer.send_already(email, lang)     # on n'indique pas à l'écran que le compte existe
        return
    payload = {"pseudo": pseudo, "password_hash": generate_password_hash(password), "lang": lang,
               "guest_uid": guest_uid, "terms_version": config.TERMS_VERSION}
    issue_code(email, "signup", payload, lang)


def _decoy_code(email):
    """Fausse demande de code : l'écran de vérification se comporte exactement comme pour une
    vraie inscription, ce qui empêche de deviner quelles adresses ont déjà un compte."""
    now = time.time()
    db.run("INSERT OR REPLACE INTO codes(email,purpose,code_hash,expires_at,sent_at,attempts,payload) "
           "VALUES(?,?,?,?,?,0,?)",
           (email, "signup", secrets.token_hex(32), now + config.CODE_TTL, now, json.dumps({"decoy": 1})))


def finish_signup(email, code):
    email = norm_email(email)
    data = verify_code(email, "signup", code)
    if data.get("decoy") or "pseudo" not in data:
        raise AccountError("err.code_bad")
    now = time.time()
    role = "admin" if email in config.ADMIN_EMAILS else "user"
    pseudo = data["pseudo"]
    try:
        with db.tx() as c:
            if config.OWNER_EMAIL and email == config.OWNER_EMAIL \
                    and not c.execute("SELECT 1 FROM users WHERE role='owner'").fetchone():
                role = "owner"                     # premier compte à porter l'adresse du propriétaire
            guest = None
            if data.get("guest_uid"):
                guest = c.execute("SELECT id FROM users WHERE id=? AND role='guest'",
                                  (data["guest_uid"],)).fetchone()
            if guest:                              # l'invité devient un vrai compte : même identifiant
                c.execute("UPDATE users SET email=?,pseudo=?,pseudo_key=?,password_hash=?,role=?,lang=?,"
                          "terms_version=?,terms_at=?,last_seen=? WHERE id=?",
                          (email, pseudo, pseudo.lower(), data["password_hash"], role, data["lang"],
                           data["terms_version"], now, now, guest["id"]))
                uid = guest["id"]
            else:
                cur = c.execute("INSERT INTO users(email,pseudo,pseudo_key,password_hash,role,lang,"
                                "terms_version,terms_at,created_at,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                (email, pseudo, pseudo.lower(), data["password_hash"], role, data["lang"],
                                 data["terms_version"], now, now, now))
                uid = cur.lastrowid
    except Exception:
        raise AccountError("err.email_taken")
    return get_user(uid)


# ── Connexion ───────────────────────────────────────────────────────────

def authenticate(email, password, ip):
    email = norm_email(email)
    if security.too_many(f"login:ip:{ip}", 20, 600) or security.too_many(f"login:mail:{email}", 8, 600):
        raise AccountError("err.too_many")
    row = _fresh(db.one("SELECT * FROM users WHERE email=?", (email,)))
    ok = check_password_hash(row["password_hash"] if row and row["password_hash"] else _DUMMY, password or "")
    if not (row and row["password_hash"] and ok):
        raise AccountError("err.credentials")
    security.clear_throttle(f"login:mail:{email}")
    return promote_owner(row)


def promote_owner(row):
    """Le compte qui porte OWNER_EMAIL devient propriétaire s'il n'y en a pas encore (à la connexion : couvre un compte
    créé avant la mise en place du rôle). L'index unique de la base garantit qu'il n'y en a jamais deux."""
    if not config.OWNER_EMAIL or row["email"] != config.OWNER_EMAIL or row["role"] in ("owner", "guest") or row["banned"]:
        return row
    try:
        with db.tx() as c:
            if c.execute("SELECT 1 FROM users WHERE role='owner'").fetchone():
                return row
            c.execute("UPDATE users SET role='owner' WHERE id=?", (row["id"],))
    except sqlite3.IntegrityError:
        return row
    return get_user(row["id"])


# ── Mot de passe oublié ─────────────────────────────────────────────────

def start_reset(email, lang, ip):
    email = norm_email(email)
    if security.too_many(f"reset:{ip}", 10, 3600):
        raise AccountError("err.too_many")
    if db.one("SELECT 1 FROM users WHERE email=? AND password_hash IS NOT NULL", (email,)):
        if not security.too_many(f"mail:{email}", 6, 3600):
            issue_code(email, "reset", {}, lang)


def finish_reset(email, code, new_password):
    email = norm_email(email)
    check_password(new_password)
    verify_code(email, "reset", code)
    row = db.one("SELECT id FROM users WHERE email=?", (email,))
    if not row:
        raise AccountError("err.code_none")
    _set_password(row["id"], new_password)


def _set_password(uid, new_password):
    db.run("UPDATE users SET password_hash=?, session_version=session_version+1 WHERE id=?",
           (generate_password_hash(new_password), uid))
    db.run("DELETE FROM access_tokens WHERE user_id=?", (uid,))
    mailer.notify("security", get_user(uid), "password_changed")


# ── Gestion du compte ───────────────────────────────────────────────────

def _require_password(uid, password):
    row = get_user(uid)
    if not row or not row["password_hash"] or not check_password_hash(row["password_hash"], password or ""):
        raise AccountError("err.wrong_password")
    return row


def change_password(uid, current, new):
    _require_password(uid, current)
    check_password(new)
    _set_password(uid, new)
    return get_user(uid)


def change_pseudo(uid, pseudo):
    pseudo = (pseudo or "").strip()
    row = get_user(uid)
    check_pseudo(pseudo, row["email"] or "")
    taken = db.one("SELECT id FROM users WHERE pseudo_key=?", (pseudo.lower(),))
    if taken and taken["id"] != uid:
        raise AccountError("err.pseudo_taken")
    db.run("UPDATE users SET pseudo=?, pseudo_key=? WHERE id=?", (pseudo, pseudo.lower(), uid))


def start_email_change(uid, new_email, password, lang, ip):
    new_email = norm_email(new_email)
    _require_password(uid, password)
    check_email(new_email)
    if security.too_many(f"emailchg:{ip}", 10, 3600):
        raise AccountError("err.too_many")
    if db.one("SELECT 1 FROM users WHERE email=?", (new_email,)) or \
            db.one("SELECT 1 FROM banned_emails WHERE email=?", (new_email,)):
        raise AccountError("err.email_taken")
    issue_code(new_email, "email", {"uid": uid}, lang)


def finish_email_change(uid, new_email, code):
    new_email = norm_email(new_email)
    data = verify_code(new_email, "email", code)
    if data.get("uid") != uid:
        raise AccountError("err.code_bad")
    try:
        db.run("UPDATE users SET email=? WHERE id=?", (new_email, uid))
    except Exception:
        raise AccountError("err.email_taken")


def set_lang(uid, lang):
    if i18n.is_valid(lang):
        db.run("UPDATE users SET lang=? WHERE id=?", (lang, uid))


FX_MODES = ("auto", "on", "off")


def set_fx(uid, mode):
    """Animations de fond du compte (invités compris) : auto | on | off. « auto » est écrit explicitement :
    NULL veut dire « jamais réglé » (le serveur maison reprend alors son ancien réglage local, s'il y en a un)."""
    if mode not in FX_MODES:
        raise AccountError("err.generic")
    db.run("UPDATE users SET fx=? WHERE id=?", (mode, uid))


# ── Profil : description, visibilité, photo ─────────────────────────────

def clean_bio(text):
    text = _CTRL_RE.sub("", str(text or "")).replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = []
    for line in (" ".join(x.split()) for x in text.split("\n")):
        if line or (lines and lines[-1]):               # pas de lignes vides à la suite
            lines.append(line)
    text = "\n".join(lines).strip()
    if len(text) > BIO_MAX or text.count("\n") + 1 > BIO_LINES:
        raise AccountError("err.bio_too_long")
    return text


def _member_row(uid):
    row = get_user(uid)
    if row is None or row["role"] == "guest":              # un invité n'a pas de profil
        raise AccountError("err.forbidden")
    return row


def set_profile(uid, bio, public):
    """Description et visibilité. Un profil est privé par défaut : seuls lui-même, les admins et le propriétaire le voient."""
    _member_row(uid)
    db.run("UPDATE users SET bio=?, profile_public=? WHERE id=?", (clean_bio(bio), 1 if public else 0, uid))


def avatar_dir():
    return os.path.join(config.DATA_DIR, "avatars")


def _avatar_file(uid):
    return os.path.join(avatar_dir(), "%d.webp" % int(uid))


def _render_avatar(raw):
    """Image reçue -> carré centré de AVATAR_PX px en WebP. L'image est toujours ré-encodée : rien de ce que l'utilisateur
    envoie n'est stocké tel quel."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise AccountError("err.avatar_unsupported")
    try:
        im = Image.open(io.BytesIO(raw))
        if im.width * im.height > AVATAR_PIXELS_MAX:
            raise ValueError("trop grande")
        im = ImageOps.exif_transpose(im).convert("RGBA")
        base = Image.new("RGBA", im.size, (17, 17, 56, 255))
        base.alpha_composite(im)
        im = base.convert("RGB")
        side = min(im.size)
        left, top = (im.width - side) // 2, (im.height - side) // 2
        im = im.crop((left, top, left + side, top + side)).resize((AVATAR_PX, AVATAR_PX), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "WEBP", quality=85)
        return out.getvalue()
    except Exception:                                    # noqa: BLE001 - toute image illisible = « image invalide »
        raise AccountError("err.avatar_bad")


def set_avatar(uid, data_url):
    row = _member_row(uid)
    data_url = str(data_url or "")
    if len(data_url) > AVATAR_DATA_MAX:
        raise AccountError("err.avatar_too_big")
    m = _DATA_URL_RE.match(data_url)
    if not m:
        raise AccountError("err.avatar_bad")
    try:
        raw = base64.b64decode(re.sub(r"\s", "", m.group(1)), validate=True)
    except (binascii.Error, ValueError):
        raise AccountError("err.avatar_bad")
    webp = _render_avatar(raw)
    os.makedirs(avatar_dir(), exist_ok=True)
    path = _avatar_file(uid)
    with open(path + ".tmp", "wb") as f:
        f.write(webp)
    os.replace(path + ".tmp", path)
    db.run("UPDATE users SET avatar_v=? WHERE id=?", (max(int(time.time()), (row["avatar_v"] or 0) + 1), uid))


def _drop_avatar_file(uid):
    try:
        os.remove(_avatar_file(uid))
    except OSError:
        pass


def clear_avatar(uid):
    _member_row(uid)
    _drop_avatar_file(uid)
    db.run("UPDATE users SET avatar_v=0 WHERE id=?", (uid,))


def avatar_bytes(uid):
    try:
        with open(_avatar_file(uid), "rb") as f:
            return f.read()
    except OSError:
        return None


def can_see_profile(viewer, target):
    """Soi-même, un admin ou le propriétaire : toujours. Les autres : seulement si le profil est public (et pas banni)."""
    if viewer["id"] == target["id"] or LEVEL.get(viewer["role"], 0) >= LEVEL["admin"]:
        return True
    return bool(target["profile_public"]) and not target["banned"]


def profile_for(viewer, uid):
    target = get_user(uid)
    if target is None or target["role"] == "guest":
        raise AccountError("err.not_found")
    seen = can_see_profile(viewer, target)
    out = {"id": target["id"], "pseudo": target["pseudo"], "visible": seen,
           "public": bool(target["profile_public"]), "self": viewer["id"] == target["id"]}
    if seen:
        out.update(role="banned" if target["banned"] else target["role"], bio=target["bio"], avatar=target["avatar_v"] or None)
    return out


def avatar_for(viewer, uid):
    """Octets de la photo si `viewer` a le droit de la voir, sinon None."""
    target = get_user(uid)
    if target is None or target["role"] == "guest" or not can_see_profile(viewer, target):
        return None
    return avatar_bytes(uid)


def set_theme(uid, theme):
    if theme in (None, ""):
        db.run("UPDATE users SET theme=NULL WHERE id=?", (uid,))
    elif isinstance(theme, str) and _THEME_RE.match(theme):
        db.run("UPDATE users SET theme=? WHERE id=?", (theme, uid))
    else:
        raise AccountError("err.generic")


def accept_terms(uid):
    db.run("UPDATE users SET terms_version=?, terms_at=? WHERE id=?",
           (config.TERMS_VERSION, time.time(), uid))


def logout_everywhere(uid):
    db.run("UPDATE users SET session_version=session_version+1 WHERE id=?", (uid,))
    db.run("DELETE FROM access_tokens WHERE user_id=?", (uid,))


def delete_account(uid, password):
    row = get_user(uid)
    if row["role"] != "guest":
        _require_password(uid, password)
    _drop_avatar_file(uid)
    db.run("DELETE FROM users WHERE id=?", (uid,))


# ── Code d'entrée et jetons d'accès (échange avec le serveur maison) ────

def issue_exchange_code(uid):
    raw = secrets.token_urlsafe(32)
    db.run("INSERT INTO exchange_codes(code_hash,user_id,expires_at) VALUES(?,?,?)",
           (security.sha(raw), uid, time.time() + config.EXCHANGE_TTL))
    return raw


def redeem_exchange_code(raw):
    """Échange un code à usage unique contre (jeton d'accès, compte). None si invalide."""
    if not raw or len(raw) > 200:
        return None
    now = time.time()
    h = security.sha(raw)
    with db.tx() as c:
        cur = c.execute("UPDATE exchange_codes SET used=1 WHERE code_hash=? AND used=0 AND expires_at>?",
                        (h, now))
        if cur.rowcount != 1:
            return None
        row = c.execute("SELECT u.* FROM exchange_codes e JOIN users u ON u.id=e.user_id "
                        "WHERE e.code_hash=?", (h,)).fetchone()
        if not row:
            return None
        token = secrets.token_urlsafe(32)
        c.execute("INSERT INTO access_tokens(token_hash,user_id,session_version,created_at,last_seen) "
                  "VALUES(?,?,?,?,?)", (security.sha(token), row["id"], row["session_version"], now, now))
    return token, row


def user_for_token(raw):
    if not raw or len(raw) > 200:
        return None
    now = time.time()
    h = security.sha(raw)
    row = db.one("SELECT u.*, t.created_at AS t_created, t.last_seen AS t_seen, "
                 "t.session_version AS t_sv FROM access_tokens t JOIN users u ON u.id=t.user_id "
                 "WHERE t.token_hash=?", (h,))
    if not row:
        return None
    if (now - row["t_seen"] > config.ACCESS_IDLE or now - row["t_created"] > config.ACCESS_MAX
            or row["t_sv"] != row["session_version"]):
        db.run("DELETE FROM access_tokens WHERE token_hash=?", (h,))
        return None
    if now - row["t_seen"] > 60:
        db.run("UPDATE access_tokens SET last_seen=? WHERE token_hash=?", (now, h))
    row = _fresh(row)
    touch(row)
    return row


def revoke_token(raw):
    db.run("DELETE FROM access_tokens WHERE token_hash=?", (security.sha(raw or ""),))


# ── Administration (appelée par le serveur maison, au nom d'un admin ou modérateur) ──

def _target(uid):
    row = get_user(uid)
    if not row:
        raise AccountError("err.not_found")
    return row


def list_users(q="", limit=50, exclude_guests=False):
    expire_bans()
    limit = max(1, min(int(limit), 200))
    q = (q or "").strip().lower()
    no_guest = " AND role!='guest'" if exclude_guests else ""
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = db.many("SELECT * FROM users WHERE (pseudo_key LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\')" + no_guest
                       + " ORDER BY id DESC LIMIT ?", (like, like, limit))
    else:
        rows = db.many("SELECT * FROM users WHERE 1=1" + no_guest + " ORDER BY id DESC LIMIT ?", (limit,))
    return [public_user(r) | {"created_at": r["created_at"], "last_seen": r["last_seen"]} for r in rows]


def set_role(actor, uid, role):
    """Seul le propriétaire change les rôles : jamais le sien, jamais celui d'un invité, jamais vers « owner »."""
    if actor["role"] != "owner" or actor["banned"]:
        raise AccountError("err.forbidden")
    target = _target(uid)
    if role not in ASSIGNABLE or target["id"] == actor["id"] or target["role"] in ("guest", "owner") \
            or LEVEL[target["role"]] >= LEVEL[actor["role"]]:
        raise AccountError("err.forbidden")
    db.run("UPDATE users SET role=? WHERE id=?", (role, uid))
    if role != target["role"]:
        mailer.notify("noreply", get_user(uid), "role", role=role)


def is_admin(actor):
    """Admin ou propriétaire, et pas banni."""
    return not actor["banned"] and LEVEL[actor["role"]] >= LEVEL["admin"]


def _can_moderate(actor, target):
    return (not actor["banned"] and LEVEL[actor["role"]] >= LEVEL["moderator"]
            and target["id"] != actor["id"] and LEVEL[target["role"]] < LEVEL[actor["role"]])


def _can_ban(actor, target):
    """Seuls admin et propriétaire bannissent, jamais eux-mêmes ni un invité. Le propriétaire peut bannir tout le
    monde ; un admin seulement les rôles en dessous de modérateur (user, vip)."""
    if not is_admin(actor) or target["id"] == actor["id"] or target["role"] in ("guest", "owner"):
        return False
    return actor["role"] == "owner" or LEVEL[target["role"]] < LEVEL["moderator"]


def ban(actor, uid, reason, comment="", days=None):
    """Suspend le compte (il n'est pas supprimé) et bannit son adresse e-mail. `days` vide ou 0 : définitif."""
    target = _target(uid)
    if not _can_ban(actor, target):
        raise AccountError("err.forbidden")
    if target["banned"]:
        raise AccountError("err.already_banned")
    reason = str(reason or "").strip()
    if reason not in BAN_REASONS:
        raise AccountError("err.bad_ban")
    try:
        days = int(days or 0)
    except (TypeError, ValueError):
        raise AccountError("err.bad_ban")
    if days < 0 or days > BAN_DAYS_MAX:
        raise AccountError("err.bad_ban")
    now = time.time()
    until = now + days * 86400 if days else None
    comment = str(comment or "").strip()[:500]
    with db.tx() as c:
        c.execute("UPDATE users SET banned=1, ban_reason=?, banned_at=?, ban_until=? WHERE id=?", (reason, now, until, uid))
        c.execute("INSERT INTO ban_log(user_id,pseudo,reason,comment,until,by_id,by_pseudo,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (uid, target["pseudo"], reason, comment, until, actor["id"], actor["pseudo"], now))
        if target["email"]:
            c.execute("INSERT OR REPLACE INTO banned_emails(email,reason,banned_at) VALUES(?,?,?)", (target["email"], reason, now))
    mailer.notify("noreply", target, "banned")


def unban(actor, uid):
    target = _target(uid)
    if not _can_ban(actor, target):
        raise AccountError("err.forbidden")
    if not target["banned"]:
        raise AccountError("err.not_banned")
    _end_ban(uid, "lifted", actor["pseudo"])
    mailer.notify("noreply", target, "unbanned")


def list_bans(actor, q="", reason="", kind="", status="", by="", since=None, until=None, limit=200):
    """Historique des bannissements, filtres cumulables. Réservé aux admins et au propriétaire."""
    if not is_admin(actor):
        raise AccountError("err.forbidden")
    expire_bans()
    where, args = [], []
    q = (q or "").strip().lower()
    if q:
        where.append("LOWER(pseudo) LIKE ? ESCAPE '\\'")
        args.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if reason:
        where.append("reason=?"); args.append(reason)
    if kind == "permanent":
        where.append("until IS NULL")
    elif kind == "temporary":
        where.append("until IS NOT NULL")
    if status == "active":
        where.append("ended_at IS NULL")
    elif status in ("lifted", "expired", "deleted"):
        where.append("end_kind=?"); args.append(status)
    if by:
        where.append("by_pseudo=?"); args.append(by)
    if since:
        where.append("created_at>=?"); args.append(float(since))
    if until:
        where.append("created_at<=?"); args.append(float(until))
    limit = max(1, min(int(limit), 500))
    sql = "SELECT * FROM ban_log" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created_at DESC LIMIT ?"
    rows = db.many(sql, tuple(args) + (limit,))
    out = [{"id": r["id"], "user_id": r["user_id"], "pseudo": r["pseudo"], "reason": r["reason"], "comment": r["comment"],
            "until": r["until"], "by": r["by_pseudo"], "created_at": r["created_at"], "ended_at": r["ended_at"],
            "ended_by": r["ended_by"], "status": "active" if r["ended_at"] is None else (r["end_kind"] or "lifted")}
           for r in rows]
    staff = [r["by_pseudo"] for r in db.many("SELECT DISTINCT by_pseudo FROM ban_log WHERE by_pseudo!='' ORDER BY by_pseudo COLLATE NOCASE")]
    return out, staff


def delete_user(actor, uid, ban_email=False, reason=""):
    target = _target(uid)
    if not is_admin(actor) or target["id"] == actor["id"] or LEVEL[target["role"]] >= LEVEL[actor["role"]]:
        raise AccountError("err.forbidden")
    if ban_email and target["email"]:
        db.run("INSERT OR REPLACE INTO banned_emails(email,reason,banned_at) VALUES(?,?,?)",
               (target["email"], (reason or "").strip()[:300], time.time()))
    db.run("UPDATE ban_log SET ended_at=?, end_kind='deleted', ended_by=? WHERE user_id=? AND ended_at IS NULL",
           (time.time(), actor["pseudo"], uid))
    _drop_avatar_file(uid)
    db.run("DELETE FROM users WHERE id=?", (uid,))


def list_banned_emails():
    return [dict(r) for r in db.many("SELECT email,reason,banned_at FROM banned_emails ORDER BY banned_at DESC")]


def unban_email(actor, email):
    if not is_admin(actor):
        raise AccountError("err.forbidden")
    db.run("DELETE FROM banned_emails WHERE email=?", (norm_email(email),))


# ── Invités sans e-mail (compteur et nettoyage demandés par le moniteur) ─

def _days(value):
    try:
        days = int(value)
    except (TypeError, ValueError):
        raise AccountError("err.generic")
    if not 1 <= days <= 3650:                      # 0 viderait aussi les invités actifs
        raise AccountError("err.generic")
    return days


def guest_stats(actor, days):
    """{total, inactive} : nombres seulement. Invité = role « guest » sans e-mail."""
    if actor["banned"] or LEVEL[actor["role"]] < LEVEL["moderator"]:
        raise AccountError("err.forbidden")
    limit = time.time() - _days(days) * 86400
    base = "SELECT COUNT(*) AS n FROM users WHERE role='guest' AND email IS NULL"
    return {"total": db.one(base)["n"], "inactive": db.one(base + " AND last_seen<?", (limit,))["n"]}


def purge_guests(actor, days):
    if not is_admin(actor):
        raise AccountError("err.forbidden")
    limit = time.time() - _days(days) * 86400
    return db.run("DELETE FROM users WHERE role='guest' AND email IS NULL AND last_seen<?", (limit,)).rowcount


# ── Tunnel : adresse et état du serveur maison ──────────────────────────

def record_heartbeat(url):
    from urllib.parse import urlparse
    u = urlparse(url or "")
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.port not in (None, 443) or u.path not in ("", "/") \
            or not host.endswith(config.TUNNEL_SUFFIXES):
        raise AccountError("err.generic")
    db.kv_set("tunnel_url", f"https://{host}")
    db.kv_set("beat_at", time.time())


def set_notice(text, eta=""):
    """Message affiché sur la page « serveur hors ligne » (motif de l'arrêt, retour estimé). Vide = effacé."""
    text, eta = (text or "").strip()[:200], (eta or "").strip()[:60]
    db.kv_set("notice", json.dumps({"text": text, "eta": eta}) if text else "")


def get_notice():
    raw = db.kv_get("notice")
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("text") else None


def server_status():
    url = db.kv_get("tunnel_url")
    beat = float(db.kv_get("beat_at", 0) or 0)
    online = bool(url) and time.time() - beat < config.BEAT_TTL
    return {"online": online, "url": url if online else None}


# ── Nettoyage ───────────────────────────────────────────────────────────

def purge():
    now = time.time()
    db.run("DELETE FROM users WHERE role='guest' AND last_seen<?", (now - config.GUEST_TTL_DAYS * 86400,))
    db.run("DELETE FROM codes WHERE expires_at<?", (now - 3600,))
    db.run("DELETE FROM throttle WHERE reset_at<?", (now,))
    db.run("DELETE FROM exchange_codes WHERE expires_at<?", (now - 3600,))
    db.run("DELETE FROM access_tokens WHERE last_seen<? OR created_at<?",
           (now - config.ACCESS_IDLE, now - config.ACCESS_MAX))


def maybe_purge():
    now = time.time()
    if now - float(db.kv_get("purged_at", 0) or 0) > 3600:
        db.kv_set("purged_at", now)
        purge()
