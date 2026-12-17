# Zevyk — site personnel auto-hébergé <img src="pa/hub/static/favicon.svg" alt="" height="32">

Un site multi-services hébergé sur un Raspberry Pi, accessible depuis une adresse fixe grâce à un petit relais gratuit.
Python partout, pas de base de comptes sur le serveur maison : les comptes vivent ailleurs (voir « Le relais »).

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

## Démarrage et installation

Un seul installateur (`system/install.sh`) pour toutes les machines : il détecte `pacman` ou `apt` et prépare tout (paquets, utilisateur dédié sans droits, environnement Python, services).

1. **Préparer la clé du site** : partition ext4 d'étiquette `SITE`, avec `site-version`, `system/` et `site/`.
2. **Installer** : monter la clé, lancer `sudo bash system/install.sh`, démonter, redémarrer.
3. **Au démarrage** : un script cherche la clé USB, la vérifie, la monte, compare les versions, met à jour système et dépendances si besoin, puis lance le site.
4. **Clé retirée** : le site s'arrête et attend la prochaine clé. Pour la retirer proprement, arrêter le service de montage d'abord.

Remplacer la clé : copier toute la partition sur la nouvelle, la brancher, rien d'autre.
Test possible sur un PC avec une clé simulée par un fichier image (`--test-loop`).

## Mises à jour

- **Site** : modifier `site/` sur la clé, puis incrémenter `site.version` dans `site-version`.
- **Fichiers système** : modifier `system/`, incrémenter le numéro du fichier concerné ; appliqué au démarrage suivant.
- **Dépendances** : versions exactes dans `site-version` (`yt-dlp` suit toujours la dernière version).
- **Relais PythonAnywhere** : incrémenter `pa.version` ; le dossier `pa/` est envoyé tout seul (ou par un bouton du moniteur) avec sauvegarde et retour automatique en arrière si la mise à jour échoue.
- **Dépôt GitHub** : un bouton du moniteur publie le code en respectant `.gitignore`.

## Licence

Tous droits réservés — code visible, non réutilisable. Voir `LICENSE`.
