"""config.py — UNIQUE point de lecture de la configuration des gates.

Aucune gate ne lit `os.environ` ni un fichier de configuration : toutes passent
par `load()`. Deux sources, dans cet ordre de priorité :

  1. les variables d'environnement préfixées `AGENTIK_` : surcharge PONCTUELLE
     (un essai, les tests des gates), jamais la configuration d'un projet ;
  2. le fichier `agentik.toml` à la racine du projet, lu avec `tomllib` : la
     configuration du projet, en valeurs structurées (tables, listes, nombres).

Le fichier est validé en entier : une clé inconnue ou d'un mauvais type lève
`GateError` en la nommant — une faute de frappe ne retombe pas en silence sur
la valeur par défaut. Les gates ne lisent plus la section `[env]` de `mise.toml`
(elle injectait ces valeurs dans toutes les commandes lancées par mise) : un
`mise.toml` qui porte encore des `AGENTIK_*` sans `agentik.toml` à côté est une
erreur qui demande de migrer, pas une configuration vide.

Si la source change, seul `_source()` est à réécrire : le reste du code ne voit
que des valeurs brutes nommées comme les variables, sans préfixe.

Clés d'`agentik.toml` (table.clé, type) → variable de surcharge
  main_branch            chaîne   AGENTIK_MAIN_BRANCH   branche principale ; sert de
                                  base quand aucun commit de base n'est donné
  architecture           chaîne   AGENTIK_ARCHITECTURE  chemin d'architecture.json
                                  (défaut : racine, puis `architecture/`)
  max_blocks             entier   AGENTIK_MAX_BLOCKS    refus consécutifs (défaut 3)
  test_timeout           nombre   AGENTIK_TEST_TIMEOUT  s, défaut 1800
  lock_files             liste    AGENTIK_LOCK_FILES    fichiers de verrou qu'un agent
                                  ne modifie pas ; REMPLACE la liste par défaut
                                  (LOCK_FILES, voir gate_lock.py)
  [roles] <agent>        chaîne   AGENTIK_ROLES (`agent=rôle,…`) ; rôles : dev, qa,
                                  func, eval
  [backend] / [frontend]
    dir                  chaîne   AGENTIK_<VOIE>_DIR    dossier de la voie, relatif à
                                  la racine — sa présence active la voie
    src                  chaîne   AGENTIK_<VOIE>_SRC    sources, relatif à `dir`
                                  (défaut `src`)
    tests                liste    AGENTIK_<VOIE>_TESTS  motifs glob des fichiers de
                                  test, relatifs à la racine
  [css]
    token_files          liste    AGENTIK_CSS_TOKEN_FILES  fichiers qui DÉFINISSENT
                                  les variables CSS (exemptés du mode diff)
    prefixes             table    AGENTIK_CSS_PREFIXES (`famille=préfixe,…`) ;
                                  familles : space, z, radius, size, color, transition
  [secrets]
    allow                liste    AGENTIK_SECRET_ALLOW          littéraux autorisés
    allow_jwt_issuers    liste    AGENTIK_SECRET_ALLOW_JWT_ISS  émetteurs (`iss`)
  [thresholds]           nombres  complexity → AGENTIK_SEUIL_COMPLEXITE (10),
                                  crap → _CRAP (30), coverage → _COUVERTURE (70),
                                  duplication → _DUPLICATION (0), mutation → _MUTATION (50)
  [mutation]
    tests                chaîne   AGENTIK_MUTATION_TESTS      backend, facultatif : repli
                                  quand le changement n'a aucun test et que `--tests`
                                  n'est pas passé (voir gate_mutation.py)
    also_copy            liste    AGENTIK_MUTATION_ALSO_COPY
    timeout              nombre   AGENTIK_MUTATION_TIMEOUT   s, défaut 1800
  [commands]             chaînes  <nom> → AGENTIK_<NOM>_CMD ; noms : radon, jscpd,
                                  mutmut, stryker, backend_test, frontend_test,
                                  backend_testfile, frontend_testfile, ruff,
                                  basedpyright, eslint (défauts : TOOLS)

Dans l'environnement, une liste s'écrit séparée par des virgules et une table
`clé=valeur,…` : un élément de liste du fichier ne contient donc pas de virgule.

Par invocation, dans l'environnement SEULEMENT (l'argument de la commande l'emporte)
  AGENTIK_ROOT             racine du projet (défaut : racine git du dossier courant).
                           Ne l'exporte pas dans la session Claude Code : elle
                           détournerait tous les hooks vers ce dossier, worktrees compris.
  AGENTIK_BASE             commit de base
  AGENTIK_FREEZE           commit du gel des tests (défaut : HEAD)
  AGENTIK_TMPDIR           parent des dossiers temporaires et de l'état des hooks
                           (compteur de refus, racine d'un agent, mémoire du vert)

Bibliothèque standard seule. Python ≥ 3.11 (`tomllib`) ; la suite de tests tourne
sous 3.11, 3.12 et le python3 du poste. Les hooks appellent les scripts par
`uv run --no-project --python ">=3.11"` : ni le python3 du PATH ni celui que mise
active dans le projet ne décident de la version.
"""

