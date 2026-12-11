# Démarrage du site : installation

Un seul installateur (`system/install.sh`) pour toutes les machines : ton Arch pour tester, puis le Pi OS Lite. Il détecte tout seul `pacman` ou `apt`, installe les paquets, crée l'utilisateur, le venv, les services et la config.

## 1. Principe

```
clé OS (64 Go)                         clé du site (ext4, label SITE)
├── Pi OS Lite                         ├── site-version        ← versions de tout
├── /usr/local/lib/site/               ├── log.txt             ← erreurs (écrit par le script)
│   ├── check_usb.py                   ├── system/             ← source des mises à jour (root)
│   ├── term_bridge.py, term_rc.sh     │   ├── check_usb.py
│   └── log_bridge.py                  │   ├── site-mount.service, site-server.service
├── site-mount.service                 │   ├── term_bridge.py, term_rc.sh, log_bridge.py
├── site-server.service                │   ├── site-term-admin.service, site-term-mod.service, site-logs.service
├── site-term-admin / -mod.service     │   ├── fetch_xterm.py   (lancé par install.sh)
├── site-logs.service                  │   └── install.sh
├── /opt/site-venv  (venv Python)      └── site/               ← tout le site (utilisateur « site »)
├── /var/lib/site/site-version             ├── start_server.py
└── /etc/site/site.conf                    ├── data/  services/  (secrets, nginx, cloudflared…)
```

Au démarrage :

1. `site-mount.service` (root) lance `check_usb.py`, qui cherche une partition ext4 USB contenant `site-version`.
2. Il la vérifie (`e2fsck -p`), la monte sur `/srv/site`, puis compare `site-version` de la clé avec la copie `/var/lib/site/site-version`.
3. Il met à jour les fichiers système et les dépendances Python si une version diffère.
4. Il démarre `site-server.service`, qui lance `start_server.py` sous l'utilisateur `site` (pas root).
5. Si la clé est retirée, il arrête le site et démonte. À la prochaine clé trouvée, tout recommence.

Si la clé est absente au démarrage, le script attend et réessaie toutes les 5 s. Si une dépendance échoue, le site **n'est pas lancé** et la cause est écrite dans `log.txt` sur la clé (nouvel essai toutes les 60 s, utile si le réseau arrive en retard).

## 2. La clé du site

### `site-version`

```json
{
  "site":   { "version": "0.1.0" },
  "system": {
    "check_usb.py": "1.1.0",
    "site-mount.service": "1.0.0",
    "site-server.service": "1.0.0",
    "term_bridge.py": "1.0.0",
    "term_rc.sh": "1.0.0",
    "log_bridge.py": "1.0.0",
    "site-term-admin.service": "1.0.0",
    "site-term-mod.service": "1.0.0",
    "site-logs.service": "1.0.0"
  },
  "dependencies": {
    "bank_version": "1",
    "packages": { "flask": "3.0.3", "requests": "2.32.3" },
    "latest": ["yt-dlp"]
  }
}
```

Seulement des numéros de version, pas de sha256 : le script compare « version de la clé ≠ version installée ».

| Section | Quand changer le numéro |
|---|---|
| `site.version` | à chaque mise à jour du site. Le changement force aussi la remise en conformité des propriétaires de `site/` (utile après une copie depuis ton PC) |
| `system.<fichier>` | quand tu modifies ce fichier dans `system/` : il est alors recopié sur la machine au prochain démarrage |
| `dependencies.packages` | versions **exactes** (`==`). Si une version change, `pip install` est lancé |
| `dependencies.bank_version` | à incrémenter quand tu changes la liste des paquets |
| `dependencies.latest` | paquets toujours mis à jour au démarrage, sans version fixée (`yt-dlp`). Si la mise à jour échoue mais qu'une version est déjà installée, le site démarre quand même et un avertissement est écrit dans `log.txt` |

Remplace `flask` et `requests` par tes vraies dépendances (`pip freeze` dans ton venv actuel). Les paquets retirés de la liste ne sont **pas** désinstallés : pour repartir propre, supprime `/opt/site-venv` et relance le service (le venv est recréé).

### Préparer la clé (une seule fois)

