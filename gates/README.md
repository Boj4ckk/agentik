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
| `AGENTIK_MAX_BLOCKS` | 3 | refus consécutifs du hook de fin de tour avant de laisser l'agent s'arrêter |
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
| fin de tour | `run.py --hook backend\|frontend` ; `run.py --hook --author all` | `dev-*` ; `qa-author` |

La racine jugée est le dépôt git du fichier écrit (le worktree de la tâche), pas le
dossier courant de la session.

## 5. Lancer à la main

Depuis la racine du projet ou du worktree à mesurer :

```bash
G=~/.claude/agentik/gates ; alias py='uv run --no-project --python ">=3.11"'
py $G/run.py backend                       # fin de tour d'un dev : backend | frontend | all
py $G/run.py --author all                  # fin de tour de qa-author : tests collectés et rouges
py $G/gate_mutation.py backend             # étage 3
py $G/gate_gm.py --freeze <commit>         # une gate seule ; chacune accepte --help
py $G/run.py --base <commit> --freeze <commit> --always-project all
echo '{"cwd":"'$PWD'","tool_name":"Bash","tool_input":{"command":"git push"}}' \
  | py $G/guard.py --role dev ; echo $?        # rejouer un hook : 2 = refus
```

Codes de sortie : `run.py` 0 = vert, 1 = bloqué ; une gate 0 = OK, 1 = KO, 2 = n'a
pas pu tourner (jamais un succès). `python3 $G/run.py …` marche aussi si ce python3
est ≥ 3.11. Tests des gates : `uvx pytest -q gates/tests` (et `uvx --python 3.12 …`).
