# coding: utf-8
"""Génère la configuration nginx : une seule porte d'entrée pour le tunnel, qui route chaque chemin
vers le bon port. /s/<session>/<service>/... est réécrit en /... ; la session et le préfixe sont
transmis dans X-Sid et X-Script-Name (toujours écrasés : un client ne peut pas les falsifier)."""
import os

from . import config, rescue

_SID = "[A-Za-z0-9_-]{20,64}"

def _proxy(max_mb=8, read_timeout=300):
    return f"""\
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Channel $hub_channel;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_read_timeout {read_timeout}s;
        client_max_body_size {max_mb}m;
"""


def render(services, run_dir=None, lan=False):
    run = run_dir or config.RUN_DIR
    tmp = os.path.join(run, "tmp")
    head = f"""\
# Fichier généré par start_server.py : ne le modifie pas à la main.
daemon off;
worker_processes 1;
pid {run}/nginx.pid;
error_log {run}/nginx-error.log warn;
events {{ worker_connections 512; }}
http {{
    access_log off;                       # pas de journal : l'identifiant de session ne doit jamais être écrit
    server_tokens off;
    absolute_redirect off;
    client_body_temp_path {tmp}/body;
    proxy_temp_path {tmp}/proxy;
    fastcgi_temp_path {tmp}/fastcgi;
    uwsgi_temp_path {tmp}/uwsgi;
    scgi_temp_path {tmp}/scgi;
    types {{ text/css css; application/javascript js; image/svg+xml svg; image/png png; image/jpeg jpg jpeg;
             image/webp webp; image/x-icon ico; font/woff2 woff2; application/json json; text/plain txt; }}
    map $http_upgrade $connection_upgrade {{ default upgrade; '' close; }}
"""
    out = [f"""\
        # Fichiers statiques publics (jamais de session dans ces adresses)
        location /_assets/core/ {{ alias {config.PKG}/static/; expires 5m; }}

        # Images de fond des thèmes : ce sont des données (data/themes/) ; on ne sert que des images, jamais les .json
        location ~ "^/_assets/themes/(?<img>[a-z0-9][a-z0-9_-]{{0,63}}[.](?:png|jpe?g|webp|svg))$" {{ alias {config.DATA_DIR}/themes/$img; expires 5m; }}"""]
    for s in services:
        out.append(f"        location /_assets/{s.id}/ {{ alias {s.assets_dir}/; expires 5m; }}")
    out.append(f"""
        # Porte d'entrée : échange du code contre une session
        location /_pa/ {{
            proxy_pass http://127.0.0.1:{config.GATEWAY_PORT};
            proxy_set_header X-Sid "";
            proxy_set_header X-Script-Name "";
            proxy_set_header X-Rescue "";
{_proxy()}        }}

        location ~ "^/s/(?<sid>{_SID})/?$" {{ return 302 /s/$sid/{config.DEFAULT_SERVICE}/; }}""")
    for s in services:
        if s.ws_port:
            out.append(f"""
        # Service « {s.id} » : WebSocket (serveur temps réel sur son propre port)
        location ~ "^/s/(?<sid>{_SID})/{s.id}/ws$" {{
            set $hub_sid $sid;
            rewrite ^/s/[^/]+/{s.id}/ws$ /ws break;
            proxy_pass http://127.0.0.1:{s.ws_port};
            proxy_set_header X-Sid $hub_sid;
            proxy_set_header X-Script-Name /s/$hub_sid/{s.id};
{_proxy(1, 3600)}        }}""")
        for ws_name, ws_target in s.ws_routes.items():
            out.append(f"""
        # Service « {s.id} » : WebSocket « {ws_name} » (programme extérieur au site, port {ws_target})
        location ~ "^/s/(?<sid>{_SID})/{s.id}/ws/{ws_name}$" {{
            rewrite ^/s/[^/]+/{s.id}/ws/{ws_name}$ /ws break;
            proxy_pass http://127.0.0.1:{ws_target};
            proxy_set_header X-Sid "";
            proxy_set_header X-Script-Name "";
{_proxy(1, 3600)}        }}""")
        out.append(f"""
        # Service « {s.id} »
        location ~ "^/s/(?<sid>{_SID})/{s.id}$" {{ return 302 /s/$sid/{s.id}/; }}
        location ~ "^/s/(?<sid>{_SID})/{s.id}/" {{
            set $hub_sid $sid;
            rewrite ^/s/[^/]+/{s.id}(/.*)$ $1 break;
            proxy_pass http://127.0.0.1:{s.port};
            proxy_set_header X-Sid $hub_sid;
            proxy_set_header X-Script-Name /s/$hub_sid/{s.id};
            proxy_intercept_errors off;
            error_page 502 503 504 = @down_{s.id.replace('-', '_')};
{_proxy(s.max_body_mb)}        }}
        # Service arrêté ou planté : la passerelle affiche une page claire (avec un bouton de secours si autorisé)
        location @down_{s.id.replace('-', '_')} {{
            proxy_pass http://127.0.0.1:{config.GATEWAY_PORT};
            proxy_set_header X-Sid $hub_sid;
            proxy_set_header X-Script-Name /s/$hub_sid/{s.id};
            proxy_set_header X-Rescue 1;
            proxy_set_header X-Channel $hub_channel;
            proxy_set_header Connection close;
        }}""")
    body = "\n".join(out)
    servers = [_server(body, f"127.0.0.1:{config.NGINX_PORT}", "web")]
    if lan:                                    # accès de secours activé : une porte sur le réseau local, adresses privées seulement
        allow = "".join(f"        allow {net};\n" for net in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
        servers.append(_server(body, f"0.0.0.0:{config.RESCUE_LAN_PORT}", "lan", allow + "        deny all;\n"))
    return head + "\n".join(servers) + "}\n"


def _server(body, listen, channel, extra=""):
    return f"""\
    server {{
        listen {listen};
        set $hub_channel {channel};
{extra}        location = / {{ return 302 /_pa/rescue; }}

{body}
        location / {{ return 404; }}
    }}
"""


def write(services):
    os.makedirs(os.path.join(config.RUN_DIR, "tmp"), exist_ok=True)
    path = os.path.join(config.RUN_DIR, "nginx.conf")
    with open(path, "w", encoding="utf-8") as f:
        f.write(render(services, lan=rescue.enabled()))
    return path
