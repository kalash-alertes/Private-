# Comment exécuter l'application

Tout tourne dans **trois conteneurs Docker** : PostgreSQL, le backend (API, collecte et réception syslog) et le frontend
(interface web). Sur ce poste, Docker fonctionne dans **WSL** (distribution `Ubuntu-SOC`, celle par défaut) : chaque
commande `docker` est donc précédée de `wsl`.

> **Sur une machine virtuelle Kali (VirtualBox)** : mêmes conteneurs, mais commandes sans `wsl` et quelques pièges
> propres aux VM (dossier partagé, `.env` partagé, réseau). Voir [running_on_kali_virtualbox.md](./running_on_kali_virtualbox.md).

Toutes les commandes se tapent dans **PowerShell**, depuis le dossier du projet :

```powershell
cd C:\Users\saoul\folder\Intelligentsia_SOC
```

---

## Le plus simple : les scripts de démarrage

Dans WSL (ou sur un Linux avec Docker), depuis le dossier du projet :

| Je veux… | Commande |
|---|---|
| Démarrer pour **développer** (le code modifié est repris tout seul) | `sh start-dev.sh` |
| Démarrer en **production** (code figé, redémarrage automatique) | `sh start-prod.sh` |

Le script crée le `.env` s'il manque, génère les mots de passe des comptes de l'assistant IA, construit et démarre les
quatre conteneurs, attend qu'ils répondent et affiche l'adresse. `start-prod.sh` refuse de démarrer si le mot de passe
de la base est encore celui de l'exemple. Assistant IA : créer un jeton d'abonnement avec `claude setup-token`, puis
ajouter `CLAUDE_CODE_OAUTH_TOKEN=...` dans le `.env` (aucune clé API)
(voir [ai_assistant.md](./ai_assistant.md)).

**Ouvrir l'application aux autres postes du réseau** (pour que d'autres analystes utilisent l'assistant IA, par exemple) :
depuis Windows, dans un PowerShell **administrateur** :
`powershell -ExecutionPolicy Bypass -File scripts\start_windows_access_proxy.ps1 -ExposeOnNetwork -AllowedRemoteAddresses "192.168.1.0/24"`
(adapter au réseau de l'équipe). Les autres postes ouvrent `http://<adresse de ce PC>:8090`. Chacun se connecte avec
son compte ; les échanges ne sont pas chiffrés (HTTP) : ne l'ouvrir qu'au réseau de confiance de l'équipe.

## 1. La toute première fois (une seule fois)

```powershell
# 1. Créer le fichier de configuration à partir du modèle
Copy-Item .env.example .env

# 2. Télécharger les paquets Python pour Docker (depuis Windows, voir « Pourquoi » plus bas)
powershell -File scripts\download_docker_wheels.ps1

# 3. Construire l'image et démarrer les trois conteneurs
wsl docker compose up --build -d
```

Au démarrage, l'application **crée ou met à jour les tables automatiquement** (migrations Alembic) : rien à faire.

**Premier compte** : avant l'étape 3, remplir dans le `.env` `INITIAL_ADMINISTRATOR_USERNAME`,
`INITIAL_ADMINISTRATOR_DISPLAY_NAME` et `INITIAL_ADMINISTRATOR_PASSWORD` (10 caractères minimum). Au démarrage, si
aucun compte n'existe, cet administrateur est créé ; se connecter avec, puis créer les comptes de l'équipe dans
**Paramètres > Utilisateurs** (voir [user_accounts.md](./user_accounts.md)). Changer ensuite son mot de passe dans
l'application et le retirer du `.env`.

> **Pourquoi l'étape 2 ?** Depuis Docker sous WSL, les téléchargements Python (PyPI) se coupent en plein fichier.
> Windows, lui, télécharge sans problème : le script met les paquets dans `docker_wheels/`, et Docker les installe
> depuis ce dossier, sans Internet.

---

## 2. Tous les jours

| Je veux… | Commande |
|---|---|
| **Démarrer** | `wsl docker compose up -d` |
| **Arrêter** (les données sont conservées) | `wsl docker compose down` |
| Voir si ça tourne | `wsl docker compose ps` |
| Lire les messages de l'application | `wsl docker compose logs -f backend` (`Ctrl+C` pour quitter) |
| Redémarrer l'application seule | `wsl docker compose restart backend` |

Pendant le développement, le code du dossier est **monté dans le conteneur** et l'application **redémarre toute seule**
quand un fichier Python change : pas besoin de reconstruire l'image pour voir une modification. La configuration
Alembic est incluse dans l'image avec des permissions de lecture compatibles avec l'utilisateur non-root du backend.
Le groupe du dossier partagé est `968` par défaut ; si nécessaire, définissez `DOCKER_SHARED_GROUP_ID` dans
l'environnement avant de démarrer Docker Compose.

**Reconstruire l'image** (`--build`) si `requirements.txt`, le `Dockerfile` ou `alembic.ini` change :

```powershell
powershell -File scripts\download_docker_wheels.ps1   # seulement si requirements.txt a changé
wsl docker compose up --build -d
```

---

## 3. Ouvrir l'application

Sur ce poste, **le navigateur Windows n'atteint pas directement les ports de WSL** (Chrome et Edge affichent
`ERR_CONNECTION_TIMED_OUT`, alors que la même adresse répond depuis WSL). On passe donc par un petit relais, à lancer
une fois après chaque redémarrage du PC :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows_access_proxy.ps1
```

Puis ouvrir **http://127.0.0.1:8090**. Si une page restait bloquée ou vide (ancien relais), relancer le relais :
la version actuelle se connecte au dernier moment et réessaie seule une page qui n'a pas répondu. Le relais garde aussi WSL éveillé : les conteneurs ne s'arrêtent plus quand
on ne tape plus de commande `wsl`. Il n'écoute que sur ce PC (pas d'accès depuis le réseau).

**Assistant IA lent (plusieurs minutes pour répondre)** : sur ce poste, les connexions de Docker (dans WSL) vers les
serveurs de Claude se bloquent souvent. Solution temporaire : faire passer ces connexions par Windows. À lancer une
fois après chaque redémarrage du PC :

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_windows_outbound_proxy.ps1
```

