# Coque PythonAnywhere (v2)

Comptes, connexion, invités, conditions d'utilisation, langues (FR/EN) et page qui affiche ton serveur maison dans une iframe.
Le serveur maison n'a **aucun mot de passe ni cookie** : il échange un code à usage unique contre un jeton d'accès, puis interroge cette API.

## Installation sur PythonAnywhere
1. Envoie le dossier `pa/` (par exemple dans `~/pa`), puis dans une console Bash : `pip install --user -r requirements.txt`.
2. Onglet **Web** : nouvelle app « Manual configuration » (Python 3.10+). Dans le fichier WSGI, remplace tout par :
   ```python
   import sys
   sys.path.insert(0, "/home/TON_PSEUDO/pa")
   from wsgi import application
   ```
3. Reload. Au premier lancement, `pa/.env` est créé avec des secrets aléatoires. Ouvre-le et règle au minimum :
   `SITE_NAME`, `OWNER_EMAIL` (ton adresse : le compte qui la porte devient propriétaire), `ADMIN_EMAILS` (facultatif : adresses dont le compte devient admin à l'inscription), `UPDATE_SECRET`, `SMTP_*`, `SUPPORT_EMAIL`.
4. Copie `SERVER_SECRET` : ton serveur maison en aura besoin (`PA_SERVER_SECRET`).

Sans SMTP configuré, les codes sont écrits dans les logs (onglet Web > Error log) : pratique pour tester.

## Tester en local
    pip install -r requirements.txt
    python tests/test_flow.py      # 58 vérifications, sans réseau

## Contrat avec le serveur maison
Toutes les routes `/api/*` exigent `X-Server-Secret: <SERVER_SECRET>`. Celles qui parlent d'un utilisateur exigent aussi `Authorization: Bearer <jeton d'accès>`.

| Route | Rôle |
|---|---|
| `POST /api/heartbeat` `{"url": "https://xxx.trycloudflare.com"}` | à envoyer toutes les ~20 s : publie l'adresse du tunnel et prouve que le serveur est en ligne (plus besoin du gist) |
| `POST /api/exchange` `{"code": ...}` | échange le code reçu dans `/_pa/enter?code=...&go=...` contre `{access_token, user}` |
| `GET /api/me` | état à jour du compte (rôle, ban, thème, langue) : à rafraîchir toutes les ~2 min |
| `POST /api/me/prefs` `{"theme":..., "lang":...}` | sauvegarde le thème et la langue sur le compte |
| `POST /api/logout` | révoque le jeton |
| `GET /api/admin/users?q=`, `POST /api/admin/users/<id>/role|ban|unban`, `DELETE /api/admin/users/<id>`, `GET/DELETE /api/admin/banned-emails` | administration (moderator : liste, ban, unban ; admin : tout) |

`user` contient : `id, pseudo, email, role` (`guest|user|vip|moderator|admin|banned`), `base_role, is_guest, lang, theme, banned, ban_reason, terms_ok`.

La coque envoie l'iframe vers `https://<tunnel>/_pa/enter?code=<code à usage unique, 60 s>&go=<chemin>`.
Le serveur maison peut parler à la coque avec `parent.postMessage({type: "pa:expired" | "pa:account" | "pa:logout"}, PA_ORIGIN)`.

## Rôles

`guest` < `user` < `vip` < `moderator` < `admin` < `owner`. Un seul `owner`, garanti par la base (index unique) : le compte
qui porte `OWNER_EMAIL`, à l'inscription ou à la connexion, tant qu'il n'y en a pas déjà un. Jamais rétrogradé
automatiquement, jamais donné par l'API. Seul lui change les rôles (vers `user`, `vip`, `moderator` ou `admin`). La modération
se fait par niveaux : personne ne touche un compte de niveau égal ou supérieur.
Changer de propriétaire se fait à la main : `UPDATE users SET role='admin' WHERE role='owner';` puis connexion du nouveau
compte (dont l'adresse est dans `OWNER_EMAIL`).
Au premier démarrage après la mise à jour, la base est migrée seule (sauvegarde dans `data/backups/`, tout est annulé en cas d'échec).

## Mise à jour

Le dossier se met à jour tout seul par `system/pa_push.py` (clé du site) : voir `docs/doc-pa-maj.md`.

## Rôles et règles
- Niveaux : guest < user < vip < moderator < admin ; « banni » est un drapeau (le rôle d'origine est conservé et revient au débannissement).
- Modérateur : liste les comptes, bannit/débannit plus bas que lui. Admin : en plus, attribue les rôles (user, vip, moderator, admin) et supprime des comptes (avec option « bannir l'e-mail »). Personne ne peut agir sur un niveau égal ou supérieur, ni sur lui-même.
- Invités : compte sans e-mail, supprimé après 30 jours d'inactivité, convertible en vrai compte (même identifiant).

## Ajouter une langue
Copie `hub/locales/en.json` en `hub/locales/xx.json`, change `_meta.name`, traduis, et ajoute `hub/templates/terms/xx.html` pour les conditions (sinon la version anglaise s'affiche). Rien d'autre à modifier.

## Conditions d'utilisation
Textes dans `hub/templates/terms/` (modèles à relire, pas des conseils juridiques). Quand tu modifies le contenu, change le numéro dans `hub/templates/terms/VERSION` : tous les comptes devront les accepter à nouveau. Les clauses courtes affichées à l'inscription sont dans `terms.short.*` de chaque fichier de langue.

## Sécurité en place
Mots de passe hachés (scrypt), codes e-mail hachés avec limite d'essais, anti-énumération de comptes, limitation de débit (connexion, inscription, envoi de mails), CSRF, cookies `Secure/HttpOnly/SameSite=Lax`, CSP stricte (aucun script ou style inline, `frame-src` limité au tunnel), codes d'entrée à usage unique de 60 s, jetons d'accès stockés hachés et révoqués au changement de mot de passe.

## Page d'accueil (v1.2.0)

- Le visiteur n'a plus de page de connexion obligatoire : la page `/` vérifie le serveur (joignable → identité → session → chargement),
  ouvre **automatiquement une session invité** s'il n'est pas connecté, puis affiche l'iframe. L'invité se connecte plus tard via la sidebar (« Se connecter »).
- Vérification : la page lit `/_pa/health` du serveur maison depuis le navigateur (CORS limité à l'adresse de PA) et n'accepte que **sa** réponse JSON ;
  l'iframe reste cachée jusqu'au message `pa:ready` de la page du serveur, puis `pa:alive` toutes les 20 s (sans signal pendant 150 s : retour à la vérification).
- Si une étape échoue : page de présentation (`/offline?why=check`) avec un message « reviens plus tard ». Aucun nouvel essai automatique ni bouton « Réessayer » : inutile tant que le serveur est hors ligne.
- Page hors ligne : le motif (`/api/notice`) s'il existe, sinon les causes possibles (mise à jour, maintenance ou panne).
- Espace « Mon compte » : chaque option (langue, pseudo, mot de passe, e-mail, sessions, suppression) est un menu déroulant ; celui qu'on vient d'utiliser reste ouvert.
- Création d'invités limitée à 10 par heure et par adresse IP. Un invité n'a pas de bouton de déconnexion ; la déconnexion d'un vrai compte rouvre un invité.
- Motif affiché quand le serveur est hors ligne : `POST /api/notice` (en-tête `X-Server-Secret`) avec `{"text": "...", "eta": "18 h"}` ; `{"text": ""}` efface.
- Inscription en une page : « Envoyer le code » puis « Créer mon compte » (plus de page `/verify`, plus de `/guest`).