import sys

if sys.version_info < (3, 11):  # avant l'import de tomllib, pour un message lisible
    # code 2 : pour un hook PreToolUse c'est un refus, jamais un laisser-passer
    sys.stderr.write(
        f"agentik : Python ≥ 3.11 requis, celui-ci est {sys.version.split()[0]} "
        f"({sys.executable}). Lance les gates par `uv run --no-project --python '>=3.11'`.\n"
    )
    sys.exit(2)

import difflib
import hashlib
import os
import re
import shlex
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PREFIX = "AGENTIK_"

# Langage d'une voie : ce couplage (Python côté backend, TypeScript côté
# frontend) est le seul endroit où il est déclaré.
EXTENSIONS = {"backend": (".py",), "frontend": (".ts", ".tsx")}

SEUILS = {
    "complexite": 10.0,
    "crap": 30.0,
    "couverture": 70.0,
    "duplication": 0.0,
    "mutation": 50.0,
}

# Commandes par défaut. `{dir}` = dossier de la voie (absolu), `{src}` = dossier
# des sources relatif à la voie, `{out}` = dossier de sortie propre à l'exécution,
# `{file}` = le fichier visé. Toutes se lancent depuis le dossier de la voie.
# Une version non fixée change le verdict sans que le code ait changé : les outils
# lancés hors du projet sont épinglés ; ceux du projet le sont par son verrou.
#
# Contrat des commandes de test : lancer la suite UNE fois depuis le dossier de la
# voie, sortir en 0 si elle est verte, et laisser dans `{out}` un rapport de
# couverture `coverage.json` (coverage.py) ou `lcov.info`.
TOOLS = {
    "radon": "uvx --from radon==6.0.1 radon",
    "mutmut": "uv run --no-sync --project {dir} --with mutmut==3.10.0 python -m mutmut",
    "stryker": "{dir}/node_modules/.bin/stryker",
    "backend_test": "uv run --no-sync pytest --cov={src} --cov-report=json:{out}/coverage.json",
    "frontend_test": "{dir}/node_modules/.bin/vitest run --coverage "
    "--coverage.reporter=lcov --coverage.reportsDirectory={out}",
    # Contrôle après écriture (lint.py) : UN fichier, `{file}` en chemin absolu.
    # Pas de `tsc` ici : il vérifie tout le projet, il est en fin de tour.
    "ruff": "uv run --no-sync ruff check --no-fix --quiet {file}",
    "basedpyright": "uv run --no-sync basedpyright {file}",
    "eslint": "{dir}/node_modules/.bin/eslint {file}",
    # Un fichier de test à la fois (gate_red.py), `{file}` relatif à la voie.
    # Contrat : laisser dans `{out}` un rapport `report.xml` (JUnit) ou
    # `report.json` (format Jest : `testResults[].assertionResults[].status`).
    "backend_testfile": "uv run --no-sync pytest -q -p no:cacheprovider "
    "--junitxml={out}/report.xml {file}",
    "frontend_testfile": "{dir}/node_modules/.bin/vitest run --reporter=json "
    "--outputFile={out}/report.json {file}",
}


