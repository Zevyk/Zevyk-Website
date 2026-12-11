# Serveur maison (v2)

Tourne sur ton PC. Il n'a **aucun mot de passe ni cookie** : les comptes vivent sur PythonAnywhere (dossier `pa/`).
La coque PA affiche ce serveur dans une iframe et lui donne un code à usage unique ; le serveur l'échange contre une session.

```
home/
├── start_server.py        lance tout (services, nginx ou proxy de secours, tunnel Cloudflare, heartbeat vers PA)
├── .env                   créé au premier lancement : PA_URL, PA_SERVER_SECRET, ports
├── core/                  la base commune (ne change presque jamais)
│   ├── pa.py              appels vers PythonAnywhere          ├── sessions.py   sessions en mémoire (id dans l'URL)
│   ├── auth.py            rôles et utilisateur courant       ├── registry.py   découverte des services
│   ├── web.py             fabrique Flask : accès, thème, langue, CSRF, sidebar, CSP
│   ├── gateway.py         /_pa/enter : code -> session        ├── nginx.py / devproxy.py   routage
│   ├── themes.py  i18n.py templates/ static/ locales/
├── services/
│   ├── accueil/           tuiles des services accessibles
│   ├── support/           assistance : demandes, messages, prise en charge par un modérateur, notes internes (voir plus bas)
│   ├── youtube/           téléchargeur YouTube : MP4 ou MP3, métadonnées, limites par jour (voir plus bas)
│   ├── monitor/           moniteur : stats en direct, logs du journal, terminal, comptes, services, fichiers (voir plus bas)
│   └── _template/         modèle pour créer un service (voir son README)
├── data/themes/*.json     un fichier = un thème (déposer un fichier suffit)
└── tests/test_home.py     78 vérifications contre le vrai code de la coque PA
```

## Mise en route
1. `pip install -r requirements.txt` (Flask + waitress).
2. Sur Arch : `sudo pacman -S nginx cloudflared` (nginx est facultatif : sans lui, un proxy Python de secours est utilisé).
3. Lance une première fois `python start_server.py` : il crée `.env`. Renseigne `PA_URL` (ex. `https://toi.pythonanywhere.com`)
   et `PA_SERVER_SECRET` (= `SERVER_SECRET` du `.env` de PythonAnywhere), puis relance.
4. `python start_server.py --check` vérifie la config et les services sans rien démarrer.
5. Ouvre ton site PythonAnywhere : connecte-toi, la coque affiche ton serveur.
   (Pour tester sans Cloudflare : `--no-tunnel`.)

## Comment ça circule
- Le tunnel pointe sur nginx (127.0.0.1:8080). Chaque service a son thread et son port ; nginx route `/s/<session>/<service>/...`
  vers le bon port en retirant le préfixe, et transmet la session dans `X-Sid` (toujours écrasé : non falsifiable).
- La session est un identifiant dans l'URL, invisible puisque tout est dans l'iframe. Pas de journal d'accès nginx : l'identifiant n'est jamais écrit.
- Toutes les 2 minutes, le serveur redemande à PA l'état du compte : un ban, un changement de rôle, de thème ou de langue s'applique tout seul.
- Si PA est injoignable, l'état connu est gardé 15 minutes.
- Si la session expire, la page demande à la coque de se recharger (nouveau code, rien à retaper).

