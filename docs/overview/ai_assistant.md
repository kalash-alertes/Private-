# L'assistant IA, en bref

## À quoi ça sert

L'onglet **Assistant IA** (menu Investigation) permet de poser une question en français sur les données de
l'application, par exemple :

- « Combien d'échecs de connexion VPN depuis 41.204.78.46 hier, et sur quels comptes ? »
- « Quels incidents critiques sont encore ouverts ? »
- « Y a-t-il un playbook pour une attaque par force brute ? Résume ses étapes. »

Claude cherche lui-même dans les logs, les alertes, les incidents et les playbooks, puis répond. La réponse
s'écrit à l'écran au fur et à mesure, et l'on voit les recherches qu'il lance (« Recherche de logs : IP … »).

## Ce que l'on peut croire, et ce qu'il faut vérifier

- Chaque log cité apparaît comme un petit bouton **log xxxxxxxx** : un clic ouvre le log d'origine sur le côté.
- Sous la réponse, l'application indique combien de logs cités ont été **vérifiés** (réellement lus par Claude).
  Une référence en **orange** n'a jamais été lue : ne pas s'y fier sans contrôle.
- Une procédure de réponse vient toujours d'un playbook de l'application, avec sa source. Claude n'en invente pas.

## Ce que l'assistant ne peut pas faire

Il ne peut **rien modifier** : ni log, ni incident, ni réglage. Il ne peut ni lancer de commande, ni aller sur
internet. Il lit la base avec un compte en lecture seule, limité aux logs, incidents et playbooks.

## Plusieurs analystes

Tout le monde peut l'utiliser depuis son navigateur. Chaque navigateur ne voit que ses propres conversations.
Ce n'est pas un mot de passe : tant que l'application n'a pas de comptes, ne l'ouvrir qu'au réseau de l'équipe.

## Le coût

Toutes les questions sont facturées sur **une seule clé API Anthropic**, celle de l'administrateur. Des limites
évitent les mauvaises surprises : nombre de questions par heure et par poste, budget de jetons par jour pour toute
l'équipe (le haut de l'onglet affiche ce qui reste). Ordre de grandeur : quelques centimes par question.

## Mise en route (administrateur)

1. Créer une clé sur console.anthropic.com (API keys) et fixer une limite de dépense mensuelle.
2. La copier dans le fichier `.env` : `ANTHROPIC_API_KEY=...`
3. Lancer `sh start-dev.sh` (ou `sh start-prod.sh` en production) : le script prépare le reste.
4. En haut de l'onglet, le voyant passe au vert : « Assistant prêt ».

Bon à savoir : les extraits de logs lus par Claude (adresses IP, noms d'utilisateurs) sont envoyés à Anthropic
pour produire la réponse. Ils y sont conservés 30 jours et ne servent pas à entraîner les modèles.