# Fichiers qu'un agent ne modifie par aucun chemin. La configuration : le garde
# (guard.py) en refuse l'écriture, gate_lock.py en refuse toute modification en
# fin de tour. Les verrous : gate_lock.py seulement (une commande les réécrit).
PROTECTED_FILES = ("agentik.toml", "architecture.json", "mise.toml", ".mise.toml")
LOCK_FILES = (
    "uv.lock", "poetry.lock", "pdm.lock", "Pipfile.lock",
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
    "Cargo.lock", "Gemfile.lock", "composer.lock", "go.sum",
)


class GateError(Exception):
    """La gate ne peut pas tourner (outil, configuration, commit de base).

    Jamais un succès : l'appelant sort en code 2 avec ce message.
    """


def _env() -> dict[str, str]:
    return {
        k[len(PREFIX) :]: v for k, v in os.environ.items() if k.startswith(PREFIX)
    }


# agentik.toml : table → clé → (variable sans préfixe, type). La table "" porte les
# clés du premier niveau. Types : str, int, num, list (de chaînes), map (table de
# chaînes, rendue `clé=valeur,…`).
_LANE = {"dir": "str", "src": "str", "tests": "list"}
FILE = "agentik.toml"
FILE_KEYS: dict[str, dict[str, tuple[str, str]]] = {
    "": {
        "main_branch": ("MAIN_BRANCH", "str"),
        "architecture": ("ARCHITECTURE", "str"),
        "max_blocks": ("MAX_BLOCKS", "int"),
        "test_timeout": ("TEST_TIMEOUT", "num"),
        "lock_files": ("LOCK_FILES", "list"),
        "roles": ("ROLES", "map"),
    },
    "backend": {k: (f"BACKEND_{k.upper()}", t) for k, t in _LANE.items()},
    "frontend": {k: (f"FRONTEND_{k.upper()}", t) for k, t in _LANE.items()},
    "css": {"token_files": ("CSS_TOKEN_FILES", "list"), "prefixes": ("CSS_PREFIXES", "map")},
    "secrets": {
        "allow": ("SECRET_ALLOW", "list"),
        "allow_jwt_issuers": ("SECRET_ALLOW_JWT_ISS", "list"),
    },
    "thresholds": {
        "complexity": ("SEUIL_COMPLEXITE", "num"),
        "crap": ("SEUIL_CRAP", "num"),
        "coverage": ("SEUIL_COUVERTURE", "num"),
        "duplication": ("SEUIL_DUPLICATION", "num"),
        "mutation": ("SEUIL_MUTATION", "num"),
    },
    "mutation": {
        "tests": ("MUTATION_TESTS", "str"),
        "also_copy": ("MUTATION_ALSO_COPY", "list"),
        "timeout": ("MUTATION_TIMEOUT", "num"),
    },
    "commands": {name: (f"{name.upper()}_CMD", "str") for name in (*TOOLS, "jscpd")},
}
_TYPES = {"str": "une chaîne", "int": "un entier", "num": "un nombre",
          "list": "une liste de chaînes", "map": "une table de chaînes"}


def key_of(var: str) -> str | None:
    """`table.clé` d'agentik.toml pour une variable (sans préfixe), None si elle
    ne se lit que dans l'environnement."""
    for table, keys in FILE_KEYS.items():
        for key, (name, _) in keys.items():
            if name == var:
                return f"{table}.{key}" if table else key
    return None


