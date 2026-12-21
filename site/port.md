# Plan des ports

Tout écoute sur `127.0.0.1`. Seul le tunnel Cloudflare sort, et il pointe sur nginx.

| Plage | Usage |
|---|---|
| 5000 – 5099 | Infrastructure |
| 5100 – 5499 | Services essentiels |
| 5500 – 5799 | Services non essentiels |
| 5800 – 5899 | Services temporaires |
| 5900 – 5999 | Développement / tests |

| Port | Nom |
|---|---|
| 5000 | nginx |
| 5010 | passerelle |
| 5100 | accueil |
| 5110 | monitor |
| 5120 | support |
| 5130 | profil |
| 5140 | traduction |
| 5500 | cloud |
| 5510 | youtube |
| 5520 – 5521 | games (HTTP, WebSocket) |
| 5530 | messagerie |
| 5540 | convertisseur |

**Règles** : un port = un service (le démarrage refuse les doublons) ; un nouveau service prend le prochain port libre de sa plage.

**Où changer** : `site/.env` pour nginx et la passerelle (`NGINX_PORT`, `GATEWAY_PORT`), `service.json` pour un service (`"port"`).