Attention : vérifie le nom du périphérique avec `lsblk`, `mkfs` efface tout.

```bash
lsblk                                   # repère ta clé, par exemple /dev/sdX
sudo parted /dev/sdX --script mklabel gpt mkpart site ext4 1MiB 100%
sudo mkfs.ext4 -m 0 -L SITE /dev/sdX1   # -m 0 : pas de 5 % réservés
sudo mkdir -p /mnt/cle && sudo mount /dev/sdX1 /mnt/cle
sudo cp -a site-boot/site-version site-boot/system /mnt/cle/
sudo mkdir /mnt/cle/site && sudo cp -a /chemin/de/ton/site/. /mnt/cle/site/   # start_server.py à la racine de site/
```

Il faut de l'**ext4** (les permissions Unix protègent les fichiers que root exécute). Le propriétaire des fichiers copiés n'a pas d'importance : le script les remet en conformité au montage.

## 3. Installer sur Arch (test)

### Option A : clé simulée par un fichier image (sans toucher à une vraie clé)

```bash
truncate -s 2G ~/cle-test.img
mkfs.ext4 -m 0 -L SITE ~/cle-test.img
mkdir -p ~/cle-test && sudo mount -o loop ~/cle-test.img ~/cle-test
# copie site-version, system/ et site/ dans ~/cle-test (voir §2)

sudo bash ~/cle-test/system/install.sh --test-loop

sudo umount ~/cle-test                  # le service doit monter la clé lui-même
sudo losetup --find --show ~/cle-test.img   # affiche par exemple /dev/loop7
sudo systemctl start site-mount
journalctl -fu site-mount -u site-server
```

Pour « débrancher » la clé : `sudo losetup -d /dev/loop7`. Pour la « rebrancher » : relance `losetup --find --show`.

### Option B : vraie clé USB

```bash
sudo mount /dev/sdX1 /mnt/cle
sudo bash /mnt/cle/system/install.sh
sudo umount /mnt/cle                    # indispensable : une clé déjà montée ailleurs est ignorée
sudo systemctl start site-mount
journalctl -fu site-mount -u site-server
```

Si ton environnement graphique monte la clé tout seul, démonte-la avant de lancer le service (le script te le dit dans le journal).

### Ce que l'installateur fait sur ton Arch

