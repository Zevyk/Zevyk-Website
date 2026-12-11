# À faire côté PythonAnywhere

Tout ce qui était prévu est fait : rôle `owner`, API des invités et mise à jour automatique.

- **Rôle `owner`** : voir « Rôles » dans `README.md`. Variable `OWNER_EMAIL` dans `pa/.env`.
- **API des invités** (sans e-mail, jeton serveur) : `GET /api/admin/guests?days=N` (modérateur) → `{"total", "inactive"}` ;
  `POST /api/admin/guests/purge` `{"days": N}` (admin) → `{"deleted"}`. N entre 1 et 3650. Jamais d'adresse ni de pseudo dans les réponses.
- **Liste des comptes sans invités** : `GET /api/admin/users?exclude_guests=1` (le moniteur ne l'utilise pas encore).
- **Mise à jour automatique** : `doc-pa-maj.md`.
