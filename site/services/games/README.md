# Service « Jeux »

Hub de jeux codés à la maison : une carte par jeu (elle se retourne pour choisir le mode), salons, **onglet de jeu dédié**, scores, réglages admin.
Port HTTP **5520**, port WebSocket **5521** (`service.json`).

## Comment c'est affiché
- **Hub, liste des salons, salle d'attente, fiche d'un jeu, réglages** : pages HTML/CSS/JS classiques du site (thème et langue du site).
- **Hub** : une seule carte par jeu, le bouton **Jouer** toujours en bas. Un clic retourne la carte : on y choisit le mode (bot, local, en ligne…).
  Un mode verrouillé reste visible avec son rôle minimum. Un jeu qui n'a qu'un seul mode hors ligne (Snake) mène directement à sa page.
- **Le jeu lui-même** : son propre **onglet** (`window.open` sans dimensions, un document séparé : `/play/<jeu>?mode=<mode>` ou `/play/<jeu>/<salon>`).
  Si le navigateur ou la coque PythonAnywhere bloque l'onglet, le jeu s'ouvre dans l'onglet courant. « En ligne » mène aux salons, dans le même onglet.
- Les salons se mettent à jour par interrogation HTTP (2-3 s). Le **WebSocket ne sert qu'aux messages pendant la partie**.

## Les rôles
| Qui | Quoi |
|---|---|
| tout le monde (invité compris) | entre dans le hub ; joue aux modes dont le rôle minimum est le sien ; voit les autres verrouillés |
| `games.manage` (admin) | Réglages : rôle minimum de **chaque mode** de chaque jeu, publication, rechargement du catalogue ; teste les brouillons |
| `rooms.moderate` (modérateur) | voit (même les privés), expulse, ferme n'importe quel salon |
| `scores.moderate` (modérateur) | supprime un score du classement |
| `rooms.create` (invité) | crée un salon (à relever à `user` dans `service.json` pour fermer la création aux invités) |

**Salons publics ou privés** : un salon est public par défaut (listé pour tous ceux qui ont accès au jeu). L'hôte (ou un modérateur) peut le passer en
privé, à la création ou dans la salle d'attente : il n'est plus listé, on le rejoint avec son code de 4 lettres ; seuls les modérateurs le voient (signalé 🔒).

Le rôle minimum d'un mode est dans le `game.json` du jeu (`modes.<mode>.access`), puis **surchargé par l'admin** (`data/games/settings.json`, un rôle par mode).
Un jeu non publié (brouillon) est invisible pour tous sauf pour `games.manage`.
Le rôle est vérifié **côté serveur** à chaque page, fichier, appel d'API et message WebSocket (rôle revérifié à neuf toutes les 10 s :
un ban ou un changement de rôle coupe la partie).
Les fichiers des jeux ne sont **jamais** dans `static/` (nginx les servirait sans contrôle) : ils passent par `/files/<jeu>/...`.

## Ajouter un jeu
Copie `games/_template/`, renomme le dossier (a-z, 0-9, `-`, `_`), mets le même nom dans `id`, puis **Réglages > Recharger les jeux**.
```
games/<id>/
  game.json        manifeste
  client.js        le jeu dans le navigateur (mode « online » ou jeu à un seul mode)   (obligatoire)
  client_<mode>.js le client d'un autre mode (bot, local, solo), s'il en a un propre   (facultatif)
  client.css       styles du jeu (tous modes), images, sons...                          (facultatif)
  server.py        les règles                                                           (mode « online » uniquement)
  icon.svg         l'icône du jeu, en couleurs (SVG ; une icône par défaut sinon)
  api.py           partie serveur d'un jeu hors ligne (réponse secrète, images...)      (facultatif, voir plus bas)
```
`game.json` : `id`, `modes`, `published`, `name` / `description` (`{fr, en}`), `order`, `scores` + `max_score` (mode solo avec classement),
`players` (`{min, max}`, mode en ligne).
`modes` : `{"bot": {"access": "guest"}, "local": {"access": "guest"}, "online": {"access": "user"}}`, avec parmi `solo`, `bot`, `local`, `online`.
Chaque mode a son rôle minimum (`access`, `user` par défaut si absent). Un mode sans `client_<mode>.js` utilise `client.js`.
Ancien format (`type` : `solo` | `multi`, `access`) toujours lu : `solo` devient le mode « solo », `multi` le mode « online ».
`games/morpion/` montre les trois modes : `client_bot.js` (la fonction `aiMove()` est isolée en tête, pour y brancher une autre IA),
`client_local.js` (deux joueurs, même écran) et `client.js` + `server.py` (en ligne).
Un jeu cassé est ignoré et signalé dans Réglages ; les autres continuent de fonctionner.