Le `.env` contient déjà `AI_WORKER_HTTPS_PROXY=http://host.docker.internal:8094`. Si le proxy n'est pas lancé, les
questions à l'assistant échouent (connexion refusée) : le lancer, ou vider cette ligne puis
`wsl docker compose up -d ia_worker`. Sous Linux (version finale), ce proxy n'est pas utilisé.

| Quoi | Adresse |
|---|---|
| **Interface des analystes, depuis Windows (via le relais)** | http://127.0.0.1:8090 |
| Interface des analystes, accès direct (si le navigateur y arrive) | http://localhost:8001 |
| Documentation interactive de l'API (backend) | http://localhost:8002/docs |
| API JSON (backend) | http://localhost:8002/api/... (ex. http://localhost:8002/api/health) |
| Base PostgreSQL (outil comme DBeaver, pgAdmin) | `localhost:5432`, base `soc_incidents`, utilisateur et mot de passe dans `.env` |

---

## 4. Voir des données de test (démonstration)

Avec `APP_IS_IN_DEMO=true` (valeur par défaut du `.env`), l'application **invente quelques alertes à chaque collecte**
(toutes les 30 secondes, ou bouton « Lancer une collecte maintenant » dans **Journaux**). Un bandeau rayé orange
« MODE DÉMONSTRATION » est affiché en haut de chaque page. Pour lire le vrai FortiAnalyzer : [connecting_fortianalyzer.md](./connecting_fortianalyzer.md).

En plus, pour remplir tous les écrans d'un coup (playbooks, incidents à différents stades) :

```powershell
wsl docker compose exec backend python -m scripts.load_synthetic_demo_data
```

> **Uniquement en mode démonstration.** Si le `.env` contient `APP_IS_IN_DEMO=false` (vrais logs FortiAnalyzer),
> le script refuse avec « Refusé : APP_IS_IN_DEMO=false » et ne crée rien : on ne mélange jamais des données
> inventées avec de vraies alertes. Pour charger les données de test : mettre `APP_IS_IN_DEMO=true` dans le `.env`,
> redémarrer (`wsl docker compose up -d`), puis relancer la commande. Après `docker compose down -v` (volume
> supprimé), la base repart vide : il faut relancer la commande.

Puis rafraîchir http://localhost:8001. Le script crée :

| Élément | Contenu |
|---|---|
| 3 playbooks | intrusion, malware, phishing (marqués « démonstration », ce ne sont **pas** de vraies procédures) |
| 8 alertes | identifiants commençant par `SYNTHETIQUE-DEMO-`, sévérités variées |
| 6 incidents | 4 **en cours** (nouveau, en cours, en attente), 2 **traités** (résolu, clôturé), avec des étapes cochées |
| 2 alertes sans incident | visibles dans **Alertes** avec le bouton « Créer l'incident » |
| 1 import | visible dans **Journaux** |
| Événements | visibles dans **Paramètres > Journal d'audit** |

