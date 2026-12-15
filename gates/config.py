"""config.py — UNIQUE point de lecture de la configuration des gates.

Aucune gate ne lit `os.environ` : toutes passent par `load()`. Les valeurs du
projet arrivent aujourd'hui par variables d'environnement préfixées `AGENTIK_`
(par exemple la section `[env]` de `mise.toml`) ; si la source change, seul
`_source()` est à réécrire.

Valeurs fournies par le projet
  AGENTIK_BACKEND_DIR      dossier du backend, relatif à la racine (ex. `backend`)
  AGENTIK_BACKEND_SRC      dossier des sources, relatif au backend (défaut `src`)
  AGENTIK_BACKEND_TESTS    motifs des fichiers de test, relatifs à la racine,
                           séparés par des virgules (ex. `backend/tests/**`)
  AGENTIK_FRONTEND_DIR     dossier du frontend (ex. `frontend-react`)
  AGENTIK_FRONTEND_SRC     dossier des sources, relatif au frontend (défaut `src`)
  AGENTIK_FRONTEND_TESTS   motifs des fichiers de test (ex.
                           `frontend/src/**/*.test.*,frontend/src/test/**`)
  AGENTIK_MAIN_BRANCH      branche principale ; sert de base quand aucun commit
                           de base n'est donné (merge-base avec HEAD)
  AGENTIK_ARCHITECTURE     chemin de architecture.json (défaut : racine, puis
                           `architecture/`)
  AGENTIK_CSS_TOKEN_FILES  fichiers CSS qui DÉFINISSENT les variables (exemptés
                           du mode diff), séparés par des virgules
  AGENTIK_CSS_PREFIXES     préfixes de nommage, `famille=préfixe` séparés par des
                           virgules ; familles : space, z, radius, size, color,
                           transition (ex. `space=--space-,z=--z-`)

Par invocation (facultatif, l'argument de la commande l'emporte)
  AGENTIK_ROOT             racine du projet (défaut : racine git du dossier courant)
  AGENTIK_BASE             commit de base
  AGENTIK_FREEZE           commit du gel des tests (défaut : HEAD)
  AGENTIK_ROLES            `agent=rôle,…` pour le garde (rôles : dev, qa)

Seuils (défauts ici)
  AGENTIK_SEUIL_COMPLEXITE 10   AGENTIK_SEUIL_CRAP 30   AGENTIK_SEUIL_COUVERTURE 70
  AGENTIK_SEUIL_DUPLICATION 0   AGENTIK_SEUIL_MUTATION 50

Outils (défauts ici, versions fixées)
  AGENTIK_RADON_CMD, AGENTIK_JSCPD_CMD, AGENTIK_MUTMUT_CMD, AGENTIK_STRYKER_CMD,
  AGENTIK_BACKEND_TEST_CMD, AGENTIK_FRONTEND_TEST_CMD (voir TOOLS),
  AGENTIK_TEST_TIMEOUT (s, défaut 1800), AGENTIK_MUTATION_TIMEOUT (s, défaut 1800),
  AGENTIK_MUTATION_TESTS, AGENTIK_MUTATION_ALSO_COPY (voir gate_mutation.py),
  AGENTIK_MAX_BLOCKS (refus consécutifs du hook de fin de tour, défaut 3),
  AGENTIK_TMPDIR (parent des dossiers temporaires)

Exceptions du détecteur de secrets (vides par défaut)
  AGENTIK_SECRET_ALLOW          littéraux autorisés, séparés par des virgules
  AGENTIK_SECRET_ALLOW_JWT_ISS  émetteurs (`iss`) de JWT autorisés

Bibliothèque standard seule.
"""

import os
import re
import shlex
import subprocess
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
# des sources relatif à la voie, `{out}` = dossier de sortie propre à l'exécution.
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
}


class GateError(Exception):
    """La gate ne peut pas tourner (outil, configuration, commit de base).

    Jamais un succès : l'appelant sort en code 2 avec ce message.
    """


def _source() -> dict[str, str]:
    """Les valeurs brutes, sans préfixe. SEUL endroit qui connaît leur origine."""
    return {
        k[len(PREFIX) :]: v for k, v in os.environ.items() if k.startswith(PREFIX)
    }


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
                f"configuration manquante : {PREFIX}{self.name.upper()}_TESTS "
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
                f"configuration manquante : {PREFIX}{name.upper()}_DIR "
                f"(dossier {name} du projet)"
            )
        lane = self.lanes[name]
        if not (self.root / lane.src_root).is_dir():
            raise GateError(
                f"dossier de sources introuvable : {lane.src_root} "
                f"(racine {self.root}) — vérifie {PREFIX}{name.upper()}_DIR/_SRC"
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
            raise GateError(f"configuration manquante : {PREFIX}{key} ({what})")
        return value

    def list(self, key: str) -> tuple[str, ...]:
        return _list(self.raw.get(key))

    def seuil(self, name: str) -> float:
        raw = self.raw.get(f"SEUIL_{name.upper()}")
        if raw is None or raw == "":
            return SEUILS[name]
        try:
            return float(raw)
        except ValueError:
            raise GateError(
                f"{PREFIX}SEUIL_{name.upper()}={raw!r} n'est pas un nombre"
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
            raise GateError(f"{PREFIX}{key}={raw!r} n'est pas un nombre") from None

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
            + f") — crée-le ou renseigne {PREFIX}ARCHITECTURE"
        )

    def tmp_parent(self) -> str | None:
        """Dossier parent des fichiers temporaires (rapports, copies). None = système."""
        return self.raw.get("TMPDIR") or None


def find_root(start: Path, raw: dict[str, str]) -> Path:
    """Racine du projet : AGENTIK_ROOT, sinon racine git de `start`, sinon `start`.

    Jamais l'emplacement de ce fichier : les gates vivent hors du projet.
    """
    if raw.get("ROOT"):
        root = Path(raw["ROOT"]).resolve()
        if not root.is_dir():
            raise GateError(f"{PREFIX}ROOT={raw['ROOT']} n'est pas un dossier")
        return root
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
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 else start.resolve()


def load(cwd: str | os.PathLike | None = None) -> Config:
    raw = _source()
    root = find_root(Path(cwd or os.getcwd()), raw)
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