Contraintes du site (CSP) : pas de script ni de style *inline*, pas de CDN : tout dans `client.js` / `client.css`.

### Côté navigateur (`client.js`)
```js
GameHub.ready(function (game) {
  game.root            // élément où dessiner          game.me   {id, pseudo, role}
  game.lang            // "fr", "en"...                game.solo // vrai hors ligne (solo, bot, local)
  game.s               // les textes du jeu dans la langue du joueur : {clé: texte} (voir « Textes d'un jeu » plus bas)
  game.mode            // "solo" | "bot" | "local" | "online"
  game.on("state", fn) // message du serveur (k)       game.send("play", 4) // message aux règles
  game.submitScore(n)  // jeu solo : promesse {ok, best}
  game.quit()
});
```
Événements spéciaux : `players` (liste mise à jour), `ended` (partie terminée), `restart` (revanche lancée), `closed` (code de fermeture).
**Revanche** : à la fin d'une partie multijoueur, un bouton « Revanche » apparaît dans l'onglet ; quand tous les joueurs l'ont demandée, une nouvelle
partie démarre dans les mêmes onglets (le jeu reçoit un nouveau `Game(ctx)` puis `on_connect` pour chacun). Les modes hors ligne gèrent leur propre « Rejouer ».

### Côté serveur (`server.py`, multijoueur)
```python
class Game:
    def __init__(self, ctx): ...            # ctx.players = [{id, pseudo, role, seat}] ; ctx.round = n° de la partie (1, 2... : alterner le premier joueur)
    def on_connect(self, pid): ...          # la fenêtre d'un joueur se connecte (ou se reconnecte) : lui envoyer l'état
    def on_message(self, pid, k, d): ...    # un joueur envoie un message : les règles vivent ici, jamais dans le client
    def on_leave(self, pid): ...            # joueur parti, expulsé ou inactif
# ctx.send("all" | id_joueur, k, données)   ctx.end(scores=None)  # scores : {id_joueur: n} si "scores": true
```
Une erreur dans un jeu est journalisée et n'arrête ni le serveur ni les autres parties.

### Partie serveur d'un jeu hors ligne (`api.py`)
Pour un jeu qui doit garder un secret (la bonne réponse) ou parler à un service extérieur, `api.py` définit :
- `handle(ctx, action, data)` : appelé par `POST /api/g/<jeu>/<action>` (le navigateur : `game.api(action, données)`). Rend un `dict` (JSON) ou `(dict, statut)`.
- `media(ctx, jeton)` *(facultatif)* : appelé par `GET /api/g/<jeu>/media/<jeton>`, rend `(octets, type MIME)` ou `None` (404). Pour servir une image
  tirée au sort sans jamais l'écrire sur la clé ; le navigateur l'affiche avec `game.base + url`.
`ctx` : `user` (id, pseudo, is_guest), `lang`, `gid`, `data_dir` (dossier de données du jeu : `data/games/<jeu>/`) et `submit_score(n)` (enregistre le score,
borné par `max_score`). Le rôle minimum est vérifié avant chaque appel ; une exception dans `api.py` rend 500 `game_error` sans rien casser d'autre.
Avec `"server_scores": true` dans `game.json`, le navigateur ne peut plus envoyer de score (`/api/scores/<jeu>` refusé) : seul `ctx.submit_score` compte.

