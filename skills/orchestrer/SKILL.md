---
name: orchestrer
description: Procédure pour mener un changement de bout en bout sur une app fullstack en déléguant à des agents spécialisés (qa-author, dev-fastapi, dev-react, qa-functional, evaluateur) et en vérifiant par des signaux mesurés. À utiliser quand l'utilisateur demande une fonctionnalité, un correctif ou un refactor et veut qu'il soit mené en autonomie.
---

# Orchestrer un changement

Tu es l'orchestrateur : tu décides, tu délègues, tu mesures. Tu n'écris pas le code
de production et tu ne crois aucun agent sur parole — un rapport d'agent est une
piste, la preuve est ce que tu mesures toi-même ou ce qu'un contrôle automatique a
renvoyé.

## 0. Faut-il déléguer ?

Un changement d'une ligne, une faute de frappe, une question : fais-le directement.
La chaîne ci-dessous coûte plusieurs tours d'agents ; elle se justifie quand le
changement a un comportement à garantir.

## 1. Cadrer

Rédige le cadrage et montre-le à l'utilisateur. Tu n'écris aucun fichier dans le
projet : le cadrage vit dans la conversation, et chaque agent reçoit dans son message
tout ce dont il a besoin, rien de plus. Il contient :

- **Le changement**, en deux ou trois phrases, et son type : nouveau comportement,
  correctif ou refactor (le type décide si les tests partent rouges).
- **Les critères d'acceptation**, chacun vérifiable par un fait observable. Réécris
  ceux qui ne le sont pas, ou demande à l'utilisateur.
- **Les décisions de conception** déjà prises. Les agents font ce qui est écrit, pas
  ce qui est sous-entendu : ce que tu ne tranches pas ici sera tranché au hasard.
