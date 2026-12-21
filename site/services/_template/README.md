# Créer un service

1. Copie ce dossier : `cp -r services/_template services/monservice` (le nom du dossier = l'`id`).
2. Dans `service.json`, mets le même `id`, un **port libre** (5102, 5103…), le rôle minimum (`access`),
   un nom et une description par langue, une couleur. L'icône est le fichier `icon.svg` à la racine du dossier (SVG en couleurs, indépendantes des thèmes ;
   une icône par défaut s'affiche tant qu'il n'existe pas).
3. Écris tes routes dans `app.py`, dans la fonction `register(app, svc)`.
4. Relance `start_server.py` : la tuile apparaît toute seule dans l'accueil et dans la sidebar,
   pour les rôles qui y ont accès.

## Ce que tu reçois gratuitement
- `g.user` : l'utilisateur (`pseudo`, `role`, `lang`, `is_guest`…) ; `g.user.at_least("vip")`.
- Sidebar, thème, langue, protection CSRF, page « session expirée » et « banni » : rien à écrire.
- Dans les templates : `{% extends "layout.html" %}`, `t('cle')`, `service_url('autre')`, `asset('fichier.css')`
  (fichiers dans `static/`), `{{ csrf_input() }}` dans chaque formulaire POST, `can('droit')`.
- Droits fins : déclare-les dans `perms` (`"logs.clear": "admin"`), puis `@require("logs.clear")` ou `can("logs.clear")`.
- Traductions : tes textes anglais vont dans `lang/en/<id>.json` (à côté de `lang/en/_template.json`, qui montre le format) ; tes clés sont préfixées par l'id (`t('monservice.titre')`).
  Les autres langues se traduisent à partir de l'anglais ; tes corrections à la main vont dans `lang/manual/<langue>/<id>.json`.
- Pour les `fetch` JavaScript : ajoute l'en-tête `X-CSRF-Token` (valeur de `csrf_token()`) sur les POST.
- Évite les attributs `style=""` et les scripts inline : la CSP les bloque (utilise des classes et des fichiers `.js`).
