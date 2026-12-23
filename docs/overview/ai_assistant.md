# L'assistant IA, en bref

## À quoi ça sert

L'onglet **Assistant IA** (menu Espace de travail) permet de poser une question en français sur les données de
l'application, par exemple :

- « Combien d'échecs de connexion VPN depuis 41.204.78.46 hier, et sur quels comptes ? »
- « Quels incidents critiques sont encore ouverts ? »
- « Y a-t-il un playbook pour une attaque par force brute ? Résume ses étapes. »

Claude cherche lui-même dans les logs, les alertes, les incidents et les playbooks, puis répond. La réponse
s'écrit à l'écran au fur et à mesure, et l'on voit les recherches qu'il lance (« Recherche de logs : IP … »).

## Se repérer dans l'écran

L'écran ressemble à une messagerie comme ChatGPT : la discussion occupe toute la page, vos questions s'affichent
à droite, les réponses de Claude en dessous, et la zone de saisie reste en bas (Entrée pour envoyer).

Dans le menu de gauche, un clic sur **Assistant IA** déroule deux boutons :

- **Nouvelle conversation** : repartir d'une page vide.
- **Historique** : ouvre une petite fenêtre avec vos conversations ; un clic en rouvre une. « Tout voir » mène à la
  page complète.

Les limites d'usage (questions par heure, jetons par jour pour l'équipe) ne sont pas affichées à l'écran ; si l'une
est atteinte, l'assistant l'indique clairement au moment d'envoyer la question.

## Ce que l'on peut croire, et ce qu'il faut vérifier

- Chaque log cité apparaît comme un petit bouton **log xxxxxxxx** : un clic ouvre le log d'origine sur le côté.
- Sous la réponse, l'application indique combien de logs cités ont été **vérifiés** (réellement lus par Claude).
  Une référence en **orange** n'a jamais été lue : ne pas s'y fier sans contrôle.
- Une procédure de réponse vient toujours d'un playbook de l'application, avec sa source. Claude n'en invente pas.

## Ce que l'assistant ne peut pas faire

Il ne peut **rien modifier** : ni log, ni incident, ni réglage. Il ne peut ni lancer de commande, ni aller sur
internet. Il lit la base avec un compte en lecture seule, limité aux logs, incidents et playbooks.

## Plusieurs analystes

Chaque analyste se connecte avec son propre compte (voir [user_accounts.md](./user_accounts.md)) et ne voit que ses
propres conversations, quel que soit le navigateur utilisé. Les conversations créées avant l'arrivée des comptes
(rattachées à un navigateur) ne sont plus affichées. Vos questions apparaissent dans une bulle verte, les réponses
de Claude dans une carte gris-vert clair.

## Comment ça marche, en coulisses

1. Votre question est enregistrée dans la base de données de l'application.
2. La base envoie aussitôt un **signal** : le service IA le reçoit et confie la question à **Claude Code**.
3. Claude Code fait ses recherches (en lecture seule) et écrit sa réponse morceau par morceau dans la base ;
   chaque morceau envoie un signal, et votre écran l'affiche tout de suite.
4. Quand Claude Code a fini, un dernier signal part et la réponse complète s'affiche.

Claude Code tourne dans une « boîte » fermée sur le serveur : il n'a accès ni aux fichiers du PC, ni à un terminal,
ni à internet en dehors du service Claude. Ses seules actions possibles sont les recherches de l'application.

## La consommation

Claude Code utilise **l'abonnement Claude de l'administrateur**, il n'y a aucune clé API ni facture à l'usage.
Toutes les questions de tous les postes consomment le même quota d'abonnement : si la limite est atteinte,
l'assistant le dit et il faut attendre sa remise à zéro. Des limites protègent ce quota : nombre de questions par
heure et par poste, et volume par jour pour toute l'équipe (le haut de l'onglet affiche ce qui reste).

## Mise en route (administrateur)

1. Sur un poste où Claude Code est installé, lancer `claude setup-token` et se connecter avec le compte Claude.
   La commande affiche un jeton longue durée.
2. Le coller dans le fichier `.env` : `CLAUDE_CODE_OAUTH_TOKEN=...` (ne jamais le partager ni le commiter).
3. Lancer `sh start-dev.sh` (ou `sh start-prod.sh` en production), ou seulement `docker compose up -d ia_worker`.
4. En haut de l'onglet, le voyant passe au vert : « Assistant prêt (Claude Code, …) ».

En développement sous Windows, on peut à la place utiliser sa propre session Claude Code : un petit script la recopie
vers l'assistant chaque fois qu'elle expire, sans rien faire à la main (voir `dev_tools/claude_token_sync/README.md`).
Ce raccourci se retire facilement et ne sert jamais en production.

## Vérifier que Claude répond (administrateur)

**Paramètres > Accès à Claude** propose trois boutons :

- **Lancer le test** : envoie une petite question à Claude et affiche sa réponse, ou la cause de l'échec.
- **Message personnalisé** : le même test, avec le texte de votre choix.
- **Synchroniser la clé** : recopie la clé tout de suite, sans attendre la copie automatique. La page affiche jusqu'à quand
  la clé est valable. Le bouton est grisé quand le serveur utilise une clé fixe, comme en production.

Bon à savoir : les extraits de logs lus par Claude (adresses IP, noms d'utilisateurs) sont envoyés au service Claude
d'Anthropic pour produire la réponse.

## Retrouver un log précis

Vous pouvez coller dans votre question l'identifiant d'un log tel qu'il apparaît sous chaque alerte (de la forme
`6dae346e-8dbe-…`) : l'assistant lit directement ce log, puis l'explique et regarde son contexte. Si l'assistant ne peut
pas répondre (abonnement, panne), il l'affiche simplement ; le détail technique est réservé à l'administrateur.