- Installe `python`, `util-linux`, `e2fsprogs`, `ffmpeg` (MP3 de yt-dlp), `curl`, `nginx` et `cloudflared` (dépôt Arch, sinon téléchargement du binaire).
- Désactive le `nginx.service` du système (le site lance son propre nginx sur le port 5000). Pour ne toucher ni à nginx ni à cloudflared : `--no-tools`.
- Crée l'utilisateur système `site` (sans shell, sans mot de passe), le compte système `site-logs`, et les comptes `admin` (sudo) et `moderateur` du terminal du moniteur (voir §7).
- Installe `sudo` et télécharge xterm.js pour le terminal du moniteur.
- Crée le venv `/opt/site-venv` et installe les dépendances de `site-version`.
- Installe `check_usb.py` dans `/usr/local/lib/site/`, les deux services dans `/etc/systemd/system/`, `/etc/site/site.conf`, et active `site-mount.service` au démarrage.
- Ajoute une ligne `fstab` (marquée `# site-ram`) : tmpfs de 1 Go sur `/srv/site-ram`.
- **Ne fait pas** (sur un PC qui n'est pas un Pi) : journal volatil, `/tmp` en RAM, coupure du swap. Pour les tester quand même : `--ram-mode`.

### Vérifier

```bash
systemctl status site-mount site-server
findmnt /srv/site                       # la clé est montée
ls -ld /srv/site/site /srv/site/system  # site/ → site:site ; system/ → root:root
/opt/site-venv/bin/pip list
cat /srv/site/log.txt                   # vide si tout va bien
```

Teste aussi les cas d'arrêt : retire la clé (le site doit s'arrêter), rebranche-la (il doit redémarrer), ou démarre sans clé (message d'attente), ou casse volontairement une dépendance dans `site-version` (le site ne démarre pas, `log.txt` explique pourquoi).

## 4. Installer sur le Pi (Pi OS Lite)

1. **Clé OS (64 Go)** : flashe *Raspberry Pi OS Lite (64-bit)* avec Raspberry Pi Imager (réglages : nom d'utilisateur, mot de passe, Wi-Fi si besoin). Pas de SSH : prévois un écran et un clavier.
2. **Démarrage sur USB** : un Pi 4 récent démarre sur USB directement. Sinon, mets à jour le bootloader (Imager → *Bootloader* → *USB Boot*, depuis une carte SD), puis retire la carte.
3. Premier démarrage, connecte-toi au clavier, vérifie le réseau.
4. Branche la clé du site, puis :
   ```bash
   lsblk                                  # repère la clé, par exemple sda1
   sudo mount /dev/sda1 /mnt
   sudo bash /mnt/system/install.sh       # mode RAM activé tout seul (c'est un Pi)
   sudo umount /mnt
   sudo reboot
   ```
5. Au redémarrage, l'écran (console) affiche l'avancement : clé trouvée, mises à jour, démarrage du site, ou la cause de l'échec. Les détails restent dans `journalctl -u site-mount -u site-server` (en RAM : perdus au redémarrage) et, pour les erreurs, dans `log.txt` sur la clé.

Mode RAM sur Pi : journal volatil (64 Mo max), `/tmp` en RAM (au redémarrage suivant), swap `dphys-swapfile` coupé (`--keep-swap` pour le garder).

**Remplacer la clé du site** : copie toute la partition sur la nouvelle clé (`sudo dd`, ou `cp -a` vers une partition ext4 de label `SITE`) et branche-la. Rien d'autre à faire.

**Le Pi n'a pas d'horloge** : les heures de `log.txt` peuvent être fausses tant que le réseau n'a pas mis l'horloge à jour.

## 5. Mettre à jour

- **Le site** : modifie les fichiers dans `site/` sur la clé, puis incrémente `site.version`.
- **Un fichier système** (`check_usb.py`, un `.service`, `term_bridge.py`, `log_bridge.py`, `term_rc.sh`) : modifie-le dans `system/` et incrémente son numéro dans `site-version`. Au démarrage suivant, il est vérifié (syntaxe pour les `.py`), copié, puis `daemon-reload`. `check_usb.py` se relance tout seul et garde un `.bak` de l'ancienne version. Un `.service` modifié prend effet au prochain démarrage de ce service ; les unités du terminal et du journal (§7) sont en plus activées et relancées tout de suite quand leur fichier ou leur programme change (les terminaux ouverts sont alors coupés).
- **Les dépendances** : change les versions, incrémente `bank_version`.
- **`install.sh`** n'est pas versionné : relance-le à la main si tu le modifies. Il est sans danger à relancer.

Si un `check_usb.py` défectueux est installé malgré tout : remonte la clé à la main et relance `install.sh`, il réinstalle tout.

## 6. À adapter dans le code du site

Le service passe deux variables d'environnement pour garder les écritures temporaires en RAM :

| Variable | Valeur | À utiliser pour |
|---|---|---|
| `SITE_TMP_DIR` | `/srv/site-ram/tmp` | fichiers de ytb downloader (1 h), uploads temporaires |
| `SITE_LOG_DIR` | `/srv/site-ram/logs` | disponible, mais plus utilisé par le moniteur : ses logs viennent du journal systemd (§7) |

Exemple : `os.environ.get("SITE_TMP_DIR", "tmp")`. Sans ça, ces fichiers s'écrivent sur la clé.

D'autres points à connaître :

- `site-server.service` redémarre le site seulement en cas d'échec (`Restart=on-failure`). Si le moniteur redémarre le serveur en quittant avec le code 0, passe à `Restart=always` dans ce fichier (et incrémente son numéro de version).
- `NoNewPrivileges=yes` : le site ne peut pas utiliser `sudo`. Le terminal du moniteur ne tourne pas sous `site` : voir §7 (comptes `admin` et `moderateur`).
- `ProtectSystem=full` met `/usr` et `/etc` en lecture seule pour le site, mais `/opt/site-venv` reste modifiable : le bouton de mise à jour de yt-dlp fonctionne.
- L'installateur suppose que le site lance lui-même nginx et cloudflared (configuration dans la clé) : il installe seulement les programmes.

## 7. Terminal et journal du moniteur

Le moniteur contient un vrai terminal (xterm.js dans la page) et lit les logs dans `journalctl`. Ces deux fonctions reposent sur des programmes **qui ne sont pas dans `site/`** : ils sont dans `system/`, copiés par `check_usb.py` dans `/usr/local/lib/site/` (propriété de root), car ils tournent sous d'autres comptes que `site` et ne doivent donc jamais exécuter un fichier que `site` peut modifier.

| Élément | Compte Unix | Rôle |
|---|---|---|
| `site-term-admin.service` (port 5030) | `admin` | shell avec sudo (mot de passe demandé) |
| `site-term-mod.service` (port 5031) | `moderateur` | shell sans droits ; exceptions sudo dans `/etc/sudoers.d/20-site-moderateur` ; limité à 300 Mo, 128 processus, 60 % d'un cœur |
| `site-logs.service` (socket `/run/site-logs/logs.sock`) | `site-logs` | lit `journalctl` (groupe `systemd-journal`) et sert les logs au site : unités `site-server`, `site-mount`, `site-logs` (pas les terminaux) et lignes tapées dans les terminaux |
| `site-server.service` | `site` | le site : ticket d'accès au terminal, page et API du moniteur |
| (hors site) | `zevyk` | ton compte de maintenance, en SSH local ; aucun accès depuis le web |

Les trois unités démarrent avec la machine, **sans attendre la clé** du site. Elles sont activées et relancées par `check_usb.py` quand leur fichier change, et par `install.sh`.

### Ce que `install.sh` ajoute

- Paquet `sudo`.
- Compte système `site-logs` ; compte `moderateur` (dossier personnel, mot de passe verrouillé) ; compte `admin` (dossier personnel) avec `/etc/sudoers.d/10-site-admin` (`admin ALL=(ALL:ALL) ALL`, mot de passe demandé). Les fichiers sudoers sont validés par `visudo -cf` avant d'être installés.
- `/etc/sudoers.d/20-site-moderateur` : créé **une seule fois** avec deux lignes d'exemple (`systemctl status` du site) ; **jamais réécrit** ensuite, c'est toi qui le tiens à jour. Format : `moderateur ALL=(root) NOPASSWD: /usr/bin/systemctl status site-server.service, /autre/commande args…` puis `sudo visudo -cf /etc/sudoers.d/20-site-moderateur`.
- Mot de passe du compte `admin` : demandé à la fin de la création (sinon : `sudo passwd admin`). C'est lui qui protège `sudo` dans le terminal admin.
- Téléchargement de xterm.js (`system/fetch_xterm.py`, empreinte SHA-512 vérifiée) dans `site/services/monitor/static/vendor/`. Sans réseau, relance `install.sh` ou la commande indiquée par l'avertissement.
- Le journal volatil (RAM) est déjà activé en mode RAM (Pi) : les logs du moniteur disparaissent à chaque redémarrage.

### Vérifier

```bash
systemctl status site-term-admin site-term-mod site-logs
ls -l /run/site-logs/logs.sock                    # srw-rw---- site-logs site
sudo -u site python3 -c "import socket;s=socket.socket(socket.AF_UNIX);s.connect('/run/site-logs/logs.sock');print('socket joignable par site')"
sudo journalctl -u site-logs -n 20 --no-pager     # « lecteur de journal … prêt »
sudo -l -U moderateur                              # doit lister UNIQUEMENT tes exceptions
```

### À savoir

- Les limites mémoire et processus du terminal modérateur reposent sur les cgroups : si le contrôleur mémoire est désactivé sur ton Pi, systemd l'écrit dans le journal et ignore la limite de mémoire (les autres restent actives).
- `site/services/monitor/static/vendor/` (xterm.js) n'est pas dans ton dépôt : si tu remplaces `site/` sur la clé par une copie de ton PC, relance `install.sh` ou `fetch_xterm.py`.
- Le terminal exige **nginx** (le proxy Python de secours ne transporte pas les WebSocket).
- Chaque ligne tapée est envoyée au journal (`site-term-cmd`) avec le pseudo du site. C'est un journal de confort, pas une barrière : le shell appartient au compte Unix.
- Les modérateurs partagent le compte Unix `moderateur`, mais chacun a sa propre session de terminal (rattachée à son compte du site).
- Pour changer ce que le modérateur a le droit de faire avec sudo : édite `/etc/sudoers.d/20-site-moderateur` (rien d'autre à redémarrer).
- Pour changer un port de terminal : `--port` dans l'unité **et** `ws_routes` dans `services/monitor/service.json`, puis incrémente les versions.
- Désinstaller : `--uninstall` retire les unités et les fichiers sudoers ; `--purge` supprime aussi `site-logs`. Les comptes `admin` et `moderateur` et leurs dossiers personnels sont conservés.

## 7 bis. Envoi de pa/ à PythonAnywhere

`check_usb.py` (≥ 1.2.0) installe `pa_push.py` (copie dans `/usr/local/lib/site`), `site-pa-push.service` (oneshot, root, jamais activé)
et `site-pa-push.path` (veille `/run/site-pa/request`). Le dossier `/run/site-pa` (root:site, `1770`) est créé par `check_usb.py`.

| Déclencheur | Qui | Effet |
|---|---|---|
| démarrage du site | `check_usb.py` → `systemctl start site-pa-push` | envoie `pa/` si `pa.version` de `site-version` a changé |
| bouton du moniteur (Services) | le site dépose `/run/site-pa/request` → `site-pa-push.path` | envoie `pa/` (rien n'est remplacé si PythonAnywhere a déjà cette version) |
| à la main | `python3 system/pa_push.py [--status\|--rollback\|--dry-run\|--force]` | voir `docs/doc-pa-maj.md` |

À savoir : `pa/` est mis à `root` au démarrage ; `pa.url` (site-version) est la seule adresse utilisée par le service ;
l'état est dans `/run/site-pa/status.json` ; journal : `journalctl -u site-pa-push`. Installation côté PythonAnywhere : `docs/doc-pa-maj.md`.

## 7 ter. Dépôt GitHub (code source visible)

Le bouton **Mettre à jour le dépôt GitHub** (moniteur, onglet Services, sous PythonAnywhere ; admin et owner, réglable avec la
permission `git.push` de `site/services/monitor/service.json`) publie la **racine de la clé** (`system/`, `site/`, `pa/`, `LICENSE`…)
sur GitHub. Tout est fait par `site/core/git_push.py`, sous le compte `site` : aucun service root, rien à installer en plus de `git`
(ajouté par `install.sh`, qui règle aussi `init.defaultBranch main` et `safe.directory /srv/site` pour les terminaux).

**Mise en place (une seule fois)**

1. Sur GitHub, crée un dépôt (public, ou privé) **sans rien cocher** (ni README, ni licence : le fichier `LICENSE` est déjà dans la clé).
2. *Settings → Developer settings → Fine-grained tokens* : *Repository access* = **Only select repositories** (celui-ci) ; permissions
   *Repository* → **Contents : Read and write** (Metadata passe en lecture tout seul). Choisis une date d'expiration.
3. Dans `site/.env` (le fichier est relu à chaque envoi, pas besoin de redémarrer) :

```
GIT_REPO_URL=https://github.com/Zevyk/nom-du-depot.git
GIT_TOKEN=github_pat_xxxxxxxx
GIT_BRANCH=main
GIT_USER_NAME=Zevyk
GIT_USER_EMAIL=
```

   `GIT_USER_EMAIL` vide = `Zevyk@users.noreply.github.com` (ton vrai e-mail n'apparaît pas dans les commits).
4. Clique sur le bouton : le premier envoi crée la branche tout seul.

**Ce que fait chaque envoi**

- Il photographie la clé telle qu'elle est, **en respectant tous les `.gitignore`**, et en fait un nouveau commit au-dessus de
  l'historique : un fichier supprimé (ou devenu ignoré) sur la clé disparaît du dépôt ; rien n'a changé = pas de commit.
- Le titre du commit est « Site *version* — date » (*version* = `site.version` de `site-version`) ; le détail donne les fichiers
  ajoutés, modifiés, supprimés.
- Garde-fous en plus des `.gitignore` : les fichiers `.env`, `lost+found` et le dépôt interne ne partent jamais.
- Le dépôt git interne est dans `site/data/git` (dossier ignoré) : rien n'est écrit ailleurs sur la clé, pas de `.git` à la racine.
  Le supprimer ne risque rien : il est recréé au prochain envoi (l'historique reste sur GitHub).
- Le token n'est jamais écrit sur le disque (il passe par l'environnement de git) et il est masqué dans les messages.
- Un envoi n'écrase jamais l'historique (pas de force-push) : si quelqu'un a poussé entre-temps, GitHub refuse et le moniteur le dit.

**À savoir**

- Le `.gitignore` actuel s'ignore lui-même (première ligne) : il agit chez toi, mais n'est pas publié. Retire cette ligne si tu veux
  qu'il soit visible dans le dépôt.
- `log.txt` (racine de la clé) n'est pas ignoré : ajoute-le au `.gitignore` si tu ne veux pas le publier.
- Un fichier de plus de 100 Mo est refusé par GitHub : le moniteur l'indique, ajoute-le au `.gitignore`.
- Un `.gitignore` n'efface rien d'un historique déjà publié : si un secret part par erreur, révoque-le (c'est le seul remède).
- Fichiers tiers (xterm.js dans `static/vendor`) : ils gardent leur licence, `LICENSE` le précise.
- Erreurs : `journalctl -u site-server | grep git_push`, ou le message affiché sous le bouton.

## 8. Retirer la clé du site en sécurité

« Arrêter le serveur » (bouton du moniteur) arrête le site mais **ne démonte pas la clé** : `site-mount.service` continue de tourner et `/srv/site` reste monté en lecture-écriture. Retirer la clé à ce moment-là peut abîmer le système de fichiers (écritures en cours non enregistrées). La procédure sûre :

```bash
sudo systemctl stop site-mount       # arrête aussi le site (site-server est lié à site-mount), puis check_usb démonte la clé
mountpoint -q /srv/site && echo "TOUJOURS MONTÉE : n'enlève rien" || echo "démontée : tu peux retirer la clé"
```

- Tu peux la lancer depuis le terminal admin du moniteur : la connexion se coupera avec le site, mais la commande va jusqu'au bout.
- Pour reprendre : rebranche la clé puis `sudo systemctl start site-mount` (ou redémarre le Pi).
- Si tu arraches la clé sans rien faire, `check_usb.py` s'en aperçoit, arrête le site et démonte de force : ça marche, mais c'est la méthode risquée.

## 9. Dépannage

| Symptôme | Piste |
|---|---|
| « en attente de la clé » | la partition n'est pas en ext4, n'a pas `site-version`, ou n'est pas vue comme USB. En test avec une image : `--test-loop` et `losetup` |
| « déjà montée sur … » | démonte la clé ailleurs, le service la remontera |
| Le site ne démarre pas | `cat /srv/site/log.txt` puis `journalctl -u site-mount -u site-server` |
| Erreur `e2fsck` | la clé a des erreurs non réparables : sauvegarde-la depuis ton PC (`fsck`), le script ignore cette clé jusqu'au rebranchement |
| Dépendance qui échoue | réseau absent ou version inexistante ; le script réessaie toutes les 60 s |
| `site-version` invalide | vérifie le JSON (`python3 -m json.tool site-version`) |
| Terminal « ne répond pas » | `systemctl status site-term-admin site-term-mod` ; nginx absent ? (le proxy Python ne transporte pas les WebSocket) |
| Onglet Logs : « lecteur de journal ne répond pas » | `systemctl status site-logs` ; `journalctl -u site-logs` ; le compte `site-logs` doit être dans le groupe `systemd-journal` (l'unité s'en occupe) |
| Terminal : xterm.js absent | `sudo python3 /srv/site/system/fetch_xterm.py --dest /srv/site/site/services/monitor/static/vendor` |

## 10. Désinstaller

```bash
sudo bash /chemin/system/install.sh --uninstall   # retire services, config, lignes fstab
sudo bash /chemin/system/install.sh --purge       # + venv, état et utilisateur « site »
```

Les paquets (nginx, cloudflared, ffmpeg…) ne sont jamais désinstallés.