## Rôles
`guest < user < vip < moderator < admin` ; un compte banni n'accède qu'aux services avec `"allow_banned": true` (c'est le cas de `support`).
Chaque service déclare le rôle minimum (`access`) ; les droits plus fins se déclarent dans `perms` et se testent avec `@require("droit")` ou `can("droit")`.

## Thèmes et langues
- Thème : un JSON dans `data/themes/` (variables CSS). Les thèmes saisonniers (`availability`) ne sont choisissables que pendant leur période.
  Seul toi publies des thèmes ; chaque utilisateur choisit le sien dans la sidebar, et il est enregistré sur son compte PA.
- Langues : `core/locales/xx.json` (+ `services/<id>/locales/xx.json`). Ajouter une langue = ajouter un fichier ; le texte absent retombe sur l'anglais.

## Créer un service
Voir `services/_template/README.md` : copier le dossier, choisir un port, écrire `register(app, svc)`. La tuile, la sidebar, les droits, le thème et la langue sont automatiques.

## Moniteur (`services/monitor`, port 5110)
| Rôle | Ce qu'il voit |
|---|---|
| invité, user | CPU, RAM, température, test de ping, services actifs ou non (sans les ports), mise à jour chaque seconde |
| vip | + logs du serveur (`journalctl` en direct), filtre par source, recherche |
| moderator | + terminal (vrai shell sous le compte Unix `moderateur`), ses propres lignes de commande, liste des comptes (sans les invités) et compteur d'invités |
| admin | + terminal sous le compte Unix `admin` (sudo, mot de passe demandé), toutes les commandes tapées, suppression des invités inactifs, onglet Services (ports, démarrer / arrêter / redémarrer un service ou tout le serveur), fichiers de la clé |
| owner | + changer les rôles des comptes (y compris celui d'un admin). Un seul propriétaire ; seul à donner les rôles ; son rôle ne se donne pas |

- Les droits se règlent dans `services/monitor/service.json` (`perms`).
- **Rôle `owner`** : au-dessus d'`admin` (niveau 5), reconnu partout (cloud illimité, limite YouTube des admins, équipe du support…). Tant que PythonAnywhere n'est pas à jour (voir `docs/doc-pa.md`, « Rôles »), personne n'a ce rôle : le changement de rôle depuis le moniteur est alors indisponible.
- **Invités** : jamais listés avec les vrais comptes. Un compteur (« Invités : N · inactifs depuis plus de 1 j : M », aucun e-mail) et un bouton « Supprimer les invités inactifs » (admin). Cela exige l'API des invités de PythonAnywhere ; sans elle le compteur affiche « indisponible ».
- **Services** : le tunnel Cloudflare est en tête. Chaque ligne n'affiche que les actions utiles selon l'état : actif → Redémarrer + Arrêter (rouge) ; arrêté → Démarrer ; planté → Redémarrer. La passerelle n'a que Redémarrer. Les boutons d'un service ne lancent aucune commande système : ils coupent et rouvrent son serveur interne dans le même processus (le code Python n'est pas rechargé ; pour le recharger : « Redémarrer le serveur »).
- **Arrêter le serveur** : le site s'envoie un signal d'arrêt, ferme nginx et cloudflared, et quitte avec le code 0 ; `Restart=on-failure` ne le relance pas. **Redémarrer le serveur** : même arrêt propre, puis `start_server.py` se relance lui-même au même endroit (tout le code est rechargé, les sessions sont perdues, le tunnel change d'adresse). Dans les deux cas la clé reste montée : pour la retirer, voir `doc-install.md` §8.
- **Fichiers** : tout le contenu de la clé (le dossier qui contient `site-version`, ex. `/srv/site`), moins ce que les `.gitignore` excluent : ce qui est exclu est invisible, absent de l'archive et intouchable (lecture, écriture, suppression, dépôt). Ce que le site ne peut pas écrire (`system/`, `site-version`, `log.txt`, propriété de root) est visible en lecture seule ; dans un `.zip` déposé, ces fichiers et ceux exclus sont sautés et comptés, le reste est extrait.
- **Terminal** : xterm.js dans la page, relié par WebSocket à `system/term_bridge.py`. Ce programme n'est PAS dans le site : il tourne sous le vrai compte Unix du rôle (`site-term-admin.service`, `site-term-mod.service`, ports 5030 et 5031), lancé par systemd. Le site ne fait que délivrer un ticket à usage unique (`/api/terminal/ticket`) que la passerelle vérifie (`/_pa/term/verify`, appels locaux seulement). nginx relaie `/s/<session>/monitor/ws/term-admin` et `.../term-mod` (déclarés dans `ws_routes` du manifeste) : il n'y a pas de page `/terminal`. Sans nginx (proxy Python de test), le terminal ne fonctionne pas.
- La session du terminal survit à une déconnexion (rechargement, coupure, redémarrage du site) : elle est reprise, avec les dernières sorties, pendant 10 minutes.
- **Logs** : lus dans le journal systemd par `system/log_bridge.py` (`site-logs.service`, compte `site-logs`, seul à avoir le groupe `systemd-journal`) et servis au site par un socket Unix (`/run/site-logs/logs.sock`, groupe `site`). Flux « Serveur (journal) » : les unités `site-server`, `site-mount` et `site-logs` (pas les terminaux). Flux « Commandes tapées » : chaque ligne tapée dans un terminal (envoyée au journal par `system/term_rc.sh`, avec le pseudo du site) et les ouvertures/fermetures de session ; un modérateur ne voit que ses propres lignes. Le journal est en RAM : tout disparaît au redémarrage de la machine. En lancement à la main (sans systemd) l'onglet Logs est vide.
- xterm.js n'est pas dans le dépôt : `system/fetch_xterm.py` le télécharge (empreinte vérifiée) dans `services/monitor/static/vendor/`. `install.sh` le lance.
- **Route de secours** : si un service dont le manifeste a `"rescue": "moderator"` (le moniteur) est arrêté ou planté, nginx (ou le proxy Python) envoie la requête à la passerelle, qui affiche une page « service indisponible » avec un bouton **Redémarrer** pour les modérateurs et les admins, un lien **Retour à l'accueil** et la liste des autres services. Les autres services affichent la même page, sans bouton. Les services arrêtés sont grisés (« arrêté ») dans le menu et sur les tuiles de l'accueil. La passerelle ne peut pas être arrêtée depuis le moniteur.

## Assistance (`services/support`, port 5120)
| Rôle | Ce qu'il peut faire |
|---|---|
| invité | une page qui l'invite à créer un compte |
| user, vip | ouvrir des demandes (Compte, Cloud, Bug, Autre), suivre la conversation ; il ne voit jamais les notes internes |
| banni | uniquement une demande de déban (une seule à la fois) ; le cœur renvoie les bannis ici |
| moderator | voit toutes les demandes ; **prend** une demande pour y répondre (un seul responsable à la fois), la cède (à un modérateur précis ou dans la file) ou la résout ; écrit des notes internes partout ; lit les demandes Compte et Déban (notes seulement) |
| admin | tout, plus : traite Compte et Déban, reprend une demande prise par un autre, refuse, **lève un bannissement** (appel `POST /users/<id>/unban` de l'API admin de PythonAnywhere) |

- Chaque message garde le pseudo et le statut de son auteur au moment de l'écriture. Un modérateur ne traite pas sa propre demande.
- Les écrans s'actualisent toutes les 3 secondes (la liste toutes les 6 s) tant que l'onglet est visible.
- Données : `data/support/support.db` (SQLite). Une cession à un modérateur précis n'est possible qu'après sa première visite sur le service ; son rôle est alors revérifié auprès de PA.
- Limites : 5 demandes ouvertes par compte (1 pour un banni), 4 000 caractères par message, 12 envois par minute.
- Test : `python tests/test_support.py`.

## YouTube (`services/youtube`, port 5510)
| Rôle | Ce qu'il peut faire |
|---|---|
| invité | une page qui l'invite à créer un compte |
| user | télécharger une vidéo (MP4) ou son audio (MP3) : **5 par jour** |
| vip, moderator | idem : **10 par jour** |
| admin | idem : **15 par jour** ; page *Administration* : limites par rôle, mise à jour de yt-dlp |

- Qualités : MP4 1080p / 720p / 480p / 360p, MP3 320 / 192 / 128 kb/s. Les *paramètres avancés* règlent titre, artiste, album, année, genre et pochette (miniature).
- Un téléchargement raté ne compte pas dans la limite ; la limite repart à zéro à minuit ; un fichier prêt reste disponible **1 h** puis est supprimé.
- Chacun ne voit et ne récupère que ses propres fichiers. Seuls les liens YouTube (sans playlist) sont acceptés, 10 demandes par minute au maximum.
- Logs (dans `data/logs/server.log`, donc dans le moniteur, filtre « youtube ») : les téléchargements terminés avec leur taille, les erreurs avec un bref motif.
- Données : `data/youtube/usage.json` (compteurs du jour), `data/youtube/settings.json` (limites réglées par l'admin), `data/youtube/files/` (fichiers temporaires, vidés à chaque démarrage).
- Dépendances : `pip install yt-dlp` (à ajouter à `requirements.txt`) et `ffmpeg` (`sudo pacman -S ffmpeg`). Sur Arch, pip refuse d'installer hors d'un venv : le bouton *Mettre à jour yt-dlp* ne marche que si le serveur tourne dans un venv.
- Test : `python tests/test_youtube.py`.

## À savoir
- La configuration nginx est générée et testée en texte, mais je n'ai pas pu la lancer ici : `python start_server.py --check` lance `nginx -t` s'il est installé.
