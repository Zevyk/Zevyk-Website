# coding: utf-8
"""Rôles et utilisateur courant. Les comptes eux-mêmes vivent sur PythonAnywhere."""
from dataclasses import dataclass
from typing import Optional

# Niveaux : un rôle donne accès à tout ce que donnent les rôles en dessous.
LEVELS = {"banned": -1, "guest": 0, "user": 1, "vip": 2, "moderator": 3, "admin": 4, "owner": 5}
ASSIGNABLE_ACCESS = ("guest", "user", "vip", "moderator", "admin", "owner")


@dataclass(frozen=True)
class User:
    id: int
    pseudo: str
    email: Optional[str]
    role: str                 # "banned" si banni, sinon le rôle réel
    base_role: str
    is_guest: bool
    lang: Optional[str]
    theme: Optional[str]
    banned: bool
    ban_reason: str
    terms_ok: bool
    ban_until: Optional[float] = None       # fin d'un bannissement temporaire (rien : définitif)
    fx: Optional[str] = None                # animations de fond : auto | on | off (None : jamais réglé sur PA)
    avatar: Optional[int] = None            # version de la photo de profil (None : pas de photo)

    @classmethod
    def from_api(cls, d):
        return cls(
            id=int(d["id"]), pseudo=str(d["pseudo"]), email=d.get("email"),
            role=d.get("role") if d.get("role") in LEVELS else "guest",
            base_role=d.get("base_role") or "guest", is_guest=bool(d.get("is_guest")),
            lang=d.get("lang"), theme=d.get("theme"), banned=bool(d.get("banned")),
            ban_reason=d.get("ban_reason") or "", terms_ok=bool(d.get("terms_ok")),
            ban_until=d.get("ban_until") or None, fx=d.get("fx") if d.get("fx") in ("auto", "on", "off") else None,
            avatar=d.get("avatar") if isinstance(d.get("avatar"), int) and d.get("avatar") > 0 else None,
        )

    @property
    def level(self):
        return LEVELS.get(self.role, 0)

    def at_least(self, role):
        """Vrai si l'utilisateur a au moins ce rôle (jamais vrai pour un banni)."""
        return (not self.banned) and self.level >= LEVELS[role]
