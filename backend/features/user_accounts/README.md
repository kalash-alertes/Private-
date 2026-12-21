# Fonctionnalité `user_accounts` : comptes, rôles et sessions

Rôle : savoir **qui** utilise l'application et **ce qu'il a le droit de faire**.
Deux rôles : `administrateur` (tout, y compris la section Paramètres et la gestion des comptes) et `analyste` (tout
sauf la section Paramètres, refusée par le serveur : pages `/parametres/...` et API `/api/parametres/...`).
Doc détaillée : [docs/technical/user_accounts.md](../../../docs/technical/user_accounts.md) ·
vue d'ensemble : [docs/overview/user_accounts.md](../../../docs/overview/user_accounts.md).

## Fichiers

| Fichier | Rôle |
|---|---|
| `models.py` | Tables `utilisateurs` et `sessions_utilisateur` (migration `0007`) |
| `schemas.py` | Entrées validées (création de compte, changement de mot de passe), `SignedInUser`, `SignInResult` |
| `password_hashing.py` | Empreintes scrypt (bibliothèque standard) et comparaison à temps constant |
| `repository.py` | Accès base (comptes, sessions) ; aucune règle métier |
| `service.py` | Connexion, verrouillage, déconnexion, création/suppression de comptes, changement de mot de passe, premier administrateur |
| `authentication_dependencies.py` | Dépendances FastAPI de l'API `/api` : session OU jeton interne du frontend ; `/api/parametres/...` refuse en plus les analystes |

Pas de `router.py` : les pages (`/connexion`, `/parametres/utilisateurs`) vivent dans `web_interface/` et appellent `service.py`.

## Règles à retenir

- Le mot de passe n'est **jamais** stocké ni journalisé : seule son empreinte scrypt l'est.
- Le jeton de session n'est stocké que sous forme d'empreinte SHA-256 : une fuite de la table ne donne pas de session.
- 5 échecs de connexion → compte verrouillé 15 min. Message d'erreur identique pour « compte inconnu » et
  « mauvais mot de passe ».
- Impossible de supprimer son propre compte ou le dernier administrateur.
- Changer un mot de passe ferme toutes les sessions du compte (sauf celle de l'administrateur qui fait le changement).
- Premier démarrage : si aucun compte n'existe, le backend crée l'administrateur décrit par
  `INITIAL_ADMINISTRATOR_*` dans `.env`.

## Tester

```
pytest tests/features/user_accounts tests/web_interface/test_authentication_and_users_pages.py
```