def where(var: str) -> str:
    """Où régler `var`, pour un message : la clé du fichier, puis la surcharge."""
    key = key_of(var)
    return f"`{key}` dans {FILE} (ou {PREFIX}{var})" if key else f"{PREFIX}{var}"


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def _convert(value: object, kind: str) -> str | None:
    """La valeur brute (chaîne) d'une valeur TOML ; None si son type n'est pas `kind`."""
    if kind == "str":
        return value if _is_str(value) else None
    if kind in ("int", "num"):
        ok = (int,) if kind == "int" else (int, float)
        return str(value) if isinstance(value, ok) and not isinstance(value, bool) else None
    if kind == "list":
        if not isinstance(value, list) or not all(_is_str(v) and v and "," not in v for v in value):
            return None
        return ",".join(value)
    if not isinstance(value, dict):
        return None
    pairs = [(k, v) for k, v in value.items() if _is_str(v) and v and not set(",=") & set(k + v)]
    return ",".join(f"{k}={v}" for k, v in pairs) if len(pairs) == len(value) else None


def _unknown(path: Path, name: str, known: list[str]) -> GateError:
    close = difflib.get_close_matches(name.rsplit(".", 1)[-1], [k.rsplit(".", 1)[-1] for k in known], n=1)
    hint = f" — voulais-tu `{close[0]}` ?" if close else ""
    return GateError(f"{path} : clé inconnue `{name}`{hint} (clés admises : {', '.join(sorted(known))})")


def _file_config(root: Path) -> dict[str, str]:
    """`<root>/agentik.toml`, validé, ramené aux valeurs brutes nommées comme les
    variables. Toute clé inconnue ou mal typée est une erreur qui la nomme."""
    path = root / FILE
    if not path.is_file():
        _refuse_legacy(root)
        return {}
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, ValueError) as e:  # TOMLDecodeError et UnicodeDecodeError
        raise GateError(f"{path} illisible : {e}") from None
    out = {}
    top = FILE_KEYS[""]
    for name, value in data.items():
        if name in top:
            entries = [(name, name, value, *top[name])]
        elif name in FILE_KEYS:
            if not isinstance(value, dict):
                raise GateError(f"{path} : `{name}` doit être une table (`[{name}]`)")
            for key in value:
                if key not in FILE_KEYS[name]:
                    raise _unknown(path, f"{name}.{key}", [f"{name}.{k}" for k in FILE_KEYS[name]])
            entries = [(f"{name}.{k}", k, v, *FILE_KEYS[name][k]) for k, v in value.items()]
        else:
            raise _unknown(path, name, [k for k in FILE_KEYS if k] + list(top))
        for full, _, raw, var, kind in entries:
            converted = _convert(raw, kind)
            if converted is None:
                extra = " sans virgule" if kind == "list" else " sans virgule ni `=`" if kind == "map" else ""
                raise GateError(f"{path} : `{full}` doit être {_TYPES[kind]}{extra} (lu : {raw!r})")
            out[var] = converted
    return out


def _legacy(path: Path) -> bool:
    """Ce fichier mise définit-il des `AGENTIK_*` dans `[env]` ? Illisible : on
    cherche le préfixe dans le texte, dans le doute c'est oui."""
    try:
        text = path.read_text(errors="ignore")
    except OSError:
        return False
    try:
        env = tomllib.loads(text).get("env") or {}
    except ValueError:
        return PREFIX in text
    tables = env if isinstance(env, list) else [env]
    return any(str(k).startswith(PREFIX) for t in tables if isinstance(t, dict) for k in t)


def _refuse_legacy(root: Path) -> None:
    """Sans agentik.toml, un mise.toml qui porte encore des `AGENTIK_*` est une
    configuration à migrer : tourner avec les défauts mesurerait autre chose."""
    for name in ("mise.toml", ".mise.toml"):
        if _legacy(root / name):
            raise GateError(
                f"{root / name} porte encore des variables {PREFIX}* dans [env] et il n'y a pas de "
                f"{FILE} à la racine : les gates ne lisent plus la configuration de mise. Migre ces "
                f"valeurs dans {root / FILE} (correspondance : README des gates) et retire-les de {name}."
            )


