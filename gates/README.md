# Gates : le contrat avec un projet

Ce qu'un projet fournit pour être piloté par les agents d'agentik, ce qu'agentik
apporte, et comment lancer les gates à la main. Le détail de chaque gate est dans
l'en-tête de son fichier.

## 1. La configuration : variables `AGENTIK_*`

Lues par `config.py` dans l'environnement, puis, pour celles qui y manquent, dans la
section `[env]` du `mise.toml` à la racine du projet (lu sans lancer mise : valeurs
littérales seulement, un gabarit `{{ … }}` est une erreur). L'environnement l'emporte.

| Variable | Défaut | Rôle |
|---|---|---|
| `AGENTIK_BACKEND_DIR`, `AGENTIK_FRONTEND_DIR` | aucun — **requis** par voie | dossier de la voie, relatif à la racine |
| `AGENTIK_BACKEND_SRC`, `AGENTIK_FRONTEND_SRC` | `src` | sources, relatif à la voie |
| `AGENTIK_BACKEND_TESTS`, `AGENTIK_FRONTEND_TESTS` | aucun — **requis** | motifs glob des fichiers de test, relatifs à la racine, séparés par des virgules |
| `AGENTIK_MAIN_BRANCH` | aucun — **requis** (sinon `--base`) | branche principale ; la base est son point de divergence avec `HEAD` |
| `AGENTIK_ARCHITECTURE` | `architecture.json`, puis `architecture/architecture.json` | règles de couches |
| `AGENTIK_CSS_TOKEN_FILES`, `AGENTIK_CSS_PREFIXES` | aucun (gate CSS inactive) | fichiers de variables CSS ; `famille=préfixe,…` |
| `AGENTIK_SEUIL_COMPLEXITE` / `_CRAP` / `_COUVERTURE` / `_DUPLICATION` / `_MUTATION` | 10 / 30 / 70 / 0 / 50 | seuils |
| `AGENTIK_BACKEND_TEST_CMD` | `uv run --no-sync pytest --cov={src} --cov-report=json:{out}/coverage.json` | suite + couverture, une fois |
| `AGENTIK_FRONTEND_TEST_CMD` | `{dir}/node_modules/.bin/vitest run --coverage --coverage.reporter=lcov --coverage.reportsDirectory={out}` | idem |
| `AGENTIK_BACKEND_TESTFILE_CMD` | `uv run --no-sync pytest -q -p no:cacheprovider --junitxml={out}/report.xml {file}` | un fichier de test (tests rouges) |
| `AGENTIK_FRONTEND_TESTFILE_CMD` | `{dir}/node_modules/.bin/vitest run --reporter=json --outputFile={out}/report.json {file}` | idem |
| `AGENTIK_RUFF_CMD` | `uv run --no-sync ruff check --no-fix --quiet {file}` | après écriture, Python |
| `AGENTIK_BASEDPYRIGHT_CMD` | `uv run --no-sync basedpyright {file}` | après écriture, Python |
| `AGENTIK_ESLINT_CMD` | `{dir}/node_modules/.bin/eslint {file}` | après écriture, TypeScript |
| `AGENTIK_RADON_CMD`, `AGENTIK_JSCPD_CMD`, `AGENTIK_MUTMUT_CMD`, `AGENTIK_STRYKER_CMD` | voir §3 | outils de mesure |
| `AGENTIK_TEST_TIMEOUT`, `AGENTIK_MUTATION_TIMEOUT` | 1800 s | délais |
| `AGENTIK_MUTATION_TESTS`, `AGENTIK_MUTATION_ALSO_COPY` | `tests`, aucun | mutation backend |
| `AGENTIK_MAX_BLOCKS` | 3 | refus consécutifs des gates de fin de tour (les deux hooks ensemble) avant de laisser passer l'agent ; 3 au plus devant la remise du rapport |
| `AGENTIK_SECRET_ALLOW`, `AGENTIK_SECRET_ALLOW_JWT_ISS` | aucun | exceptions du détecteur de secrets |
| `AGENTIK_ROLES` | les cinq agents | `agent=rôle,…` (rôles : `dev`, `qa`, `func`, `eval`) |
| `AGENTIK_BASE`, `AGENTIK_FREEZE`, `AGENTIK_ROOT`, `AGENTIK_TMPDIR` | déduits de git / du système | par invocation ; `ROOT` et l'état des hooks ne se lisent que dans l'environnement. N'exporte pas `AGENTIK_ROOT` dans la session Claude Code. |

