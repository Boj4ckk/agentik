# Gates : le contrat avec un projet

Ce qu'un projet fournit pour être piloté par les agents d'agentik, ce qu'agentik
apporte, et comment lancer les gates à la main. Le détail de chaque gate est dans
l'en-tête de son fichier.

## 1. La configuration : `agentik.toml`

Un fichier `agentik.toml` à la racine du projet, lu par `config.py` avec `tomllib`,
sans mise. Il est validé en entier : une clé inconnue ou d'un mauvais type fait
échouer la gate en nommant la clé. Exemple complet (seules `dir`, `tests` et
`main_branch` sont requises ; les autres valeurs montrées sont les défauts ou des
exemples) :

```toml
# Les clés du premier niveau se placent avant la première table.
main_branch = "main"          # requis (sinon --base) : la base est son point de divergence avec HEAD
architecture = "architecture.json"   # défaut : architecture.json, puis architecture/architecture.json
max_blocks = 3                # refus consécutifs des gates de fin de tour, les deux hooks ensemble
test_timeout = 1800           # s, pour une suite de tests
lock_files = ["uv.lock", "package-lock.json"]   # verrous qu'un agent ne modifie pas ; REMPLACE la
                              #   liste par défaut (uv, poetry, pdm, pipenv, npm, pnpm, yarn, bun, cargo…)

[roles]                       # agent = rôle (dev, qa, func, eval) ; défaut : les cinq agents d'agentik
mon-agent-python = "dev"

[backend]                     # la table active la voie ; [frontend] a les mêmes clés
dir = "backend"               # requis : dossier de la voie, relatif à la racine
src = "src"                   # sources, relatif à dir
tests = ["backend/tests/**"]  # requis : motifs glob des fichiers de test, relatifs à la racine

[frontend]
dir = "frontend"
tests = ["frontend/src/**/*.test.*", "frontend/src/test/**"]

[css]                         # sans token_files, la gate CSS est inactive
token_files = ["frontend/src/tokens.css"]         # fichiers qui DÉFINISSENT les variables
prefixes = { space = "--space-", z = "--z-" }     # familles : space, z, radius, size, color, transition

[secrets]                     # exceptions du détecteur de secrets : des valeurs PUBLIQUES seulement
allow = ["cle-de-demonstration-publique"]
allow_jwt_issuers = ["supabase-demo"]

[thresholds]
complexity = 10               # complexité cyclomatique d'une fonction nouvelle
crap = 30                     # risque d'une fonction nouvelle
coverage = 70                 # % des lignes ajoutées, par fichier
duplication = 0               # blocs dupliqués nouveaux tolérés
mutation = 50                 # % de mutants des lignes ajoutées détectés (étage 3, §6)

[mutation]                    # tout est facultatif
tests = "tests/unit"          # backend : REPLI quand le changement n'a aucun test (relatif au backend)
also_copy = ["fonts"]         # backend : dossiers de données que les tests lisent
timeout = 1800                # s

[commands]                    # jokers : {dir} voie (absolu), {src} sources, {out} sortie, {file} fichier visé
backend_test = "uv run --no-sync pytest --cov={src} --cov-report=json:{out}/coverage.json"
frontend_test = "{dir}/node_modules/.bin/vitest run --coverage --coverage.reporter=lcov --coverage.reportsDirectory={out}"
backend_testfile = "uv run --no-sync pytest -q -p no:cacheprovider --junitxml={out}/report.xml {file}"
frontend_testfile = "{dir}/node_modules/.bin/vitest run --reporter=json --outputFile={out}/report.json {file}"
ruff = "uv run --no-sync ruff check --no-fix --quiet {file}"      # après écriture, Python
basedpyright = "uv run --no-sync basedpyright {file}"             # après écriture, Python
eslint = "{dir}/node_modules/.bin/eslint {file}"                  # après écriture, TypeScript
# radon, jscpd, mutmut, stryker : outils de mesure, défauts au §3
```

Les commandes se lancent depuis le dossier de la voie.

**Surcharge ponctuelle.** Chaque clé garde sa variable d'environnement `AGENTIK_*`,
prioritaire sur le fichier, pour un essai ou pour les tests des gates ; ce n'est pas
la configuration d'un projet. Une liste s'y écrit séparée par des virgules, une table
`clé=valeur,…`.