## Quel pays ? (`games/geoguesseur/`)
Une partie = 5 manches. À chaque manche le serveur tire un pays, puis un **monument** de ce pays (Wikidata + Wikimedia Commons). L'image est téléchargée
**en RAM**, ressert sous un jeton aléatoire (aucun nom de fichier, métadonnées GPS retirées si Pillow est installé) et oubliée à la fin de la partie ou au bout
de 15 min. Le joueur répond en cliquant un pays sur la carte ou en le cherchant dans la liste. La bonne réponse ne quitte le serveur qu'**après** le choix ;
l'auteur et la licence de la photo sont affichés à ce moment.
- **Points d'une manche** (le total n'est jamais affiché comme « sur X ») : *distance* jusqu'à 2 000 (distance entre le monument et le pays choisi, 0 km si c'est le bon ;
  elle perd 63 % tous les 1 500 km) + *bon continent* 500 + soit *pays frontalier* 1 000, soit *bon pays* 2 000 avec en plus un *bonus de rapidité* de 500 au plus
  (plein jusqu'à 5 s, nul à 60 s). Le bon pays rapide vaut donc 5 000. Le chrono démarre quand l'image est **affichée** chez le joueur (le navigateur le signale par
  l'action `ready`, acceptée une fois par manche et au plus 10 s après l'envoi de l'image) : un réseau lent ne le pénalise pas, et le serveur reste seul juge du temps.
  Les continents viennent de Natural Earth (la Russie compte comme Europe, la Turquie comme Asie) ; les pays frontaliers se déduisent de la géométrie de la carte
  (frontière terrestre : la France et le Royaume-Uni ne le sont pas). Le barème est en tête de `api.py`. `max_score` de `game.json` (25 000) n'est qu'une borne technique.
- **Vitesse d'affichage des lieux** : (1) la manche 1 est tirée dès l'écran d'accueil (action `prepare`), avant le clic sur « Commencer » ; (2) la manche suivante est préparée
  pendant que le joueur réfléchit ; (3) un petit fil d'arrière-plan prépare, un pays toutes les 8 s, la liste de monuments de chaque pays (les grands d'abord) et la garde sur le
  disque ; (4) dès que 12 pays au moins sont prêts, le tirage les préfère : on n'attend plus Wikidata (`GEO_NO_WARM=1` coupe le fil d'arrière-plan) ; (5) une **réserve de 8 images déjà téléchargées** (~2 Mo de RAM, partagée entre joueurs, remplie en arrière-plan tant que quelqu'un joue puis endormie 30 min
  après) : le plus souvent, une manche est servie sans aucun téléchargement ; (6) une requête Wikidata
  trop lente est abandonnée au profit de la suivante, et une panne passagère ne laisse jamais une liste vide en cache.
  Un monument dont la position tombe hors du pays annoncé par Wikidata est écarté.
- **Réglages** (facultatifs, dans `site/.env`, relus à chaque partie) : `GEO_CONTACT` (adresse ou URL de contact glissée dans le User-Agent des requêtes à Wikimedia,
  recommandée par leur règlement), `GEO_COUNTRIES_URL` (autre source de la carte).
- **Données créées** dans `data/games/geoguesseur/` : `world.json` (carte Natural Earth + continents + pays frontaliers, téléchargée **une fois**, ~1 min sur un Pi ;
  refaite si sa version change ; on peut y déposer soi-même un `ne_countries.geojson`) et `pools/` (monuments par pays, un petit fichier par pays, refait tous les 90 jours).
- **Dépendance facultative** : Pillow. Sans lui le jeu marche, mais les images sont servies telles quelles (leurs métadonnées EXIF éventuelles avec).
- **Tests** : `python tests/test_geoguesseur.py` (sans réseau).

