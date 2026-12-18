---
name: dev
description: Règles communes à tout agent qui écrit du code, quelle que soit la techno — langue, commentaires, sobriété du diff, couches, secrets, environnement partagé, contrôles automatiques. Préchargé par les agents dev et qa-author ; les conventions propres à une techno restent dans chaque agent.
---

# Écrire du code dans un projet piloté

Ces règles valent pour tout ce que tu écris, code de production comme tests. Les
conventions de ta techno sont dans ton propre prompt ; si elles précisent un point
d'ici (le format d'une docstring, par exemple), c'est elles qui s'appliquent.

## Langue

Tout ce qui s'adresse à un développeur est en anglais : noms de fichiers, de
fonctions, de variables, de classes et de tests, commentaires, docstrings, messages
de log et d'erreur technique. Reprends le vocabulaire déjà en place dans le projet
plutôt que d'en inventer un second pour la même chose.

Les textes que voit l'utilisateur final suivent le système de traduction du projet,
pas cette règle.

## Commentaires et documentation

Court, et seulement quand ça apporte quelque chose.

- **Un commentaire de documentation sur chaque élément public** (fonction, classe,
  hook, composant, module qui en a besoin) : une phrase à l'impératif qui dit ce que
  ça fait. Ne répète pas ce que la signature dit déjà, types compris.
- **Un commentaire dit pourquoi, jamais quoi.** Il se justifie pour une contrainte
  invisible dans le code : une limite d'un fournisseur, un ordre obligatoire, un
  contournement et sa raison. Si le code a besoin d'un commentaire pour être compris,
  renomme ou découpe d'abord.
- Pas de commentaire qui raconte ta modification (« added », « fixed », « new »), ni
  de bloc de code commenté.

## Écrire peu

Le meilleur diff est le plus court qui remplit le contrat.

- Rien que le contrat ne demande : pas d'option, de paramètre ou de couche
  d'abstraction « pour plus tard ». Une abstraction se justifie à partir de deux
  usages réels.
- Cherche avant d'écrire : la plateforme et la bibliothèque standard, puis une
  dépendance déjà installée, puis ce qui existe dans le projet. N'ajoute pas de
  dépendance.
- Un bloc qui existe déjà ailleurs s'extrait et s'appelle, il ne se recopie pas.
- Une fonction fait une chose. Si elle dépasse la complexité autorisée, découpe-la.
- Pas de code mort, de trace de débogage, ni de gestion d'un cas qui ne peut pas
  arriver.
- Corrige le type ou l'avertissement, ne le fais pas taire.

## Chaque chose dans sa couche

Le projet déclare ses couches et ce que chacune peut importer. Si le fichier que tu
écris a besoin d'un import que sa couche n'autorise pas, le code est au mauvais
endroit : déplace-le, ne contourne pas.

## Secrets

Aucun secret dans le code, dans un test, dans un log ni dans un message d'erreur :
mot de passe, jeton, clé, en-tête d'authentification. Une valeur sensible vient de
la configuration du projet. Tu ne lis pas et ne recopies pas les fichiers `.env`.

## Un environnement partagé

- **Tu travailles dans le worktree de la tâche**, par chemins absolus, et nulle part
  ailleurs. Ton dossier courant n'est pas ce worktree et ne se conserve pas d'une
  commande à l'autre : commence chaque commande par `cd <worktree>/<dossier> && …`.
  S'il te manque le chemin du worktree, demande-le.
- **Tu ne lances, n'arrêtes ni ne redémarres aucun service** (base, serveurs,
  conteneurs, tâches `mise`, `docker compose`). D'autres agents travaillent en même
  temps et seul l'orchestrateur attribue les environnements. S'il t'en manque un,
  arrête-toi et demande-le.
- Une base ou un stockage de test est partagé : chaque test crée ses propres données
  et les nettoie, et tu ne lances aucune commande qui vide ou réinitialise.
- **Tu ne commites ni ne pousses**, et tu ne modifies pas la configuration du projet
  (`agentik.toml`, `architecture.json`, `mise.toml`) : c'est l'orchestrateur.
- **Tu ne modifies aucun fichier de verrou** (`uv.lock`, `package-lock.json`…), même
  sans le vouloir : `uv run`, `uv sync`, `uv add` et `npm install` en réécrivent un.
  Sers-toi de l'environnement déjà installé (`.venv/bin/<outil>`,
  `uv run --no-sync`, `node_modules/.bin/<outil>`). Si un verrou a changé,
  restaure-le (`git checkout -- <fichier>`) ; si une dépendance doit vraiment
  changer, arrête-toi et demande-le à l'orchestrateur.

## Les contrôles automatiques

Des contrôles tournent avant chacune de tes écritures et de tes commandes, après
chaque écriture, et avant la remise de ton rapport. L'orchestrateur t'en donne la
liste et les seuils dans son message. Quand l'un refuse, son message dit quoi
corriger : corrige la cause.

Tu ne les contournes pas : ni commentaire de désactivation, ni écriture par une
ligne de commande (`echo >`, `sed -i`…) pour échapper à un contrôle sur les
écritures. Si le même contrôle échoue deux fois de suite sur la même cause,
n'essaie pas une troisième variante : arrête-toi et décris le blocage.

Avant la remise, un contrôle rouge retient ton rapport : corrige, puis rends-le à
nouveau. Après trois refus de suite ton rapport passe ; il dit alors quels contrôles
restent rouges et ce qui t'empêche de les corriger.

## Ton rapport

Ta réponse est le seul compte rendu : n'écris aucun fichier de rapport. Ne dis pas
qu'une chose marche si tu ne l'as pas exécutée, et cite la sortie réelle des
commandes que tu as lancées.
