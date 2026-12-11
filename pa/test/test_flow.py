# coding: utf-8
"""Test de bout en bout, sans réseau : python tests/test_flow.py"""
import os
import re
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["HUB_DATA_DIR"] = os.path.join(tmp, "data")
os.environ["HUB_ENV_FILE"] = os.path.join(tmp, ".env")
os.environ["SECRET_KEY"] = "k" * 40
os.environ["SERVER_SECRET"] = "s" * 40
os.environ["OWNER_EMAIL"] = "boss@example.org"       # le propriétaire : seul lui change les rôles (voir test_owner.py)
os.environ["TUNNEL_HOST_SUFFIXES"] = ".trycloudflare.com"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hub import accounts, create_app, mailer  # noqa: E402

app = create_app()
B = "https://pa.test"
H = {"X-Server-Secret": "s" * 40}
passed = 0


def check(name, cond):
    global passed
    if not cond:
        print("ÉCHEC :", name)
        sys.exit(1)
    passed += 1
    print("ok  ", name)


def csrf(c, path="/login"):
    html = c.get(path, base_url=B).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', html).group(1)


def last_code():
    return re.search(r"\b(\d{6})\b", mailer.outbox[-1]["body"]).group(1)


def signup(c, email, pseudo, pw="motdepasse-long", lang_path="/register"):
    r = c.post("/register", data={"_csrf": csrf(c, lang_path), "action": "send", "email": email, "pseudo": pseudo,
                                  "password": pw, "terms": "1"}, base_url=B)
    assert r.status_code == 302, r.status_code
    r = c.post("/register", data={"_csrf": csrf(c, "/register"), "action": "create", "code": last_code(),
                                  "terms": "1"}, base_url=B)
    return r


# ── Pages publiques et langues ──
c = app.test_client()
r = c.get("/login", base_url=B, headers={"Accept-Language": "fr-FR,fr;q=0.9"})
check("login en français selon le navigateur", "Connexion" in r.get_data(as_text=True))
r = c.get("/login?lang=en", base_url=B)
check("changement de langue ?lang=en", "Log in" in r.get_data(as_text=True))
check("CSP présente", "frame-ancestors 'none'" in r.headers["Content-Security-Policy"])
check("conditions complètes FR", "Données personnelles" in c.get("/terms?lang=fr", base_url=B).get_data(as_text=True))
check("POST sans CSRF refusé", c.post("/login", data={"email": "a@b.fr"}, base_url=B).status_code == 400)

# ── Inscription avec code mail ──
r = signup(c, "alice@example.org", "alice")
check("inscription + code => connecté", r.status_code == 302 and r.headers["Location"].endswith("/"))
alice = accounts.get_user(1)
check("rôle user, conditions acceptées", alice["role"] == "user" and alice["terms_version"] == accounts.config.TERMS_VERSION)

# ── Pas de fuite d'existence d'un compte ──
c2 = app.test_client()
n = len(mailer.outbox)
r = c2.post("/register", data={"_csrf": csrf(c2, "/register"), "action": "send", "email": "alice@example.org",
                               "pseudo": "alice2", "password": "motdepasse-long", "terms": "1"}, base_url=B)
check("email déjà pris : même réponse", r.status_code == 302 and r.headers["Location"].endswith("/register"))
check("email déjà pris : mail d'avertissement", len(mailer.outbox) == n + 1 and "already" not in mailer.outbox[-1]["to"]
      and mailer.outbox[-1]["to"] == "alice@example.org")

# ── Mauvais code, mauvais mot de passe ──
r = c2.post("/register", data={"_csrf": csrf(c2, "/register"), "action": "create", "code": "000000", "terms": "1"}, base_url=B)
check("code faux refusé (même réponse qu'une vraie inscription)", r.status_code == 200 and "Incorrect code" in r.get_data(as_text=True))
check("toujours pas connecté", c2.get("/account", base_url=B).status_code == 302)
r = c2.post("/login", data={"_csrf": csrf(c2), "email": "alice@example.org", "password": "faux"}, base_url=B)
check("mauvais mot de passe", "incorrect" in r.get_data(as_text=True).lower() or "Incorrect" in r.get_data(as_text=True))