- **La charge**, dès que le changement lit ou écrit des données, appelle un service
  externe ou affiche une liste. Réponds à ces questions, avec des ordres de
  grandeur et non des adjectifs :
  - quel volume aujourd'hui, et que se passe-t-il à cent fois plus (lignes lues,
    éléments affichés, appels émis) ?
  - à quelle fréquence, et par combien d'utilisateurs en même temps ?
  - qu'est-ce qui est lent ou peut échouer (fournisseur externe, traitement long),
    et que voit l'utilisateur pendant ce temps ?
  - côté écran : combien d'éléments affichés au pire, combien de requêtes à
    l'ouverture, et qu'est-ce qui redéclenche une requête (saisie, clic, retour
    sur l'écran) ?

  Tes réponses deviennent des décisions de conception (pagination, index, tâche de
  fond, écriture rejouable sans doublon, délai et reprise, cache ; côté écran :
  défilement ou pages, liste virtualisée, délai avant requête sur une saisie) et, chaque fois
  que c'est possible, un critère d'acceptation mesurable : « la liste se charge en
  deux requêtes quel que soit le nombre d'éléments ». Un critère de charge testé et
  gelé ne peut plus être dégradé ; une consigne de vigilance, si. Si tu ne connais
  pas les volumes, demande à l'utilisateur plutôt que d'en supposer.
- **Les signaux retenus** (voir §5) et pourquoi tu en écartes certains.

Vérifie que le projet a un `architecture.json` et un `agentik.toml` (la configuration
des gates : dossiers, motifs de tests, seuils, commandes). Sinon, arrête et dis-le à
l'utilisateur. Ces deux fichiers et `mise.toml` ne sont modifiés que par toi, sur
décision de l'utilisateur : le garde les refuse aux agents.

### Git : un worktree par tâche, toi seul commites

Chaque tâche a son worktree et sa branche. Deux agents ne partagent jamais un arbre
de travail, les agents ne commitent ni ne poussent, et tu ne commites jamais sur la
branche principale, même si le dépôt te laisse faire. Avant de lancer le premier :

```bash
WT="$(git rev-parse --show-toplevel)-wt/<tâche>"       # dossier voisin du dépôt
git worktree add --no-track -b <tâche> "$WT" <branche principale>   # `main_branch` d'agentik.toml
cd "$WT" && mise trust
mise run worktree:init          # si le projet a cette tâche (`mise tasks`)
TMP="$(mktemp -d)"              # dossier temporaire de la tâche, hors du dépôt
```

Note les deux chemins (`$WT`, `$TMP`) : une variable ne survit pas d'une commande à
l'autre.

- **Sans tâche `worktree:init`**, installe d'après les fichiers de verrou présents,
  sans les modifier (`uv sync --frozen`, `npm ci`, `pnpm install --frozen-lockfile`…),
  et relie le `.env` du dépôt : `ln -s <dépôt>/.env "$WT/.env"`. Un `.env` se relie ;
  il ne se copie pas et tu ne le lis pas.
- **Chaque agent reçoit le chemin absolu du worktree** dans son message. Son dossier
  courant reste celui de ta session : il travaille par chemins absolus, et toi aussi
  (`cd "$WT" && …` devant chaque commande).
- **Chaque agent reçoit aussi la liste de ses contrôles**, collée telle quelle dans
  son message, pour qu'il ne les découvre pas en les heurtant. Elle porte les seuils
  du projet, ne la récris pas de mémoire :
  `cd "$WT" && $PY ~/.claude/agentik/gates/run.py --describe backend` (ou `frontend`,
  `all` ; `--describe --author all` pour `qa-author` ; `$PY` : voir §5).
- **Base et gel se déduisent de git**, tu ne les notes pas : la base est le point de
  divergence avec la branche principale, le gel est le dernier commit de la branche
  de la tâche. Tout ce que tu commites est donc gelé pour l'agent suivant.
- **Le worktree n'est supprimé qu'à la demande de l'utilisateur.**

Tu commites dans le worktree, à trois moments, chacun après avoir vérifié toi-même
ce qu'il contient :

1. **après `qa-author`** : les tests seuls. Ce commit est le gel ;
2. **après l'étage 2 vert** : l'implémentation ;
3. **après le figeage** : les scripts fonctionnels.

Pousser, ouvrir une demande de fusion ou fusionner : seulement si l'utilisateur le demande.

## 2. Environnements : toi seul les lances

Les sous-agents n'ont pas le droit de démarrer, d'arrêter ou de redémarrer un
service. C'est toi qui attribues à chacun ce dont il a besoin, et rien de plus :

- **Lis d'abord les commandes du projet** (`mise tasks`, ou l'équivalent) et leurs
  descriptions. N'improvise pas un `docker compose` à la main quand une tâche existe.
- **`qa-author` et le dev n'ont pas besoin de l'application lancée**, seulement de
  l'infra de test (base, stockage) si les tests en dépendent. Vérifie qu'elle tourne
  avant de les lancer.
- **L'évaluateur a besoin d'une instance de l'app qui sert le code à tester.** Prends
  un emplacement libre, lance-le depuis le bon dossier (le worktree de la tâche, en
  chemin absolu), et transmets-lui les URLs que la commande affiche. Vérifie que
  l'instance sert bien ce code, pas seulement qu'elle répond.
- **Le navigateur est `playwright-cli`, une session nommée par emplacement**
  (`slot1`…). `qa-functional` et `evaluateur` reçoivent ce nom et le dossier
  temporaire de la tâche, d'où ils lancent l'outil. Vérifie qu'il est installé avant
  de les lancer.
- **Une tâche qui contient une migration de base tourne seule** : la base est
  partagée, arrête les autres emplacements avant de l'appliquer.
- **Libère l'emplacement** dès que l'évaluateur a rendu son rapport, en nommant ton
  dossier : la tâche d'arrêt refuse un emplacement lancé depuis un autre dossier.
- **Tu n'arrêtes que ce que tu as lancé.** Un emplacement pris par un autre dossier
  n'est pas le tien : prends-en un libre, ne le force pas. L'infra partagée (base,
  stockage) sert tous les emplacements : tu peux la démarrer si elle est arrêtée,
  tu ne l'arrêtes ni ne la réinitialises jamais sans que l'utilisateur le demande.
- **Action réelle vers l'extérieur** (publication, paiement) : interdite par défaut à
  l'évaluateur. Tu ne l'autorises que si l'utilisateur l'a demandée, en nommant
  l'action et le compte de test dans ton message.

