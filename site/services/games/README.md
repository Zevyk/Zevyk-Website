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
```
`game.json` : `id`, `modes`, `published`, `name` / `description` (`{fr, en}`), `icon`, `order`, `scores` + `max_score` (mode solo avec classement),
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

## Notes techniques
- Le serveur WebSocket (`games_lib/rt.py`) est un RFC 6455 minimal sans dépendance. nginx lui envoie `/s/<session>/games/ws`
  avec `X-Sid` (non falsifiable). Le **proxy Python de secours ne gère pas les WebSockets** : le multijoueur exige nginx.
- Salons et parties vivent en mémoire (perdus au redémarrage). Un joueur sans signe de vie depuis 25 s est retiré du salon.
- `ws_port` (service.json) est une capacité du noyau : tout service peut déclarer `ws_port` et `start_realtime(svc)` dans `app.py`.
- Tests : `python tests/test_games.py`.