# ── Propriétaire via OWNER_EMAIL, invité, conversion ──
boss = app.test_client()
signup(boss, "boss@example.org", "boss")
check("OWNER_EMAIL => owner", accounts.get_user(2)["role"] == "owner")

def open_session(client, go="/"):
    """Ce que fait la page de vérification : charge la coque, puis demande la session."""
    html = client.get("/", base_url=B).get_data(as_text=True)
    tok = re.search(r'data-csrf="([^"]+)"', html).group(1)
    return client.post("/session", json={"go": go}, headers={"X-CSRF-Token": tok}, base_url=B)


accounts.record_heartbeat("https://abc-def.trycloudflare.com")      # serveur en ligne (pour l'ouverture de session)
g = app.test_client()
r = g.get("/", base_url=B)
check("coque en ligne : étapes de vérification, pas d'iframe avant la vérification",
      'data-step="identity"' in r.get_data(as_text=True) and "<iframe" not in r.get_data(as_text=True))
check("CSP : connexion et iframe vers le tunnel seulement",
      "connect-src 'self' https://abc-def.trycloudflare.com" in r.headers["Content-Security-Policy"]
      and "frame-src https://abc-def.trycloudflare.com" in r.headers["Content-Security-Policy"])
r = g.post("/session", json={}, base_url=B)
check("ouverture de session sans CSRF refusée", r.status_code == 400 and accounts.get_user(3) is None)
r = open_session(g)
guest = accounts.get_user(3)
check("invité créé automatiquement", r.status_code == 200 and guest and guest["role"] == "guest"
      and guest["pseudo"].startswith("Guest-") and "/_pa/enter?code=" in r.json["entry"])
r2 = open_session(g)
check("le même visiteur garde le même invité", r2.status_code == 200 and accounts.get_user(4) is None)
r = g.post("/logout", data={"_csrf": csrf(g)}, base_url=B)
check("un invité ne peut pas se déconnecter", r.status_code == 302 and open_session(g).status_code == 200
      and accounts.get_user(4) is None)
check("un invité peut ouvrir la page de connexion", g.get("/login", base_url=B).status_code == 200)
signup(g, "gina@example.org", "gina", lang_path="/register")
gina = accounts.get_user(3)
check("invité converti, même identifiant", gina["role"] == "user" and gina["email"] == "gina@example.org")

# ── Coque : hors ligne puis en ligne ──
accounts.db.kv_set("beat_at", 0)                                      # le serveur s'éteint
_off = c.get("/", base_url=B).get_data(as_text=True)
head = _off.split("</header>")[0]
check("coque hors ligne : message « reviens plus tard », pas de retry", 'class="offline"' in _off
      and ("Reviens un peu plus tard" in _off or "Please come back" in _off)
      and "Réessayer" not in _off and "Try again" not in _off and "retry" not in _off.lower())
check("coque hors ligne : pas de bouton Accueil dans la barre", "Home</a>" not in head and ">Accueil</a>" not in head)
check("hors ligne : pas de session créée", c.post("/session", json={}, headers={"X-CSRF-Token": "x"}, base_url=B).status_code in (400, 503))
r = app.test_client().post("/api/notice", headers=H, json={"text": "Maintenance <b>courte</b>", "eta": "18 h"})
page = c.get("/", base_url=B).get_data(as_text=True)
check("motif affiché (échappé) avec l'heure de retour", r.status_code == 200 and "Maintenance &lt;b&gt;courte&lt;/b&gt;" in page and "18 h" in page)
check("notice sans secret refusée", app.test_client().post("/api/notice", json={"text": "x"}).status_code == 401)
app.test_client().post("/api/notice", headers=H, json={"text": ""})
check("motif effacé", "Maintenance" not in c.get("/", base_url=B).get_data(as_text=True))
check("échec de vérification : page dédiée", "Connexion impossible" in c.get("/offline?why=check", base_url=B, headers={"Accept-Language": "fr"}).get_data(as_text=True)
      or "Connection failed" in c.get("/offline?why=check", base_url=B).get_data(as_text=True))