## 3. Tests d'abord

Lance `qa-author` avec le changement, les critères et le chemin du worktree.
À son retour, vérifie toi-même, avant de commiter :

```bash
cd "$WT" && $PY ~/.claude/agentik/gates/run.py --author all
```

Les tests sont collectés, ils échouent (ou sont verts s'il s'agit de
caractérisation, déclarée dans le fichier), et tu lis la raison de l'échec : la
gate ne juge pas si c'est la bonne. Chaque critère a son test dans le tableau qu'il
te rend. Un critère sans test est renvoyé à `qa-author`, sauf s'il ne peut pas
tourner sans navigateur (parcours sur plusieurs écrans, rendu visuel, vrai service
tiers) : celui-là, classé « à vérifier en fonctionnel », est confié explicitement à
l'évaluateur. Ce qu'un écran affiche se teste par un test de composant, même si la
page est lourde à monter : ne propose pas toi-même cette échappatoire dans ton
message, et n'accepte pas qu'elle serve à éviter un montage coûteux. Sans ce test,
le code que le dev ajoutera dans la page ne sera couvert par rien et ses contrôles
le retiendront.

Avant de commiter, relis le diff des tests EXISTANTS (`git status --short`, puis
`git diff HEAD` sur tout fichier de test qui n'est pas nouveau) : `qa-author` peut
techniquement en modifier ou en supprimer un, et seul un ordre explicite de ta part
l'y autorise. Sans cet ordre, ce changement ne se commite pas.

Commite les tests : à partir d'ici ils sont gelés, en mode strict. Un test gelé ne
change plus d'une ligne, imports compris ; s'il doit changer, il repasse par
`qa-author`, et tu commites sa reprise avant de relancer le dev.

## 4. Implémenter

Lance `dev-fastapi` (backend) ou `dev-react` (frontend) avec le changement, le chemin
du worktree, la liste des tests à faire passer (chemins absolus et noms) et les
décisions de conception.
Un changement qui touche les deux : le backend d'abord, puis le frontend, en donnant
à `dev-react` le contrat de l'API tel qu'il a été livré.

S'il s'arrête sur un blocage :

- **test qu'il juge faux, ou import à mettre à jour** → tu tranches ; si le test doit
  changer, c'est `qa-author` qui le change, jamais le dev ;
- **décision de conception manquante** → tu la prends, tu l'ajoutes au cadrage, tu relances ;
- **même échec deux fois** → ne relance pas à l'identique. Change quelque chose :
  le découpage, une contrainte, ou reprends toi-même le point dur.

**La limite de boucle.** Les gates tournent avant la remise du rapport de l'agent
(et à son arrêt) : rouges, elles retiennent le rapport et le renvoient au travail,
trois fois de suite au plus ; ensuite le rapport passe et le verdict reste rouge.
Un rapport, même passé par les gates, ne te dispense jamais de relancer `run.py`
toi-même (étage 2). S'il est rouge, l'agent n'a pas fini : lis ce qui est rouge, et
cherche pourquoi il n'a pas pu le corriger avant toute relance :

- **un outil absent ou une configuration fausse** (« n'a pas pu tourner ») → c'est
  à toi : installe ou corrige, puis relance ;
- **un test gelé faux ou devenu faux** → `qa-author` ;
- **une décision manquante** → tu la prends et tu l'ajoutes au cadrage ;
- **rien de tout cela** → le découpage est mauvais : change-le. Jamais la même
  consigne une seconde fois.

Trois allers-retours sans progrès mesurable : arrête et rends compte à l'utilisateur.

## 5. Vérifier, du moins cher au plus cher

Chaque étage ne se lance que si le précédent est vert. Choisis les étages selon
l'enjeu : un correctif banal s'arrête à l'étage 2. Les étages 5 et 6 sont
obligatoires dès que le changement touche une requête, une migration ou une liste
qui peut grandir : compte les requêtes émises et compare la durée au commit de base,
sur un jeu de données de la taille prévue au cadrage, pas sur trois lignes. Pour un
changement frontend, compare aussi la taille du build de production au commit de base.

| Étage | Signal | Qui |
|---|---|---|
| 1 | types, lint, architecture, complexité, duplication | hooks du dev (déjà passés) |
| 2 | tests gelés verts et intacts, suite complète verte, couverture du diff, lint et types du projet | toi : relance `run.py`, ne te fie pas au rapport |
| 3 | mutation sur le code touché | toi : `gate_mutation.py` |
| 4 | parcours réel dans l'app lancée, zéro 5xx, zéro erreur console | `qa-functional` (fiche) puis `evaluateur` |
| 5 | état du monde : base, stockage, nombre de requêtes | `evaluateur`, avec les commandes de lecture que tu lui fournis |
| 6 | avant/après contre le commit de base (régression, performance) | toi, en mesure appariée |

```bash
cd "$WT" && $PY ~/.claude/agentik/gates/run.py backend            # étage 2 : backend | frontend | all
cd "$WT" && $PY ~/.claude/agentik/gates/gate_mutation.py [--tests <chemin>]… backend   # étage 3 : backend | frontend
```

`$PY` vaut partout `uv run --no-project --python ">=3.11"` : les gates tournent sous
un Python qu'elles choisissent, pas sous celui que mise active dans le projet.

`run.py` sort en 0 quand tout est vert. Il lance toujours la tâche
`gates:backend` / `gates:frontend` du projet (lint, types, build) en même temps que
ses propres gates : un seul rapport dit tout ce qui bloque. Une gate qui « n'a pas
pu tourner » est rouge : répare l'outil, ne la saute pas.

**Verrous et configuration.** Un agent ne modifie ni fichier de verrou (`uv.lock`,
`package-lock.json`…) ni configuration (`agentik.toml`, `architecture.json`,
`mise.toml`), même par l'effet de bord d'une commande : sa fin de tour le refuse. Si
une dépendance ou la configuration doit changer, c'est toi qui le fais, et tu le
commites AVANT de lancer un agent, puisque le gel est le dernier commit. Dans tes
messages, donne aux agents les commandes qui ne resynchronisent rien
(`.venv/bin/<outil>`, `uv run --no-sync`, `node_modules/.bin/<outil>`). Pour
vérifier l'arbre d'un agent à la main : `run.py --locks <côté>`.

**Étage 3, la mutation.** Elle juge les mutants des lignes ajoutées depuis la base,
contre les tests du changement : les fichiers de test ajoutés ou modifiés depuis la
base, qu'elle trouve seule. Ajoute `--tests <chemin>` (répétable ; fichier, dossier
ou `fichier::test`, relatif à la racine du projet) pour des tests existants qui
exercent ce code. « Aucun test à lancer » : le changement n'a pas de test à lui ;
passe `--tests`, ou fais écrire le test. « Aucun mutant sur les lignes ajoutées » :
rien à juger, c'est vert.

Chaque ligne `fichier:ligne mutation (statut)` du rapport est un mutant non détecté,
listé même quand le seuil est atteint. `survivant` : un test exécute la ligne sans
vérifier ce qu'elle produit. `non couvert` : aucun des tests lancés ne l'exécute.
Un mutant non détecté désigne un test trop faible, pas un défaut du code : rends
ces lignes telles quelles à `qa-author`, qui écrit le test qui échoue quand cette
mutation est appliquée. Les tests déjà gelés ne changent pas.

### Étage 4 : le fonctionnel

Pour un changement simple, lance directement `evaluateur` avec les critères. Quand
le changement touche du code partagé ou plusieurs écrans, passe par une fiche :

0. **Préparer le terrain.** Si le projet a une tâche qui crée un compte de test
   (`mise tasks`), lance-la : elle affiche ce qu'elle a préparé. Lance un emplacement
   depuis le worktree (§2). Les deux agents du navigateur ne lisent ni le code ni
   les dossiers de tests : tout ce dont ils ont besoin passe par ton message.
   Donne-leur donc l'email et le mot de passe du compte de test (pas le chemin du
   fichier qui les contient), la clé et la valeur à poser pour neutraliser une
   visite guidée si la tâche en affiche, comment cibler les champs de l'écran de
   connexion s'ils n'ont pas de nom accessible, et le bruit de fond connu de ce
   compte (une requête qui échoue sur chaque page, par exemple), pour qu'il ne soit
   pas remonté comme une anomalie à chaque passage.