Jokers des commandes : `{dir}` dossier de la voie (absolu), `{src}` sources, `{out}`
dossier de sortie, `{file}` fichier visé. Elles se lancent depuis le dossier de la voie.

## 2. Ce que le projet fournit

- **`architecture.json`** : couches et imports permis par côté (format : en-tête de
  `layers.py`). Sans lui, un dev ne peut écrire aucun fichier de code.
- **Tâches mise, toutes facultatives** :
  - `gates:backend`, `gates:frontend` — lint, types et build du projet entier.
    `run.py` les lance en dernier, quand ses propres gates sont vertes ; une tâche
    absente est ignorée, une tâche en échec bloque avec sa sortie ;
  - `worktree:init` — prépare un worktree neuf (dépendances, lien vers `.env`).
    Sans elle, l'orchestrateur installe d'après les fichiers de verrou.
- **Outils installés dans le projet**, aux versions de ses fichiers de verrou :
  backend `pytest`, `pytest-cov`, `ruff`, `basedpyright` (lancés par `uv run
  --no-sync`) ; frontend `vitest` et son fournisseur de couverture, `eslint`,
  `typescript-eslint`, et `@stryker-mutator/core` + son lanceur vitest pour la mutation.
- **Sur la machine** : `git`, `uv` (il fournit aux gates un Python ≥ 3.11, voir §4),
  `node` + `npx`, `mise` (pour les tâches), et `playwright-cli` (`npm i -g @playwright/cli` ; syntaxe
  vérifiée sur la 0.1.26) pour `qa-functional` et `evaluateur`.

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
| avant écriture, lecture ou commande | `guard.py --role dev\|qa\|func\|eval` (code 2 = refus) | tous |
| après écriture | `lint.py` (`--no-types` pour `qa-author`) | `dev-*`, `qa-author` |
| avant la remise du rapport (`PreToolUse` filtré sur `SubagentHandback`) | `run.py --hook backend\|frontend` ; `run.py --hook --author all` | `dev-*` ; `qa-author` |
| à l'arrêt (`Stop`, devenu `SubagentStop`) | la même commande | `dev-*` ; `qa-author` |

La racine jugée est le dépôt git du fichier écrit (le worktree de la tâche), pas le
dossier courant de la session.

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
agent) : `AGENTIK_MAX_BLOCKS` refus consécutifs en tout, puis le hook laisse passer et
le verdict reste rouge. Rien ne peut accompagner un rapport qu'on laisse passer (ce
qu'un hook `PreToolUse` ajoute arrive avec le résultat de l'outil, et l'agent est clos
dès cet appel) : c'est le dernier refus qui demande à l'agent d'écrire dans son
rapport ce qui reste rouge. Claude Code ne redemande un rapport que trois fois, puis
clôt l'agent sans rapport : devant la remise, la limite est donc 3 au plus. Une fois
levée, elle le reste tant que l'arbre ne change pas (l'arrêt qui suit ne relance rien).

**Rien n'est relancé quand rien n'a changé.** `cache.py` calcule une empreinte de
l'état mesuré : racine, plan, base, gel, `HEAD`, sortie de `git status` et contenu de
chaque fichier modifié ou non suivi, configuration effective, code des gates. Si elle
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
py $G/gate_mutation.py backend             # étage 3
py $G/gate_gm.py --freeze <commit>         # une gate seule ; chacune accepte --help
py $G/run.py --base <commit> --freeze <commit> --always-project all
echo '{"cwd":"'$PWD'","tool_name":"Bash","tool_input":{"command":"git push"}}' \
  | py $G/guard.py --role dev ; echo $?        # rejouer un hook : 2 = refus
echo '{"cwd":"'$PWD'","hook_event_name":"PreToolUse","tool_name":"SubagentHandback","session_id":"s","agent_id":"a"}' \
  | py $G/run.py --hook backend ; echo $?      # la remise d'un rapport : 2 = retenu
```

Codes de sortie : `run.py` 0 = vert, 1 = bloqué ; une gate 0 = OK, 1 = KO, 2 = n'a
pas pu tourner (jamais un succès). `python3 $G/run.py …` marche aussi si ce python3
est ≥ 3.11. Tests des gates : `uvx pytest -q gates/tests` (et `uvx --python 3.12 …`).
