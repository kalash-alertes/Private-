# Comptes utilisateurs, connexion et contrôle d'accès

Fonctionnalité : `backend/features/user_accounts/` · pages : `web_interface/pages/sign_in_page.py`,
`web_interface/pages/settings_users_page.py` · garde : `web_interface/authentication.py` · migration `0007`.

## Rôles

| Rôle (`utilisateurs.role`) | Accès |
|---|---|
| `administrateur` | Toutes les pages, y compris toute la section **Paramètres** (`/parametres/...` : délais, escalade, playbooks, journal d'audit, Utilisateurs) |
| `analyste` | Toutes les pages **hors `/parametres/...`** : tableau de bord, incidents (avec leur playbook), alertes, journaux, logs bruts, assistant IA |

Le contrôle est **côté serveur** : les routeurs de la section Paramètres sont branchés avec
`Depends(require_administrator)` (`ADMINISTRATOR_PAGE_ROUTERS`, `web_interface_registration.py`). Un analyste qui
tape l'adresse ou envoie un formulaire à la main reçoit **403**. Les entrées « Playbooks » et « Paramètres » du menu
portent `is_administrator_only=True` et ne lui sont pas montrées, mais ce n'est qu'un confort.
Côté API, `/api/parametres/...` utilise `require_administrator_api_caller` : session d'analyste → 403 ; le service
frontend (jeton interne) reste admis.

## Tables (migration `0007_add_user_accounts_and_sessions`)

`utilisateurs`

| Colonne | Type | Notes |
|---|---|---|
| `id` | UUID | clé primaire |
| `nom_utilisateur` | varchar(64) | unique ; `^[a-z0-9._-]{3,64}$`, enregistré en minuscules |
| `nom_affiche` | varchar(128) | non vide (CHECK) |
| `role` | varchar | CHECK `administrateur` / `analyste` |
| `empreinte_mot_de_passe` | text | `scrypt$n$r$p$sel_b64$empreinte_b64` |
| `date_creation`, `date_derniere_connexion` | TIMESTAMPTZ | |
| `tentatives_connexion_echouees` | int ≥ 0 | remis à 0 à la connexion réussie |
| `verrouille_jusqu_a` | TIMESTAMPTZ null | verrouillage temporaire |

`sessions_utilisateur` : `id`, `utilisateur_id` (FK `ON DELETE CASCADE`, indexée), `empreinte_jeton` (SHA-256 hex,
unique), `date_creation`, `date_expiration`.

Les rôles PostgreSQL de l'assistant IA (`soc_ia_lecteur`, `soc_ia_redacteur`) n'ont que des droits explicites
(migration `0005`) : ils **ne voient pas** ces tables.

La migration élargit aussi la contrainte `ck_journal_audit_type_evenement_allowed_values` à trois nouveaux types :
`utilisateur_cree`, `utilisateur_supprime`, `mot_de_passe_modifie`. Le `downgrade` supprime d'abord ces événements.

## Mots de passe

- `password_hashing.py` : `hashlib.scrypt` (n = 2^14, r = 8, p = 1, sel de 16 octets, clé de 32 octets). Pas de
  dépendance externe. Comparaison par `hmac.compare_digest`.
- Longueur : 10 à 128 caractères (`MINIMUM_PASSWORD_LENGTH`, `MAXIMUM_PASSWORD_LENGTH`).
- Compte inconnu : `spend_password_verification_time()` calcule quand même une empreinte, pour que la durée de
  réponse ne révèle pas si un identifiant existe. Le message est toujours « Identifiant ou mot de passe incorrect. ».

## Sessions

1. `sign_in` vérifie le mot de passe, crée un jeton `secrets.token_urlsafe(32)`, stocke **son empreinte SHA-256**
   et renvoie le jeton en clair une seule fois.
2. Le frontend le pose dans le cookie `soc_session` : `HttpOnly`, `SameSite=Lax`, `Secure` si
   `SESSION_COOKIE_IS_SECURE=true` (à activer en HTTPS), durée `USER_SESSION_DURATION_HOURS` (12 h par défaut).
3. À chaque page, `read_signed_in_user` retrouve la session par l'empreinte, vérifie l'expiration, et renvoie un
   `SignedInUser` (id, identifiant, nom affiché, rôle).
4. `sign_out` supprime la ligne : rejouer l'ancien cookie ne marche plus.

Verrouillage : `MAXIMUM_FAILED_SIGN_IN_ATTEMPTS = 5` échecs → `verrouille_jusqu_a = maintenant + 15 min`. L'échec est
enregistré dans une transaction validée immédiatement (sinon une erreur ultérieure l'annulerait).

## Règles de gestion des comptes (`service.py`)

| Action | Règle | Erreur |
|---|---|---|
| Créer | identifiant unique | `ResourceConflictError` → message sur le champ |
| Supprimer | pas soi-même, pas le dernier administrateur ; supprime aussi ses sessions | `DomainError` |
| Changer un mot de passe | ferme toutes les sessions du compte, sauf la session courante de l'administrateur qui agit | — |

Chaque action écrit un événement du journal d'audit (`acteur` = identifiant de l'administrateur). Le mot de passe
n'apparaît jamais dans le journal ni dans les logs.

## Pages et protection des routes (frontend)

| Route | Accès | Rôle |
|---|---|---|
| `GET/POST /connexion` | public | formulaire ; `suivant` validé par `is_safe_redirect_target` (pas de redirection vers un autre site) |
| `POST /deconnexion` | connecté | supprime la session et le cookie |
| toutes les pages `/parametres/...` | administrateur | délais, escalade, playbooks, journal d'audit |
| `GET/POST /parametres/utilisateurs` | administrateur | liste + création |
| `POST /parametres/utilisateurs/{id}/mot-de-passe` | administrateur | changement (avec confirmation) |
| `POST /parametres/utilisateurs/{id}/suppression` | administrateur | suppression |
| toutes les autres pages | connecté (analyste ou administrateur) | `Depends(require_signed_in_user)` au niveau du routeur |

Réponses quand l'accès est refusé (gestionnaires dans `web_interface_registration.py`) :

- pas connecté + navigation de page (`GET`, `Accept: text/html`) → **303** vers `/connexion?suivant=<page>` ;
- pas connecté, autre requête (fetch, SSE, POST) → **401** JSON ;
- connecté mais analyste sur une page administrateur → **403** (page d'erreur).

Défenses complémentaires :

- **CSRF** : sur `POST/PUT/PATCH/DELETE`, l'hôte d'`Origin` (ou à défaut de `Referer`) doit être égal à l'en-tête
  `Host` ; sinon 403. Le cookie `SameSite=Lax` bloque déjà l'essentiel ; cette vérification couvre les cas restants.
  Le proxy d'accès Windows (port 8090) relaie les octets sans réécrire `Host` ni `Origin`, donc reste compatible.
- En-têtes sur toutes les réponses : `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: same-origin`. Page de connexion en `Cache-Control: no-store`.

## API backend (`/api`)

Toutes les routes métier dépendent de `require_authenticated_api_caller` (dans `main.py`, au niveau de chaque
`include_router`). Un appel est accepté si :

- il porte un cookie de session valide ; **ou**
- il porte l'en-tête `X-Service-Interne` égal au jeton interne (comparaison à temps constant). C'est ainsi que le
  frontend appelle le backend (`backend_gateway.py`).

Jeton interne : `INTERNAL_SERVICE_TOKEN` s'il est défini, sinon HMAC-SHA256(`DATABASE_URL`,
`"intelligentsia-soc-frontend-backend"`). Les deux conteneurs partagent `DATABASE_URL` : le repli fonctionne sans
configuration et reste secret tant que `DATABASE_URL` l'est. `/api/health` reste ouvert (sondes Docker).

## Premier administrateur

Au démarrage du backend (lifespan), `create_initial_administrator_if_no_user_exists` crée un compte depuis
`INITIAL_ADMINISTRATOR_USERNAME`, `INITIAL_ADMINISTRATOR_DISPLAY_NAME`, `INITIAL_ADMINISTRATOR_PASSWORD`,
**uniquement si la table est vide**. Ensuite ces variables n'ont plus d'effet. Le log indique l'identifiant créé, jamais
le mot de passe ; une erreur ne journalise que son type.

## Assistant IA

Les conversations sont rattachées à `str(utilisateur.id)` (colonne `ia_conversations.identifiant_utilisateur`) au lieu
de l'ancien cookie `soc_ia_utilisateur`. Les conversations créées avant la migration restent en base mais ne sont plus
rattachées à personne (aucune n'apparaît dans l'historique).

## Tests

- `tests/features/user_accounts/test_user_accounts_service.py` : empreintes, connexion, messages identiques,
  verrouillage, expiration, déconnexion, unicité, validation, règles de suppression, fermeture des sessions.
- `tests/web_interface/test_authentication_and_users_pages.py` : redirection / 401, cookie et en-têtes, mauvais mot de
  passe, redirection ouverte refusée, 403 analyste sur chaque route utilisateurs (GET et POST), parcours
  administrateur complet, déconnexion côté serveur, POST inter-site refusé, API 401 / jeton interne / `health`.
- `tests/conftest.py` : `web_client` est connecté en administrateur de test, `unauthenticated_web_client` ne l'est
  pas ; `api_client` court-circuite `require_authenticated_api_caller`.
