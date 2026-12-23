# Traitement des alertes et incidents — vue d'ensemble

## Le parcours d'une alerte

1. **Import** : un programme (le « collecteur », à venir) récupère les alertes de FortiAnalyzer (dangerosité moyenne, haute et critique).
   Chaque passage est noté dans l'**historique des imports** : quand, réussi ou non, combien d'alertes reçues,
   nouvelles, déjà connues. En cas d'échec, une explication est enregistrée (sans mot de passe ni jeton).
2. **Log** : chaque alerte n'est enregistrée **qu'une seule fois**, même si elle est revue plusieurs fois.
   Sa gravité d'origine (« criticité source ») est conservée telle quelle, pour toujours.
3. **Incident** : quand une alerte mérite un traitement, l'analyste ouvre un incident à partir d'elle
   (une alerte = un incident au maximum). La création se fait en
   deux étapes : **choisir l'alerte** (ou partir directement de la page Alertes), puis **vérifier** le formulaire déjà
   rempli (titre, catégorie et son plan de réponse, gravité, responsable). La gravité proposée est celle de l'alerte.
   Si l'alerte a déjà un incident, l'application ouvre cet incident.
4. **Traitement** : l'analyste peut
   - changer le **statut** (nouveau, en cours, en attente, résolu, clôturé) ;
   - **réévaluer la gravité** à la hausse ou à la baisse — la gravité d'origine reste visible à côté ;
   - déclarer un **faux positif**, toujours avec une justification écrite ;
   - **attribuer** l'incident à une personne (ou retirer l'attribution).
5. **Clôture** : la date de clôture est enregistrée automatiquement. Un incident clôturé ne peut plus être modifié ;
   pour le corriger, on le **rouvre** (la date de clôture est alors effacée).

6. **Suivi** : chaque incident a une référence (INC-000001), un titre et une catégorie. Le **playbook** de sa
   catégorie lui est attribué automatiquement ; l'analyste coche les étapes au fur et à mesure. Une **date limite**
   dépend de sa sévérité ; en cas de retard, l'incident peut être **escaladé** automatiquement
   (voir [settings_and_playbooks.md](./settings_and_playbooks.md)).
7. **Traçabilité** : chaque changement est inscrit au **journal d'audit**.
8. **Suppression** : un incident créé par erreur peut être supprimé depuis sa fiche. Par sécurité, il ne suffit pas de
   cliquer : il faut **faire glisser** le bouton rouge jusqu'au bout. L'alerte d'origine reste, et la suppression
   (qui, quand, quel incident) est inscrite au journal d'audit.

9. **Rapport** : quand un incident est résolu ou clôturé, le bouton **Rapport** de sa fiche ouvre un document prêt à
   enregistrer en PDF ou à imprimer. Pour en réunir plusieurs, cochez-les dans l'onglet **Traités** puis cliquez sur
   **Créer le rapport** : une synthèse est ajoutée au début. Le rapport reprend ce qui est enregistré : dates, gravité,
   ce qui s'est passé, étapes faites ou non, qui a fait quoi, et la **conclusion** écrite dans la fiche. Pensez à écrire
   cette conclusion **avant de clôturer** : ensuite, il faut rouvrir l'incident.

Tout cela se fait dans l'interface web (voir [interface.md](./interface.md)).

## Ce qui n'est pas encore là

- La collecte réelle depuis FortiAnalyzer (en attente d'informations sur l'API).
- Un responsable relié à un compte : dans la fiche, c'est encore un simple nom saisi.
- Les notes d'investigation et l'archivage des rapports (un rapport est refait à chaque ouverture).

## Règles encore provisoires

Les statuts, les niveaux de gravité, le fait que tout changement de statut soit permis et le blocage des incidents
clôturés sont des choix temporaires, à valider par l'équipe.
