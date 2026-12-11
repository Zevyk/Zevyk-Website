# Plan des ports

Tous les ports écoutent uniquement sur `127.0.0.1`. Seul le tunnel Cloudflare sert de porte vers l'extérieur : il pointe sur le port de nginx.

## Plages

| Plage | Catégorie | Usage |
|---|---|---|
| 5000 – 5099 | Infrastructure | nginx, passerelle, et tout ce qui fait tourner le socle |
| 5100 – 5499 | Services essentiels | services dont le site ne peut pas se passer |
| 5500 – 5799 | Services non essentiels | services utiles mais optionnels |
| 5800 – 5899 | Services temporaires / événementiels | services lancés pour une durée limitée ou un événement |
| 5900 – 5999 | Développement / brouillon / test | services en cours de création ou d'essai |

## Ports attribués

| Port | Nom | Catégorie | Statut |
|---|---|---|---|
| 5000 | nginx (porte d'entrée du tunnel) | Infrastructure | à mettre en place |
| 5010 | passerelle (`/_pa/enter`, `/_pa/health`) | Infrastructure | à mettre en place |
| 5030 | terminal admin (`site-term-admin.service`, WebSocket, compte `admin`) | Infrastructure | en place (`ws_routes` du moniteur) |
| 5031 | terminal modérateur (`site-term-mod.service`, WebSocket, compte `moderateur`) | Infrastructure | en place (`ws_routes` du moniteur) |
| 5100 | accueil | Service essentiel | à mettre en place |
| 5110 | monitor | Service essentiel | en place (`services/monitor`) |
| 5500 | cloud | Service non essentiel | en place (`services/cloud`) |
| 5520 | games (hub de jeux, HTTP) | Service non essentiel | en place (`services/games`) |
| 5521 | games (WebSocket des parties) | Service non essentiel | en place (`ws_port` de `services/games`) |

Le lecteur de journal (`site-logs.service`) n'utilise pas de port : il écoute sur le socket Unix `/run/site-logs/logs.sock`.

## Règles

- Un port ne sert qu'à un seul service ; le registre refuse de démarrer si deux services ont le même port.
- Un service prend le prochain port libre de sa plage. Les services essentiels avancent par pas de 100 (5100, 5200, 5300…) pour laisser de la place autour, les autres plages au choix.
- Un service de brouillon (5900 – 5999) qui devient définitif change de plage et de port : on met à jour son `service.json`.
- Un service temporaire (5800 – 5899) libère son port quand il est supprimé.

## Où les changer

| Port | Fichier | Réglage |
|---|---|---|
| nginx | `home/.env` | `NGINX_PORT=5000` |
| passerelle | `home/.env` | `GATEWAY_PORT=5010` |
| un service | `home/services/<service>/service.json` | `"port": 5100` |

nginx et cloudflared suivent `NGINX_PORT` automatiquement : `nginx.conf` est régénéré à chaque lancement de `start_server.py`.

Pour voir ce qui écoute réellement sur le PC : `ss -ltnp`.