| Clé d'`agentik.toml` | Variable de surcharge |
|---|---|
| `main_branch`, `architecture`, `max_blocks`, `test_timeout`, `lock_files` | `AGENTIK_MAIN_BRANCH`, `AGENTIK_ARCHITECTURE`, `AGENTIK_MAX_BLOCKS`, `AGENTIK_TEST_TIMEOUT`, `AGENTIK_LOCK_FILES` |
| `[roles]` | `AGENTIK_ROLES` |
| `backend.dir` / `.src` / `.tests` | `AGENTIK_BACKEND_DIR` / `_SRC` / `_TESTS` |
| `frontend.dir` / `.src` / `.tests` | `AGENTIK_FRONTEND_DIR` / `_SRC` / `_TESTS` |
| `css.token_files`, `css.prefixes` | `AGENTIK_CSS_TOKEN_FILES`, `AGENTIK_CSS_PREFIXES` |
| `secrets.allow`, `secrets.allow_jwt_issuers` | `AGENTIK_SECRET_ALLOW`, `AGENTIK_SECRET_ALLOW_JWT_ISS` |
| `thresholds.complexity` / `.crap` / `.coverage` / `.duplication` / `.mutation` | `AGENTIK_SEUIL_COMPLEXITE` / `_CRAP` / `_COUVERTURE` / `_DUPLICATION` / `_MUTATION` |
| `mutation.tests` / `.also_copy` / `.timeout` | `AGENTIK_MUTATION_TESTS` / `_ALSO_COPY` / `_TIMEOUT` |
| `commands.<nom>` | `AGENTIK_<NOM>_CMD` (`commands.backend_test` → `AGENTIK_BACKEND_TEST_CMD`) |
| aucune : par invocation, environnement seulement | `AGENTIK_ROOT`, `AGENTIK_BASE`, `AGENTIK_FREEZE`, `AGENTIK_TMPDIR`. N'exporte pas `AGENTIK_ROOT` dans la session Claude Code. |

**Plus rien dans `mise.toml`.** Les gates ne lisent plus sa section `[env]` (elle
injectait ces valeurs dans toutes les commandes lancées par mise). Un `mise.toml` qui
porte encore des `AGENTIK_*` sans `agentik.toml` à côté fait échouer les gates avec un
message qui demande de migrer. `mise.toml` ne garde que les tâches (§2).

**Qui la modifie.** L'orchestrateur ou un humain. Le garde refuse à tout sous-agent
d'écrire `agentik.toml`, `architecture.json` (ou le fichier nommé par `architecture`)
et `mise.toml` : il pourrait y baisser un seuil, autoriser une couche ou affaiblir une
tâche.

**Fichiers protégés en fin de tour.** Le garde ne voit que les outils d'écriture : une
commande passe sous lui (`uv run` réécrit un `uv.lock` périmé, `npm install` un
`package-lock.json`, `sed -i` n'importe quoi). `gate_lock.py`, dans le plan de fin de
tour des agents qui écrivent (dev et auteur de tests), refuse donc toute modification
depuis le gel d'un fichier de verrou (`lock_files`, ou la liste par défaut : `uv.lock`,
`poetry.lock`, `pdm.lock`, `Pipfile.lock`, `package-lock.json`, `npm-shrinkwrap.json`,
`pnpm-lock.yaml`, `yarn.lock`, `bun.lock(b)`, `Cargo.lock`, `Gemfile.lock`,
`composer.lock`, `go.sum`) et de ces fichiers de configuration. Son message dit quoi
faire : restaurer (`git checkout <gel> -- <fichier>`), utiliser l'environnement déjà
installé au lieu d'une commande qui resynchronise, ou s'arrêter et demander à
l'orchestrateur. Elle tourne en mode hook seulement : lancé à la main, `run.py` mesure
un arbre qui contient aussi les modifications de l'orchestrateur, qui a le droit de
changer une dépendance. `run.py --locks` l'ajoute à la main (vérifier l'arbre d'un
agent), `--no-locks` la retire d'un hook. L'orchestrateur commite ses propres
changements de verrou ou de configuration AVANT de lancer un agent : le gel est `HEAD`.

## 2. Ce que le projet fournit

- **`architecture.json`** : couches et imports permis par côté (format : en-tête de
  `layers.py`). Sans lui, un dev ne peut écrire aucun fichier de code.
- **Tâches mise, toutes facultatives** :
  - `gates:backend`, `gates:frontend` — lint, types et build du projet entier.
    `run.py` les lance toujours, en même temps que ses propres gates : un seul
    rapport dit tout ce qui bloque. Une tâche absente est ignorée, une tâche en
    échec bloque avec sa sortie. Elle doit donc supporter de tourner pendant la
    suite de tests de la même voie ;
  - `worktree:init` — prépare un worktree neuf (dépendances, lien vers `.env`).
    Sans elle, l'orchestrateur installe d'après les fichiers de verrou.
- **Outils installés dans le projet**, aux versions de ses fichiers de verrou :
  backend `pytest`, `pytest-cov`, `ruff`, `basedpyright` (lancés par `uv run
  --no-sync`) ; frontend `vitest` et son fournisseur de couverture, `eslint`,
  `typescript-eslint`, et `@stryker-mutator/core` + son lanceur vitest pour la mutation
  (option `testFiles` : vérifiée sur la 10.0.0).