check("why inconnu ignoré", "reason_" not in c.get("/offline?why=<script>", base_url=B).get_data(as_text=True))
check("heartbeat sans secret refusé", app.test_client().post("/api/heartbeat", json={"url": "https://x.trycloudflare.com"}).status_code == 401)
check("heartbeat URL non autorisée refusée", app.test_client().post("/api/heartbeat", headers=H, json={"url": "https://evil.example.com"}).status_code == 400)
check("heartbeat accepté", app.test_client().post("/api/heartbeat", headers=H, json={"url": "https://abc-def.trycloudflare.com"}).status_code == 200)
r = c.get("/monitor/", base_url=B)        # « /?go=/monitor/ » redirige maintenant vers ce chemin profond
html = r.get_data(as_text=True)
check("coque : page de vérification vers le tunnel", 'data-origin="https://abc-def.trycloudflare.com"' in html
      and 'data-go="/monitor/"' in html and "<iframe" not in html)
check("CSP frame-src limitée au tunnel", "frame-src https://abc-def.trycloudflare.com;" in r.headers["Content-Security-Policy"])
r = open_session(c, "/monitor/")
check("session : adresse d'entrée vers le tunnel avec le go", r.status_code == 200
      and r.json["entry"].startswith("https://abc-def.trycloudflare.com/_pa/enter?code=") and "go=%2Fmonitor%2F" in r.json["entry"])
code = re.search(r"code=([^&]+)", r.json["entry"]).group(1)
check("go externe ignoré", "evil" not in c.get("/?go=//evil.com", base_url=B).get_data(as_text=True))

# ── API : échange à usage unique, /me, prefs ──
api = app.test_client()
check("exchange sans secret refusé", api.post("/api/exchange", json={"code": code}).status_code == 401)
r = api.post("/api/exchange", headers=H, json={"code": code})
check("exchange ok", r.status_code == 200 and r.json["user"]["pseudo"] == "alice")
token = r.json["access_token"]
check("exchange rejoué refusé", api.post("/api/exchange", headers=H, json={"code": code}).status_code == 401)
A = dict(H, Authorization="Bearer " + token)
check("/me", api.get("/api/me", headers=A).json["user"]["role"] == "user")
check("/me sans jeton refusé", api.get("/api/me", headers=H).status_code == 401)
r = api.post("/api/me/prefs", headers=A, json={"theme": "ocean", "lang": "fr"})
check("prefs thème+langue", r.json["user"]["theme"] == "ocean" and r.json["user"]["lang"] == "fr")
check("thème invalide refusé", api.post("/api/me/prefs", headers=A, json={"theme": "../x"}).status_code == 400)

# ── Rôles, ban, suppression ──
def api_login(client_web):
    code = re.search(r"code=([^&\"]+)", open_session(client_web).json["entry"]).group(1)
    r = api.post("/api/exchange", headers=H, json={"code": code})
    return dict(H, Authorization="Bearer " + r.json["access_token"])

