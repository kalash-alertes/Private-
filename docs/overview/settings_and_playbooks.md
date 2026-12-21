# Paramètres, playbooks, délais et journal d'audit — vue d'ensemble

Toute la section **Paramètres** (et la liste des playbooks) est réservée aux **administrateurs** : un analyste ne la
voit pas dans le menu et le serveur la lui refuse. Il voit toujours le playbook de chaque incident dans sa fiche.

## Réponse aux incidents

### Délais de traitement

Pour chaque niveau de sévérité (critique, haute, moyenne, faible, information), l'équipe fixe le temps dont elle
dispose pour traiter un incident. Exemple : un incident critique doit être traité en 1 heure.

- La **date limite** d'un incident = son heure de création + le délai de sa sévérité.
- Si on change la sévérité d'un incident, sa date limite change aussi.
- Les valeurs de départ sont indicatives : **l'équipe doit les ajuster** à ses engagements.

### Escalade automatique

Pour chaque sévérité, on peut activer l'escalade : si un incident est toujours ouvert après sa date limite,
l'application le marque « escaladé » et, si une personne est indiquée, le lui réattribue. Cela n'arrive qu'une fois par
incident, c'est noté dans le journal d'audit, et **rien n'est exécuté sur l'infrastructure**. La vérification se fait
automatiquement toutes les 5 minutes, ou à la demande avec le bouton « Lancer l'escalade maintenant ».

### Playbooks

Un playbook est une procédure : un **nom**, une **liste d'étapes** dans l'ordre, et une **source** obligatoire (la
documentation ou la procédure interne validée d'où il vient — l'application ne présente jamais une procédure sans
référence).

- On peut lui associer une **catégorie** d'incident (par exemple « intrusion ») : chaque nouvel incident de cette
  catégorie reçoit automatiquement ce playbook.
- Dans la fiche d'un incident, l'analyste coche les étapes réalisées ; la liste des incidents montre l'avancement
  (« 2/4 »).
- Modifier un playbook garde les cases déjà cochées pour les étapes conservées.
- Chaque playbook est aussi un **fichier JSON lisible** dans `db/playbooks/` : l'interface l'écrit, et un fichier
  modifié à la main est repris avec **Synchroniser avec les fichiers**. 13 procédures publiques et sourcées y sont
  fournies (fiches IRM du CERT Société Générale / CERT aDvens, force brute d'après MITRE ATT&CK) : voir
  [raw_logs_and_reference_playbooks.md](raw_logs_and_reference_playbooks.md).

## Journal d'audit

La liste de tout ce qui s'est passé : incident créé ou modifié, étape cochée, escalade, playbook créé, paramètre
changé, compte créé ou supprimé, mot de passe modifié. On ne peut ni modifier ni effacer un événement.

## Utilisateurs

Création, suppression et changement de mot de passe des comptes : voir [user_accounts.md](./user_accounts.md).
L'ancienne section « Clients », vide et sans usage prévu, a été supprimée.