- **Sur la machine** : `git`, `uv` (il fournit aux gates un Python ≥ 3.11, voir §4),
  `node` + `npx`, `mise` (pour les tâches), et `playwright-cli` (`npm i -g @playwright/cli` ; syntaxe
  vérifiée sur la 0.1.27) pour `qa-functional` et `evaluateur`.

## 3. Ce qu'agentik fournit

Les scripts de ce dossier (bibliothèque standard seule) et trois outils lancés hors
du projet, à version fixée :

| Outil | Version | Commande par défaut |
|---|---|---|
| radon | 6.0.1 | `uvx --from radon==6.0.1 radon` |
| mutmut | 3.10.0 | `uv run --no-sync --project {dir} --with mutmut==3.10.0 python -m mutmut` |
| jscpd | 5.2.0 | celui du frontend s'il y est installé, sinon `npx --yes jscpd@5.2.0` |

## 4. Les hooks

Déclarés dans l'en-tête de chaque agent (`agents/*.md`), ils appellent
`uv run --no-project --python ">=3.11" "$HOME/.claude/agentik/gates/<script>"` :
Python ≥ 3.11 est le minimum (`tomllib`), et ni le `python3` du PATH ni celui que
mise active dans le projet ne décident de la version. Suite testée sous 3.11, 3.12
et 3.15.

| Moment | Script | Agents |
|---|---|---|
| avant écriture, lecture ou commande | `guard.py --role dev\|qa\|func\|eval` (code 2 = refus) ; il protège aussi la configuration (§1) | tous |
| après écriture | `lint.py` (`--no-types` pour `qa-author`) | `dev-*`, `qa-author` |
| avant la remise du rapport (`PreToolUse` filtré sur `SubagentHandback`) | `run.py --hook backend\|frontend` ; `run.py --hook --author all` (les deux plans portent `gate_lock.py`) | `dev-*` ; `qa-author` |
| à l'arrêt (`Stop`, devenu `SubagentStop`) | la même commande | `dev-*` ; `qa-author` |

La racine jugée est le dépôt git du fichier écrit (le worktree de la tâche), pas le
dossier courant de la session : le garde la note à chaque écriture acceptée. Un
sous-agent pour qui rien n'est noté n'a rien écrit par ses outils d'écriture (il
s'arrête tôt pour poser une question ou signaler un blocage) : les hooks de fin de
tour ne mesurent rien et le laissent passer, sans compter de refus. Le repli sur le
dossier courant ne vaut que pour la session principale et pour `run.py` lancé à la
main. Angle mort assumé : un sous-agent qui n'écrirait que par des commandes shell
n'est pas jugé par ces hooks ; l'orchestrateur relance `run.py` lui-même.

**Deux hooks, un plan.** Un sous-agent en arrière-plan rend son rapport par l'outil
`SubagentHandback` puis s'arrête : un refus à l'arrêt arriverait après le rapport.
Les gates tournent donc d'abord devant cet appel, et `run.py --hook` répond dans le
protocole de l'événement reçu (`hook_event_name`) :

| Événement | Rouge | Vert |
|---|---|---|
| `PreToolUse` | code 2, message sur stderr : le rapport est retenu, l'agent lit le message | code 0, aucune sortie |
| `Stop` / `SubagentStop` | code 0, `{"decision": "block", "reason": …}` sur stdout | code 0, aucune sortie |

Le hook d'arrêt reste : il sert à l'agent qui s'arrête sans avoir remis de rapport,
ou qui tourne au premier plan.

**Une limite de refus, commune aux deux.** Le compteur est par agent (session +
agent) : `max_blocks` refus consécutifs en tout, puis le hook laisse passer et
le verdict reste rouge. Rien ne peut accompagner un rapport qu'on laisse passer (ce
qu'un hook `PreToolUse` ajoute arrive avec le résultat de l'outil, et l'agent est clos
dès cet appel) : c'est le dernier refus qui demande à l'agent d'écrire dans son
rapport ce qui reste rouge. Claude Code ne redemande un rapport que trois fois, puis
clôt l'agent sans rapport : devant la remise, la limite est donc 3 au plus. Une fois
levée, elle le reste tant que l'arbre ne change pas (l'arrêt qui suit ne relance rien).