def _source(root: Path) -> dict[str, str]:
    """Les valeurs brutes, sans préfixe. SEUL endroit qui connaît leur origine :
    l'`agentik.toml` du projet, recouvert par l'environnement."""
    return {**_file_config(root), **_env()}


def git_root(start: Path) -> Path | None:
    """Racine de l'arbre de travail git qui contient `start`, None hors d'un dépôt."""
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            cwd=start,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise GateError(f"git injoignable : {e}") from None
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 else None


def nearest_dir(path: Path) -> Path:
    """Le premier dossier existant en remontant depuis `path` (fichier à créer compris)."""
    path = path.resolve()
    while not path.is_dir():
        path = path.parent
    return path


def state_file(ev: dict, kind: str) -> Path:
    """Fichier d'état d'un agent ENTRE deux hooks (compteur de refus, racine où il
    écrit), hors du projet. Clé : session + agent, les seuls identifiants que
    tous les événements d'un même agent partagent."""
    key = hashlib.sha1(f"{ev.get('session_id')}|{ev.get('agent_id')}".encode()).hexdigest()[:16]
    d = Path(_env().get("TMPDIR") or tempfile.gettempdir()) / f"agentik-gates-{os.getuid()}"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d / f"{kind}-{key}"


def _list(value: str | None) -> tuple[str, ...]:
    return tuple(p.strip() for p in (value or "").split(",") if p.strip())


