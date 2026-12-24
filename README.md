# Zevyk Website — site personnel auto-hébergé <img src="pa/hub/static/favicon.svg" alt="" height="32">

**Zevyk Website** : des services gratuits, réunis au même endroit et hébergés à la maison sur un Raspberry Pi.

- **Gratuit** : aucun paiement demandé.
- **Sans inscription** : tu peux commencer en invité, puis créer un compte.
- **Installable** : ajoute le site à ton appareil comme une application.

## Vue d'ensemble

```
Visiteur
   │
   ▼
Relais PythonAnywhere (adresse fixe)        comptes · connexion · invités · conditions
   │   affiche le serveur dans une iframe
   ▼
Tunnel Cloudflare (adresse temporaire)
   │
   ▼
nginx ──► services (un thread et un port chacun)   Raspberry Pi
```

Le serveur maison n'a ni mot de passe ni cookie. Le relais lui donne un code à usage unique (60 s), qu'il échange contre une session.
Toutes les ~2 minutes, il redemande l'état du compte : un ban, un changement de rôle, de thème ou de langue s'applique tout seul.

## Arborescence

```
clé du site (ext4)
├── site-version      versions de tout : site, relais, fichiers système, dépendances
├── system/           démarrage et mises à jour (installateur, script de vérification)
├── pa/               code du relais, envoyé automatiquement à PythonAnywhere (avec son propre dossier lang/)
└── site/
    ├── start_server.py   lance tout : services, nginx, tunnel
    ├── core/             le socle commun (accès, rôles, thèmes, langues, sidebar)
    ├── services/         un dossier par service
    ├── lang/             les textes : un dossier par langue (en = la source, manual/ = corrections à la main)
    └── data/             données des services et thèmes
```

## Le socle

- **Un seul processus Python** : `start_server.py` lance chaque service dans son thread, sur son propre port (voir `port.md`).
- **Services** : un dossier = un service. On copie `services/_template`, on choisit un port et un rôle minimum ; tuile d'accueil, sidebar, droits, thème et langue sont automatiques.
- **Thèmes** : un fichier JSON dans `data/themes/` = un thème (les thèmes saisonniers ont leurs dates). Seul le propriétaire en publie ; chacun choisit le sien, enregistré sur son compte.
- **Langues** : l'anglais est la source (`lang/en/`, un fichier par service + `common.json` pour le socle) ; le français est une traduction. Une langue = un dossier de `lang/`,
  ses corrections faites à la main sont dans `lang/manual/<langue>/` (elles passent avant la traduction automatique et ne sont jamais écrasées). Un dossier dont le `_meta.json`
  dit `"status": "draft"` reste invisible jusqu'à son activation. Le serveur maison et le relais ont chacun leur propre `lang/` (`site/lang/`, `pa/lang/`) : rien n'est partagé.
  Le détail est en tête de `core/i18n.py`.
- **Réglages** : secrets et ports dans `site/.env` (jamais publié).

## Rôles

| Rôle | En bref |
|---|---|
| `guest` | invité : compte temporaire sans e-mail, services publics seulement, convertible en vrai compte |
| `user` | compte vérifié par e-mail |
| `vip` | droits étendus (quotas, logs) |
| `moderator` | modération, accès technique limité |
| `admin` | administration du site |
| `owner` | propriétaire, unique : seul à attribuer les rôles |
| *banni* | drapeau, pas un rôle : ne voit que la page d'assistance |

Chaque service déclare son rôle minimum et ses droits fins ; ils se règlent dans son `service.json`.

## Le relais PythonAnywhere (`pa/`)

Comptes, connexion (e-mail + mot de passe + code de vérification), invités automatiques, conditions d'utilisation, et page qui affiche le serveur.

```
1. Le visiteur ouvre l'adresse fixe
2. Le relais vérifie que le serveur répond (sinon : page « hors ligne »)
3. Pas de compte ? un invité est créé automatiquement
4. Le relais délivre un code à usage unique → iframe vers le tunnel
5. Le serveur maison échange le code contre une session et sert la page
```

Le serveur maison signale sa présence au relais à intervalle régulier (et lui communique l'adresse du tunnel).

## Accès de secours

Sans PythonAnywhere, le propriétaire peut entrer avec un mot de passe (`RESCUE_PASSWORD` dans `site/.env`) : sur le réseau local (`http://<ip-du-serveur>:5080/`), ou par l'adresse du tunnel avec en plus un code envoyé par e-mail.

## Licence

Tous droits réservés — code visible, non réutilisable. Voir `LICENSE`.

## Zevyk Website en ligne

- [Accueil du site](https://zevyk.pythonanywhere.com/)
- [Présentation de Zevyk Website](https://zevyk.pythonanywhere.com/about)
- [Créer un compte](https://zevyk.pythonanywhere.com/register)
- [Se connecter](https://zevyk.pythonanywhere.com/login)
- [Conditions d’utilisation](https://zevyk.pythonanywhere.com/terms)