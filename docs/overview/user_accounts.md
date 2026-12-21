# Comptes et connexion

## À quoi ça sert

L'application n'est plus ouverte à toute personne qui connaît son adresse : il faut **se connecter** avec un
identifiant et un mot de passe. Chaque action (création d'incident, question à l'assistant IA…) est ainsi rattachée à
une vraie personne.

## Deux types de comptes

- **Administrateur** : accès à tout, y compris toute la section **Paramètres** (délais, escalade, playbooks, journal
  d'audit et **Utilisateurs** pour créer des comptes, en supprimer et changer leurs mots de passe).
- **Analyste** : tableau de bord, incidents (avec leur playbook), alertes, journaux, logs bruts et assistant IA. **Aucun
  accès aux Paramètres** ni à la liste des playbooks : ces entrées n'apparaissent pas dans son menu et, même en tapant
  l'adresse, le serveur refuse.

## Au quotidien

- En ouvrant l'application, la page **Connexion** s'affiche. Après connexion, on revient sur la page demandée.
- Votre nom et votre rôle sont affichés en bas du menu de gauche ; le bouton à côté vous **déconnecte**.
- Une session dure 12 heures, puis il faut se reconnecter.
- Après 5 mots de passe erronés, le compte est bloqué 15 minutes (protection contre les essais au hasard).
- Mot de passe oublié : un administrateur en définit un nouveau dans Paramètres > Utilisateurs. Toutes les sessions
  ouvertes avec l'ancien sont alors fermées.

## Le tout premier compte

Au premier démarrage, il n'existe aucun compte. Le fichier `.env` décrit le premier administrateur
(`INITIAL_ADMINISTRATOR_USERNAME`, `INITIAL_ADMINISTRATOR_DISPLAY_NAME`, `INITIAL_ADMINISTRATOR_PASSWORD`) : il est créé
automatiquement au démarrage, une seule fois. Une fois connecté, changez son mot de passe dans l'application puis
retirez-le du `.env`.

## Ce qu'on ne peut pas faire (volontairement)

- Supprimer son propre compte, ou le dernier administrateur : on ne peut pas se retrouver sans administrateur.
- Lire un mot de passe : l'application ne garde qu'une empreinte, impossible à « déchiffrer ».

Détails techniques : [user_accounts.md](../technical/user_accounts.md).