def glob_re(pattern: str) -> re.Pattern:
    """Motif glob → regex sur un chemin relatif à la racine.

    `**/` = zéro ou plusieurs dossiers, `**` = n'importe quoi, `*` et `?` ne
    franchissent pas un `/`. (`fnmatch` laisse `*` franchir les dossiers.)
    """
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + r"(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + r".*", i + 2
        elif pattern[i] == "*":
            out, i = out + r"[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + r"[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


@dataclass(frozen=True)
class Lane:
    name: str  # backend | frontend
    dir: str  # relatif à la racine
    src: str  # relatif à `dir`
    exts: tuple[str, ...]
    tests: tuple[str, ...]  # motifs glob relatifs à la racine

    @property
    def src_root(self) -> str:
        """Dossier des sources relatif à la racine, ex. `backend/src`."""
        return f"{self.dir}/{self.src}"

    def is_test(self, root_rel: str | None) -> bool:
        """Vrai si le chemin (relatif à la racine) est un fichier de test."""
        if not root_rel:
            return False
        if not self.tests:
            raise GateError(
                f"configuration manquante : {where(self.name.upper() + '_TESTS')} "
                "(motifs des fichiers de test)"
            )
        return any(glob_re(p).match(root_rel) for p in self.tests)


@dataclass(frozen=True)
class Config:
    root: Path
    lanes: dict[str, Lane]
    raw: dict[str, str] = field(repr=False, default_factory=dict)

    # ── voies ──
    def lane(self, name: str) -> Lane:
        if name not in self.lanes:
            raise GateError(
                f"configuration manquante : {where(name.upper() + '_DIR')} "
                f"(dossier {name} du projet)"
            )
        lane = self.lanes[name]
        if not (self.root / lane.src_root).is_dir():
            raise GateError(
                f"dossier de sources introuvable : {lane.src_root} "
                f"(racine {self.root}) — vérifie `{name}.dir` et `{name}.src` dans {FILE} "
                f"(ou {PREFIX}{name.upper()}_DIR/_SRC)"
            )
        return lane

    def lane_dir(self, name: str) -> Path:
        return self.root / self.lane(name).dir

    def is_test(self, root_rel: str | None) -> bool:
        return any(lane.is_test(root_rel) for lane in self.lanes.values())

    # ── valeurs simples ──
    def get(self, key: str, default: str | None = None) -> str | None:
        return self.raw.get(key) or default

    def require(self, key: str, what: str) -> str:
        value = self.raw.get(key)
        if not value:
            raise GateError(f"configuration manquante : {where(key)} ({what})")
        return value

    def seuil(self, name: str) -> float:
        raw = self.raw.get(f"SEUIL_{name.upper()}")
        if raw is None or raw == "":
            return SEUILS[name]
        try:
            return float(raw)
        except ValueError:
            raise GateError(
                f"{where('SEUIL_' + name.upper())} : {raw!r} n'est pas un nombre"
            ) from None

    def tool(self, name: str, lane: str | None = None, **values: str) -> list[str]:
        """Ligne de commande d'un outil, découpée, jokers `{dir}` `{src}` `{out}` remplis."""
        template = self.raw.get(f"{name.upper()}_CMD") or TOOLS[name]
        if lane:
            values = {"dir": str(self.lane_dir(lane)), "src": self.lane(lane).src, **values}
        else:
            values = {"dir": str(self.root), **values}
        parts = shlex.split(template)
        for key, value in values.items():
            parts = [part.replace("{" + key + "}", value) for part in parts]
        return parts

    def number(self, key: str, default: float) -> float:
        raw = self.raw.get(key)
        try:
            return float(raw) if raw else default
        except ValueError:
            raise GateError(f"{where(key)} : {raw!r} n'est pas un nombre") from None

    @property
    def main_branch(self) -> str | None:
        return self.raw.get("MAIN_BRANCH") or None

    def architecture_path(self) -> Path:
        explicit = self.raw.get("ARCHITECTURE")
        candidates = (
            [explicit] if explicit else ["architecture.json", "architecture/architecture.json"]
        )
        for c in candidates:
            if (self.root / c).is_file():
                return self.root / c
        raise GateError(
            "architecture.json introuvable (cherché : "
            + ", ".join(candidates)
            + f") — crée-le ou renseigne {where('ARCHITECTURE')}"
        )

    def tmp_parent(self) -> str | None:
        """Dossier parent des fichiers temporaires (rapports, copies). None = système."""
        return self.raw.get("TMPDIR") or None

    # DERNIÈRE méthode de la classe, et elle doit le rester : à partir d'ici `list`
    # désigne cette méthode dans le corps de la classe. Une annotation `list[str]`
    # placée après elle plante à l'import avant Python 3.14 (annotations évaluées
    # à la définition) : « 'function' object is not subscriptable ».
    def list(self, key: str) -> tuple[str, ...]:
        return _list(self.raw.get(key))


def find_root(start: Path, raw: dict[str, str]) -> Path:
    """Racine du projet : AGENTIK_ROOT, sinon racine git de `start`, sinon `start`.

    Jamais l'emplacement de ce fichier : les gates vivent hors du projet.
    """
    if raw.get("ROOT"):
        root = Path(raw["ROOT"]).resolve()
        if not root.is_dir():
            raise GateError(f"{PREFIX}ROOT={raw['ROOT']} n'est pas un dossier")
        return root
    return git_root(start) or start.resolve()


def load(cwd: str | os.PathLike | None = None) -> Config:
    root = find_root(Path(cwd or os.getcwd()), _env())
    raw = _source(root)
    lanes = {}
    for name, exts in EXTENSIONS.items():
        key = name.upper()
        if raw.get(f"{key}_DIR"):
            lanes[name] = Lane(
                name=name,
                dir=raw[f"{key}_DIR"].strip("/"),
                src=(raw.get(f"{key}_SRC") or "src").strip("/"),
                exts=exts,
                tests=_list(raw.get(f"{key}_TESTS")),
            )
    return Config(root=root, lanes=lanes, raw=raw)
