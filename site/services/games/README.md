# Service « Jeux »

Hub de jeux codés à la maison : liste des jeux (solo et multijoueur), salons, **fenêtre de jeu dédiée**, scores, réglages admin.
Port HTTP **5520**, port WebSocket **5521** (`service.json`).

## Comment c'est affiché
- **Hub, liste des salons, salle d'attente, fiche d'un jeu, réglages** : pages HTML/CSS/JS classiques du site (thème et langue du site).
- **Le jeu lui-même** : sa propre fenêtre (`window.open`, un document séparé : `/play/<jeu>` ou `/play/<jeu>/<salon>`).
  Si le navigateur ou la coque PythonAnywhere bloque la fenêtre, le jeu s'ouvre dans l'onglet courant.
- Les salons se mettent à jour par interrogation HTTP (2-3 s). Le **WebSocket ne sert qu'aux messages pendant la partie**.

## Les rôles
| Qui | Quoi |
|---|---|
| tout le monde (invité compris) | entre dans le hub ; joue aux jeux dont le rôle minimum est le sien ; voit les autres verrouillés |
| `games.manage` (admin) | Réglages : rôle minimum et publication de chaque jeu, rechargement du catalogue ; teste les brouillons |
| `rooms.moderate` (modérateur) | voit (même les privés), expulse, ferme n'importe quel salon |
| `scores.moderate` (modérateur) | supprime un score du classement |
| `rooms.create` (invité) | crée un salon (à relever à `user` dans `service.json` pour fermer la création aux invités) |

**Salons publics ou privés** : un salon est public par défaut (listé pour tous ceux qui ont accès au jeu). L'hôte (ou un modérateur) peut le passer en
privé, à la création ou dans la salle d'attente : il n'est plus listé, on le rejoint avec son code de 4 lettres ; seuls les modérateurs le voient (signalé 🔒).

Le rôle minimum d'un jeu est dans son `game.json` (`access`), puis **surchargé par l'admin** (`data/games/settings.json`).
Un jeu non publié (brouillon) est invisible pour tous sauf pour `games.manage`.
Le rôle est vérifié **côté serveur** à chaque page, fichier, appel d'API et message WebSocket (rôle revérifié à neuf toutes les 10 s :
un ban ou un changement de rôle coupe la partie).
Les fichiers des jeux ne sont **jamais** dans `static/` (nginx les servirait sans contrôle) : ils passent par `/files/<jeu>/...`.

## Ajouter un jeu
Copie `games/_template/`, renomme le dossier (a-z, 0-9, `-`, `_`), mets le même nom dans `id`, puis **Réglages > Recharger les jeux**.
```
games/<id>/
  game.json   manifeste
  client.js   le jeu dans le navigateur         (obligatoire)
  client.css  styles du jeu, images, sons...    (facultatif)
  server.py   les règles                        (multijoueur uniquement)
```
`game.json` : `id`, `type` (`solo`|`multi`), `access` (rôle minimum), `published`, `name` / `description` (`{fr, en}`), `icon`, `order`,
`window` (`{w, h}` de la fenêtre), `scores` + `max_score` (jeu solo avec classement), `players` (`{min, max}`, multijoueur).
Un jeu cassé est ignoré et signalé dans Réglages ; les autres continuent de fonctionner.
`games/morpion-ia/` est un exemple de jeu solo avec IA : la fonction `aiMove()` est isolée en tête de `client.js`, pour y brancher une autre IA.

Contraintes du site (CSP) : pas de script ni de style *inline*, pas de CDN : tout dans `client.js` / `client.css`.

### Côté navigateur (`client.js`)
```js
GameHub.ready(function (game) {
  game.root            // élément où dessiner          game.me   {id, pseudo, role}
  game.lang            // "fr", "en"...                game.solo // vrai pour un jeu solo
  game.on("state", fn) // message du serveur (k)       game.send("play", 4) // message aux règles
  game.submitScore(n)  // jeu solo : promesse {ok, best}
  game.quit()
});
```
Événements spéciaux : `players` (liste mise à jour), `ended` (partie terminée), `restart` (revanche lancée), `closed` (code de fermeture).
**Revanche** : à la fin d'une partie multijoueur, un bouton « Revanche » apparaît dans la fenêtre ; quand tous les joueurs l'ont demandée, une nouvelle
partie démarre dans les mêmes fenêtres (le jeu reçoit un nouveau `Game(ctx)` puis `on_connect` pour chacun). Les jeux solo gèrent leur propre « Rejouer ».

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