Ces données sont **inventées**. Relancer le script ne crée pas de doublons d'alertes. Le script refuse de s'exécuter si `APP_IS_IN_DEMO=false` (base alimentée par le vrai FortiAnalyzer).

**À essayer** pour faire le tour :
1. **Incidents** : passer de l'onglet « En cours » à « Traités », filtrer, chercher.
2. Cliquer sur un incident : son **playbook** s'affiche, cocher une étape (« Fait »).
3. **Alertes** : créer l'incident d'une alerte restante.
4. **Paramètres > Réponse aux incidents** : mettre « critique » à 1 minute, activer l'escalade, attendre une minute,
   puis cliquer sur « Lancer l'escalade maintenant » : les incidents critiques en retard sont escaladés.
5. **Paramètres > Journal d'audit** : retrouver tout ce qui vient d'être fait.

---

## 5. Repartir d'une base vide

```powershell
wsl docker compose down -v      # ATTENTION : -v supprime DÉFINITIVEMENT toutes les données de la base
wsl docker compose up -d        # recrée une base vide (tables recréées automatiquement)
```

Sans `-v`, `down` arrête simplement les conteneurs et garde les données.

---

## 6. Lancer les tests

Les tests n'ont besoin ni de Docker ni de PostgreSQL (ils utilisent une base temporaire SQLite).
Ils tournent avec le Python de Windows :

```powershell
python -m pip install -r requirements.txt   # une seule fois (et après un changement de requirements.txt)
python -m pytest
```

Résultat attendu : tous les tests passent ; quelques-uns sont « skipped » (ceux qui demandent un PostgreSQL de test
dédié, voir [docs/technical/testing.md](../technical/testing.md)).

---

## 7. En cas de problème

| Symptôme | Cause probable | Solution |
|---|---|---|
| Le navigateur affiche `ERR_CONNECTION_TIMED_OUT` sur `localhost:8001` | Connexions Windows → WSL perdues sur ce poste | Passer par le relais : `scripts\start_windows_access_proxy.ps1`, puis http://127.0.0.1:8090 |
| La page ne répond plus après une pause | WSL s'est arrêté (inactivité) et a coupé les conteneurs | `wsl docker compose up -d` ; le relais évite ce cas |
| La page ne répond pas juste après le démarrage | L'application démarre encore (quelques secondes) | Attendre puis rafraîchir ; vérifier `wsl docker compose logs backend` |
| Construction : `Read timed out` ou `from versions: none` | Téléchargement PyPI coupé dans Docker | `powershell -File scripts\download_docker_wheels.ps1` puis `wsl docker compose up --build -d` |
| Construction : un paquet manque (ex. `uvloop`) | Paquet réservé à Linux, ignoré par pip sous Windows | L'ajouter dans `scripts/download_docker_wheels.ps1` (comme `uvloop`) et relancer le script |
| `pip install` sous Windows : version introuvable | Version qui n'existe pas pour Python 3.14 | Choisir une version disponible pour 3.12 **et** 3.14 dans `requirements.txt` |
| `No 'script_location' key found in configuration`, ou « fichier … illisible dans le conteneur » | Projet dans un **dossier partagé VirtualBox** (`/media/sf_...`) : ses fichiers sont réservés au groupe `vboxsf`, illisibles pour le compte du conteneur | **Recommandé** : cloner le projet sur le disque de la machine virtuelle (`git clone` dans le dossier personnel), puis `docker compose up --build -d`. Sinon : `BACKEND_CONTAINER_USER=root` dans le `.env` |
| Rien ne correspond, ou `alembic.ini` absent | Mauvaise branche : `main` contient l'ancienne version | `git checkout feature/fortianalyzer-collector` |
| `port is already allocated` sur un port PostgreSQL ou web | Un autre programme utilise le port | Changer `POSTGRES_PORT`, `FRONTEND_PORT` ou `BACKEND_API_PORT` dans `.env` |
| Erreur de base après avoir changé le code des tables | Une migration manque | Voir [docs/technical/database.md](../technical/database.md) (« Modifier le schéma ») |

---

## Rappel important

L'application **n'a pas encore de connexion des utilisateurs** : elle ne doit pas être ouverte en dehors de ce poste
(les ports ne sont accessibles que depuis la machine elle-même).