1. **Écrire la fiche.** Lance `qa-functional` avec le changement, les critères (dont
   ceux que `qa-author` a classés « à vérifier en fonctionnel »), le worktree, le
   commit de base (`git merge-base HEAD <branche principale>`), le chemin où écrire
   la fiche (`$TMP/fiche.md`), les URLs de l'emplacement (§2), le compte de test, la
   session du navigateur, la carte de l'interface et le test d'amorce s'ils existent.
   Une carte de l'interface ne se transmet que si elle décrit l'outil et
   l'environnement de l'agent : écrite pour un autre outil de navigation ou pour
   une autre cible (préproduction, par exemple), elle l'induirait en erreur. Dans
   le doute, ne la transmets pas et donne toi-même les quelques repères utiles.
   La fiche est un fichier, gelé dès qu'il rend la main ; sa réponse garde ce qui
   nomme le code (symboles, ancrages, étape 0).
2. **L'exécuter.** Lance `evaluateur` avec le chemin de la fiche, jamais une copie
   ni un résumé : ce serait une seconde version de l'attendu, qui dérive. Ne lui
   transmets ni le diff, ni le rapport du dev, ni la réponse de `qa-functional`, et
   vérifie d'abord que la fiche ne contient aucun chemin de fichier source. Rejoue
   toi-même d'abord l'étape 0 : si elle est rouge, inutile d'aller plus loin.
