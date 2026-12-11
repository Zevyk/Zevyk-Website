# Mise à jour automatique de PythonAnywhere

Plus de copier-coller de fichiers sur PythonAnywhere (PA) : `system/pa_push.py` zippe le dossier `pa/` de la clé et
l'envoie à l'API `/api/update` de PA. L'amorceur `updater.py` (sur PA) remplace tout d'un bloc, garde l'ancienne
version, puis recharge l'appli.

## Ce qui est posé où

| Fichier | Où | Mis à jour par |
|---|---|---|
| `zevyk_pythonanywhere_com_wsgi.py` | `/var/www/` sur PA (onglet Web > fichier WSGI) | **toi, à la main** (rare) |
| `updater.py`, `wsgi.py`, `hub/`, `.env`, … | `/home/zevyk/pa/` | l'API (zip) — **`updater.py` lui-même : à copier à la main la première fois** |
| `system/pa_push.py` | clé du site, `system/` | clé |

## Installation (une seule fois, à la main)

1. **Choisir le secret** : `python3 -c "import secrets; print(secrets.token_hex(32))"`.
2. Ajouter dans `pa/.env` de la clé **et** dans `/home/zevyk/pa/.env` sur PA : `UPDATE_SECRET=<le secret>`.
3. Sur PA, déposer **`updater.py`** et le nouveau **`wsgi.py`** dans `/home/zevyk/pa/`, et ajouter le `hub/config.py` fourni
   (il ne fait que documenter `UPDATE_SECRET` dans le modèle de `.env`).
4. Remplacer le contenu du fichier WSGI de `/var/www/` par `zevyk_pythonanywhere_com_wsgi.py`, puis **Reload** (onglet Web).
5. Vérifier depuis la clé : `python3 system/pa_push.py --status` doit afficher `"updater": "1.0.0"`.
6. Premier vrai envoi : `python3 system/pa_push.py --dry-run` (liste ce qui partirait), puis `python3 system/pa_push.py`.

Ensuite, chaque modification de `pa/` = `python3 system/pa_push.py`. Il n'envoie rien si PA a déjà exactement cette version.

## Depuis le serveur : automatique et bouton du moniteur

- **Automatique** : au démarrage du site, `check_usb.py` lance `site-pa-push.service`. Il envoie `pa/` seulement si « pa.version »
  de `site-version` diffère de la dernière version envoyée avec succès (mémorisée dans `/var/lib/site/site-version`).
  **Quand tu changes `pa/`, incrémente `pa.version`.** Si PythonAnywhere est injoignable, il réessaie toutes les 5 minutes.
- **Bouton** : moniteur > Services > « PythonAnywhere » > « Mettre à jour PythonAnywhere » (admin). Le site dépose une demande
  vide dans `/run/site-pa/request` ; `site-pa-push.path` lance le même service (en root), qui envoie à coup sûr (PythonAnywhere ne
  remplace rien si l'empreinte est déjà la sienne). L'avancement s'affiche sous le bouton (`/run/site-pa/status.json`).
- L'adresse (« pa.url ») vient **uniquement** de `site-version`, qui appartient à root : un site compromis ne peut pas rediriger l'envoi.
- `pa/` est mis à `root` à chaque démarrage (non modifiable par le site, `.env` en 600) : le site ne peut ni lire les secrets ni
  changer le code qui sera envoyé. Pour modifier `pa/` depuis un autre PC, il faut donc les droits root sur la clé (comme pour `system/`).
- Les messages du service sont dans les logs du moniteur (source « site-pa-push ») et dans `log.txt` sur la clé.
- Nouveautés côté `site-version` : section `pa` (`version`, `url`) et, dans `system`, `pa_push.py`, `site-pa-push.service`,
  `site-pa-push.path`. `check_usb.py` passe en 1.2.0 et se relance tout seul, puis installe le reste.

## Ce que fait l'amorceur à chaque envoi

1. Vérifie la signature (HMAC-SHA256 avec `UPDATE_SECRET`, horodatage ±5 min, une signature ne sert qu'une fois, 10 échecs = blocage 10 min).
2. Dézippe dans `pa.new` en refusant les chemins qui sortent du dossier et les liens symboliques. **Ignorés** : `data/`, `.git/`, `__pycache__`, `*.pyc`.
3. Vérifie : `hub/__init__.py`, `wsgi.py` et `updater.py` présents ; syntaxe de tous les `.py` ; import à blanc de l'appli et ouverture d'une **copie de la vraie base** avec le nouveau code, dans un sous-processus (les migrations s'y jouent d'abord : si elles échouent, rien n'est remplacé).
   Si le `.env` du zip n'a pas d'`UPDATE_SECRET`, l'envoi est refusé (sinon plus aucune mise à jour possible). Si le zip n'a pas de `.env`, l'actuel est gardé.
4. Sauvegarde la base (`pa.backups/hub-AAAAMMJJ-HHMMSS.sqlite`, les 5 dernières).
5. `pa` → `pa.prev`, `pa.new` → `pa`, et `data/` suit la nouvelle version. Si une étape échoue, tout est remis comme avant.
6. Répond, **puis** recharge : touch du fichier WSGI de `/var/www/` (= bouton Reload : PA tue l'ancien processus et démarre le nouveau).
   Sinon `uwsgi.reload()`, en dernier recours arrêt du processus (PA le relance). `pa_push.py` attend que `loaded` = la version envoyée.

Tout refus est écrit dans `/home/zevyk/pa.update.log` (avec les mises à jour réussies).

## Si ça tourne mal

- **Le site ne démarre plus après un envoi** : le fichier WSGI de `/var/www/` revient tout seul à `pa.prev` (une fois) et le site redémarre. L'ancienne version cassée reste dans `pa.failed` pour l'examiner.
- **Le site démarre mais se comporte mal** : `python3 system/pa_push.py --rollback`. Attention : si la nouvelle version a migré la base (ex. rôle `owner`), l'ancien code ne la comprend plus. Restaure alors aussi la sauvegarde la plus récente de `/home/zevyk/pa.backups/` (dans `data/hub.sqlite`).
- **Plus rien ne répond, même la page de diagnostic** : onglet Web > Reload ; sinon remettre `updater.py` + le fichier WSGI à la main (installation ci-dessus).
- Le secret ne marche plus (401) : vérifier `UPDATE_SECRET` des deux côtés et l'heure de ta machine.

## Limites à connaître

- Le fichier WSGI de `/var/www/` n'est **pas** mis à jour par l'API (c'est voulu : c'est lui qui rattrape un envoi cassé).
- Un seul processus web suffit au mode normal ; avec plusieurs processus (comptes payants), un autre processus pourrait servir une requête pendant l'échange des dossiers (quelques millisecondes).
- Taille max du zip : 25 Mo (le dossier `pa/` actuel fait quelques dizaines de Ko).
- `UPDATE_SECRET` est dans `pa/.env` sur la clé : quiconque peut lire cette clé peut envoyer du code à PA. Garde-la comme le reste de tes secrets.