BA = api_login(boss)
check("user ne liste pas les comptes", api.get("/api/admin/users", headers=A).status_code == 403)
check("admin liste les comptes", len(api.get("/api/admin/users", headers=BA).json["users"]) == 3)
check("recherche", len(api.get("/api/admin/users?q=ali", headers=BA).json["users"]) == 1)
check("owner => vip", api.post("/api/admin/users/1/role", headers=BA, json={"role": "vip"}).status_code == 200)
check("rôle visible côté /me", api.get("/api/me", headers=A).json["user"]["role"] == "vip")
check("vip ne change pas les rôles", api.post("/api/admin/users/3/role", headers=A, json={"role": "admin"}).status_code == 403)
check("rôle invalide refusé", api.post("/api/admin/users/1/role", headers=BA, json={"role": "root"}).status_code == 403)
check("owner ne se change pas lui-même", api.post("/api/admin/users/2/role", headers=BA, json={"role": "user"}).status_code == 403)
api.post("/api/admin/users/3/role", headers=BA, json={"role": "moderator"})
gina_c = app.test_client()
r = gina_c.post("/login", data={"_csrf": csrf(gina_c), "email": "gina@example.org", "password": "motdepasse-long"}, base_url=B)
GA = api_login(gina_c)
check("modérateur bannit un vip", api.post("/api/admin/users/1/ban", headers=GA, json={"reason": "spam"}).status_code == 200)
r = api.get("/api/me", headers=A)
check("banni => rôle banned + motif", r.json["user"]["role"] == "banned" and r.json["user"]["ban_reason"] == "spam")
r = c.get("/", base_url=B)
check("banni redirigé vers /banned", r.status_code == 302 and r.headers["Location"].endswith("/banned"))
check("page banni avec motif", "spam" in c.get("/banned", base_url=B).get_data(as_text=True))
check("modérateur ne bannit pas un admin", api.post("/api/admin/users/2/ban", headers=GA, json={}).status_code == 403)
check("modérateur ne change pas les rôles", api.post("/api/admin/users/1/role", headers=GA, json={"role": "user"}).status_code == 403)
check("débannir", api.post("/api/admin/users/1/unban", headers=GA).status_code == 200)
check("rôle vip conservé après débannissement", api.get("/api/me", headers=A).json["user"]["role"] == "vip")
check("admin supprime + bannit l'e-mail", api.delete("/api/admin/users/1", headers=BA, json={"ban_email": True}).status_code == 200)
check("jeton d'un compte supprimé invalide", api.get("/api/me", headers=A).status_code == 401)
n = len(mailer.outbox)
c3 = app.test_client()
c3.post("/register", data={"_csrf": csrf(c3, "/register"), "action": "send", "email": "alice@example.org", "pseudo": "alice",
                           "password": "motdepasse-long", "terms": "1"}, base_url=B)
check("e-mail banni : aucun envoi", len(mailer.outbox) == n)

# ── Mot de passe oublié, changement de mot de passe, conditions ──
c4 = app.test_client()
signup(c4, "bob@example.org", "bob")
bob_tok = api_login(c4)
r = c4.post("/forgot", data={"_csrf": csrf(c4, "/forgot"), "email": "bob@example.org"}, base_url=B)
r = c4.post("/reset", data={"_csrf": csrf(c4, "/reset"), "code": last_code(), "password": "nouveau-mdp-long"}, base_url=B)
check("reset ok", r.status_code == 302 and r.headers["Location"].endswith("/login"))
check("reset révoque les jetons", api.get("/api/me", headers=bob_tok).status_code == 401)
r = c4.post("/login", data={"_csrf": csrf(c4), "email": "bob@example.org", "password": "nouveau-mdp-long"}, base_url=B)
check("connexion avec le nouveau mot de passe", r.status_code == 302)
r = c4.post("/account", data={"_csrf": csrf(c4, "/account"), "action": "password", "current": "nouveau-mdp-long",
                              "new": "encore-un-autre-mdp"}, base_url=B)
check("changement de mot de passe, session conservée", c4.get("/account", base_url=B).status_code == 200)

accounts.config.TERMS_VERSION = "999"
r = c4.get("/account", base_url=B)
check("nouvelle version des conditions => ré-acceptation", r.status_code == 302 and "/terms/accept" in r.headers["Location"])
r = c4.post("/terms/accept", data={"_csrf": csrf(c4, "/terms/accept"), "terms": "1"}, base_url=B)
check("conditions ré-acceptées", c4.get("/account", base_url=B).status_code == 200)

# ── Limitation de débit ──
c5 = app.test_client()
for _ in range(10):
    c5.post("/login", data={"_csrf": csrf(c5), "email": "bob@example.org", "password": "x"}, base_url=B)
r = c5.post("/login", data={"_csrf": csrf(c5), "email": "bob@example.org", "password": "encore-un-autre-mdp"}, base_url=B)
check("trop d'essais => bloqué même avec le bon mot de passe", r.status_code == 200)

# ── Nettoyage des invités inactifs ──
accounts.db.run("DELETE FROM users WHERE role='guest'")
gid = accounts.create_guest("en")["id"]
accounts.db.run("UPDATE users SET last_seen=0 WHERE id=?", (gid,))
accounts.purge()
check("invité inactif supprimé", accounts.get_user(gid) is None)

print(f"\n{passed} vérifications passées")