**Rien n'est relancé quand rien n'a changé.** `cache.py` calcule une empreinte de
l'état mesuré : racine, plan, base, gel, `HEAD`, sortie de `git status` et contenu de
chaque fichier modifié ou non suivi, configuration effective et contenu
d'`agentik.toml`, code des gates. Si elle
est celle d'une exécution VERTE du même agent datant de moins de 15 minutes, le hook
répond vert sans rien lancer. Un rouge ou une erreur ne sont jamais mémorisés ; dans
le doute (git en échec, dossier non listable, plus de 32 Mo à lire) il n'y a pas
d'empreinte et les gates tournent. L'empreinte ne voit pas les fichiers ignorés par
git (dépendances, `.env`). Lancé à la main, `run.py` ignore cette mémoire, sauf
`--cache` ; `--no-cache` la coupe en mode hook.

## 5. Lancer à la main

Depuis la racine du projet ou du worktree à mesurer :

```bash
G=~/.claude/agentik/gates ; alias py='uv run --no-project --python ">=3.11"'
py $G/run.py backend                       # fin de tour d'un dev : backend | frontend | all
py $G/run.py --author all                  # fin de tour de qa-author : tests collectés et rouges
py $G/run.py --describe backend            # les contrôles d'un agent, seuils du projet compris,
py $G/run.py --describe --author all       #   à coller dans son message (rien n'est lancé)
py $G/gate_mutation.py backend             # étage 3 (§6) : backend | frontend
py $G/gate_mutation.py --tests backend/tests/unit/test_x.py backend   # + des tests existants
py $G/gate_gm.py --freeze <commit>         # une gate seule ; chacune accepte --help
py $G/run.py --base <commit> --freeze <commit> all
py $G/run.py --locks backend               # + verrous et configuration intacts depuis le gel (plan d'un agent)
echo '{"cwd":"'$PWD'","tool_name":"Bash","tool_input":{"command":"git push"}}' \
  | py $G/guard.py --role dev ; echo $?        # rejouer un hook : 2 = refus
echo '{"cwd":"'$PWD'","hook_event_name":"PreToolUse","tool_name":"SubagentHandback","session_id":"s","agent_id":"a"}' \
  | py $G/run.py --hook backend ; echo $?      # la remise d'un rapport : 2 = retenu
```

Codes de sortie : `run.py` 0 = vert, 1 = bloqué ; une gate 0 = OK, 1 = KO, 2 = n'a
pas pu tourner (jamais un succès). `python3 $G/run.py …` marche aussi si ce python3
est ≥ 3.11. Tests des gates : `uvx pytest -q gates/tests` (et `uvx --python 3.12 …`).

## 6. La mutation (étage 3)

`gate_mutation.py backend|frontend`, lancée par l'orchestrateur après les gates de fin
de tour. Elle mesure les tests DU CHANGEMENT, pas la dette du fichier. Même règle pour
les deux voies (mutmut côté backend, Stryker côté frontend) :

- **Périmètre** : les mutants portés par les lignes AJOUTÉES depuis la base. Une ligne
  ajoutée hors de toute fonction (import, constante) ne porte pas de mutant. Aucun
  mutant dans le périmètre : `OK   aucun mutant sur les lignes ajoutées`.
- **Tests lancés** : les fichiers de test ajoutés ou modifiés depuis la base, plus ceux
  de `--tests <chemin>` (répétable ; fichier, dossier ou `fichier::test`, relatif à la
  racine du projet). Backend : si cette liste est vide, `mutation.tests` sert de repli.
  Aucun test à lancer : code 2, le message demande `--tests`.
- **Score** : détectés / (détectés + survivants + non couverts) ≥ `thresholds.mutation`.
- **Rapport** : chaque mutant non détecté, que le seuil soit atteint ou non (15 au plus) :

  ```
  KO   mutation 25.0% < seuil 50% (1/4 mutants des lignes ajoutées détectés, 3 survivant(s), 0 non couvert(s) ; 6 s)
       src/x.py:108 `if len(name) > MAX:` → `if len(name) >= MAX:` (survivant)
       src/utils/a.ts:12 EqualityOperator → 'id.length >= 200' (survivant)
  ```

  `survivant` : un test exécute la ligne sans vérifier ce qu'elle produit ; `non
  couvert` : aucun des tests lancés ne l'exécute. Le fichier est relatif au dossier de
  la voie. C'est cette liste que l'orchestrateur rend à l'auteur de tests.

Backend : mutmut génère sur le fichier entier (il ne sait pas se restreindre à des
lignes) ; `mutmut_scope.py` lui demande où tombent ses mutants et seuls ceux du
périmètre sont exécutés. Si ce repérage échoue (autre version de mutmut, commande
`commands.mutmut` qui ne finit pas par `-m mutmut`), tous les mutants des fichiers
touchés sont exécutés puis filtrés par ligne : même verdict, plus lent. La couverture
est coupée pendant la mutation (`--no-cov`) quand la configuration pytest du projet
l'active, et une erreur interne de pytest (code 3 de mutmut) ne compte pas pour un
mutant tué.