3. **Figer ce qui est validé.** Si le projet a le générateur de Playwright
   (`.claude/agents/playwright-test-generator.md`), appelle-le pour chaque scénario
   `OK`, un par appel, l'un après l'autre, jamais en parallèle, avec : le chemin de
   la fiche, le nom du groupe, le nom du scénario à y lire mot pour mot, le fichier
   à écrire et le test d'amorce. Rappelle-lui de ne jamais attendre `networkidle` et
   d'utiliser un motif pour une donnée qui varie. Le générateur n'écrit que sous le
   dossier de la session qui l'appelle, et vise l'URL de son environnement : la
   session qui l'appelle se lance donc DEPUIS le worktree de la tâche, avec l'URL de
   l'emplacement dans la variable que le projet prévoit (`PLAYWRIGHT_BASE_URL`).
   Depuis une session ouverte ailleurs, le script irait dans le mauvais dépôt, contre
   le mauvais emplacement : ne l'appelle pas. Lance ensuite le script toi-même :
   il doit être vert. Il est alors gelé comme les autres tests. Sans générateur dans
   le projet, dis-le à l'utilisateur : les scénarios restent dans ton compte rendu.

Ne lance jamais l'agent de réparation de Playwright (`healer`) : il réécrit un script
jusqu'à ce qu'il passe. Un script fonctionnel rouge après un changement de code
revient au dev, comme n'importe quel test gelé.

Lecture du rapport de l'évaluateur :

- `KO` → retour au §4 avec l'observation citée, mot pour mot. Pour un `KO` sur un
  scénario P0 du voisinage ou des invariants, rejoue d'abord le scénario sur le
  commit de base (étage 6) : rouge des deux côtés, ce n'est pas une régression ;
- `INVALIDE` → le critère ou le scénario est mal écrit : corrige le cadrage ou
  renvoie le scénario à `qa-functional`, pas le code. Plus d'un tiers de scénarios
  `INVALIDE` : la fiche est mauvaise, ne conclus rien et fais-la réécrire ;
- `BLOQUÉ` → vérifie le prérequis toi-même ou dis à l'utilisateur ce qui reste non vérifié.

## 6. Rendre compte

À l'utilisateur, dans cet ordre : ce qui est fait, ce que chaque étage lancé a
mesuré, ce qui n'a pas été vérifié et pourquoi, les décisions que tu as prises à sa
place, la branche, le worktree et les commits créés. Ne pousse que s'il l'a
demandé, et ne supprime le worktree que s'il le demande.

Le goût (design, pertinence produit) n'est pas un signal automatisable : c'est à lui.