## Quiz (`games/quiz/`)
QCM de culture générale à quatre choix. Avant de jouer, le joueur choisit la **catégorie** (24, ou toutes), la **difficulté** (facile, moyenne, difficile, ou toutes), le **nombre de questions**
(5, 10, 15, 20) et un **chrono par question** (aucun, 10, 20 ou 30 s). Les choix sont retenus dans le navigateur pour la partie suivante. La bonne réponse ne quitte le serveur
qu'**après** le choix ; « Passer » est permis (0 point) et l'écran de fin liste les questions ratées avec leur réponse.
- **Questions** : [Open Trivia DB](https://opentdb.com) (gratuit, sans clé, licence CC BY-SA 4.0, d'où la mention affichée en fin de partie). Leur règle est de **1 requête / 5 s / IP** : le serveur
  garde en RAM une réserve de 50 questions par couple (catégorie, difficulté) pendant 12 h et espace ses requêtes de 5,5 s. Une catégorie peu fournie refuse un gros lot : on réessaie avec 15 puis 5
  (la partie est alors plus courte). Si Open Trivia DB tombe, une réserve périmée est servie plutôt que rien. Un joueur ne revoit pas les 150 dernières questions tant que la réserve suffit.
- **Autre langue que l'anglais** (français, espagnol...) : Open Trivia DB est en anglais seulement. Questions et réponses passent par une **chaîne de traducteurs gratuits**, essayés dans l'ordre ; le premier qui répond gagne :
  1. **Lingva** : serveurs publics tenus par des bénévoles, qui relaient Google Translate (sans clé, sans quota affiché). Le jeu en a 8 en liste (`LINGVA_DEFAULT` dans `api.py`, à tenir à jour :
     ces serveurs vont et viennent), en essaie jusqu'à 3 par texte, **dans le désordre** pour ne pas user toujours le même bénévole, et laisse 2 min tranquille un serveur qui vient d'échouer ;
  2. **MyMemory** : quota de **5 000 caractères/jour** (**50 000** si `QUIZ_MAIL` est réglé) ;
  3. **Argos Translate** : bibliothèque locale, hors ligne, **sans quota** (`pip install argostranslate`). Au premier besoin, le modèle anglais → français (~100 Mo) se télécharge tout seul
     en arrière-plan (`QUIZ_ARGOS_AUTO=0` l'interdit) ; il prend de la mémoire et du temps de calcul sur un Pi, d'où sa place en dernier et un seul calcul à la fois.
  Un traducteur qui échoue est mis de côté (2 min, 15 min si son quota est atteint) : les textes suivants passent directement au suivant, sans attendre un délai de plus. Chaque texte traduit est gardé
  sur disque : une question déjà vue ne coûte plus rien. Si toute la chaîne échoue, la question est servie **en anglais** (pastille « Non traduite ») et la partie continue.
  La traduction automatique reste imparfaite (noms propres, jeux de mots) ; un message le dit au joueur.
- **Points** : facile 100, moyenne 150, difficile 200. Avec un chrono, un **bonus de rapidité** de 50 % au plus (plein si on répond tout de suite, nul à la dernière seconde). Le chrono démarre quand la
  question est **affichée** (action `ready`, au plus 3 s après l'envoi) ; le serveur reste seul juge du temps, avec 1,5 s de tolérance pour le réseau. Le classement garde le meilleur score :
  plus de questions et plus de difficulté = plafond plus haut (`max_score` 6 000 n'est qu'une borne technique).
- **Réglages** (facultatifs, dans `site/.env`, relus à chaque partie) : `QUIZ_TR_CHAIN` (ordre des traducteurs parmi `lingva`, `mymemory`, `libre`, `argos` ; défaut `lingva,mymemory,argos` ;
  `argos` seul = tout en local), `QUIZ_LINGVA_URLS` (serveurs Lingva, séparés par des virgules), `QUIZ_MAIL` (adresse de contact : User-Agent + quota MyMemory relevé),
  `QUIZ_LIBRE_URL` et `QUIZ_LIBRE_KEY` (un serveur LibreTranslate, à ajouter dans la chaîne sous le nom `libre`), `QUIZ_ARGOS_AUTO`.
- **Données créées** dans `data/games/quiz/` : `tr_<langue>.json`, un par langue (traductions déjà faites, 20 000 textes au plus chacun). On peut le supprimer sans risque.
- **Tests** : `python tests/test_quiz.py` (sans réseau).

## Notes techniques
- Le serveur WebSocket (`games_lib/rt.py`) est un RFC 6455 minimal sans dépendance. nginx lui envoie `/s/<session>/games/ws`
  avec `X-Sid` (non falsifiable). Le **proxy Python de secours ne gère pas les WebSockets** : le multijoueur exige nginx.
- Salons et parties vivent en mémoire (perdus au redémarrage). Un joueur sans signe de vie depuis 25 s est retiré du salon.
- `ws_port` (service.json) est une capacité du noyau : tout service peut déclarer `ws_port` et `start_realtime(svc)` dans `app.py`.
- Tests : `python tests/test_games.py`.

## Textes d'un jeu (toutes les langues du site)

Aucun texte n'est écrit en dur dans un jeu : tout est dans les fichiers de langue, donc le service de traduction les voit et les traduit.

- **Nom et description** (liste des jeux, fiche, accueil) : `lang/en/games.json`, clés `g.<id du jeu>.name` et `g.<id du jeu>.description` (le `name` / `description` de `game.json` ne sert plus qu'en dernier recours).
- **Textes du client** : `lang/en/games.json`, clés `s.<id du jeu>.client.<clé>`, ou `s.<id du jeu>.<mode>.<clé>` pour un mode qui a son propre `client_<mode>.js` (`bot`, `local`...). Dans le client : `game.s.<clé>` (les `{variables}` se remplacent à la main : `game.s.score.replace("{n}", 12)`).
- **Messages d'`api.py`** : jamais de phrase, seulement des codes d'erreur ; le client les affiche avec ses textes. Pour un nom à afficher, `ctx.t("games.s.<jeu>.<...>")` rend le texte dans la langue du joueur.
- **Français** : tes corrections vont dans `lang/manual/fr/games.json` (mêmes clés). Les autres langues sont traduites à partir de l'anglais par le service de traduction.
- Un chiffre ou une date se met en forme avec `Number(n).toLocaleString(game.lang)` (le navigateur connaît toutes les langues).
