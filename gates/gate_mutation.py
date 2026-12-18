#!/usr/bin/env python3
"""gate_mutation.py — gate de MUTATION : les tests du changement détectent-ils un
changement de comportement du code qu'il a écrit ?

Un mutant non détecté = un test exécute ce code sans vérifier ce qu'il produit
(survivant), ou aucun test lancé ne l'exécute (non couvert). Il désigne un test
trop faible ou absent, pas un défaut du code.

Même règle pour les deux voies :

  PÉRIMÈTRE  les mutants portés par les LIGNES AJOUTÉES depuis la base. Muter le
             fichier ou la fonction entière ferait payer au changement la dette
             de ce qu'il n'a pas touché (un fichier de 550 lignes : 479 mutants
             pour 2 lignes écrites). Une ligne ajoutée hors de toute fonction
             (import, constante de module) ne porte aucun mutant. Aucun mutant
             dans le périmètre : verdict VERT, il n'y avait rien à détecter.
  TESTS      ceux du changement : les fichiers de test ajoutés ou modifiés
             depuis la base (motifs `tests` de la voie), plus ceux passés par
             `--tests <chemin>` (répétable, relatif à la racine du projet).
             Backend seulement : si cette liste est vide, `mutation.tests`
             (facultatif, relatif au backend) sert de repli. Aucun test à
             lancer : la gate ne peut pas tourner (code 2) et le dit ; elle
             n'invente pas un périmètre.
  SCORE      détectés / (détectés + survivants + non couverts), comparé à
             `thresholds.mutation` (défaut 50 %).
  RAPPORT    chaque mutant non détecté : `fichier:ligne  mutation  (statut)`,
             fichier relatif au dossier de la voie. C'est la liste à rendre à
             l'auteur de tests.

Outils :

  - backend  : mutmut (≥ 3.10), dans une COPIE jetable du dossier backend (hors
               du projet : mutmut écrit sa configuration dans pyproject.toml et
               laisse `mutants/` sur place). mutmut ne sait pas restreindre sa
               génération à des lignes : mutmut_scope.py lui demande d'abord où
               tombent ses mutants, et seuls ceux du périmètre sont EXÉCUTÉS
               (`mutmut run <noms>`). Si ce repérage échoue (autre version,
               commande qui ne finit pas par `-m mutmut`), tous les mutants des
               fichiers touchés sont exécutés et le résultat est filtré par
               ligne : même verdict, plus lent.
  - frontend : Stryker (lanceur vitest), `mutate` limité aux plages de lignes
               ajoutées, `testFiles` aux tests ci-dessus. Stryker tourne dans le
               projet (son bac à sable `.stryker-tmp` y est créé puis supprimé).
  - données  : `mutation.also_copy` (backend : dossiers que les tests lisent hors
               des sources et des tests)
  - délai    : `mutation.timeout` (défaut 1800 s) ; dépassé = la gate n'a pas pu
               tourner (code 2), jamais un succès

Usage :
  python3 gate_mutation.py [--base <commit>] [--tests <chemin>]… backend|frontend
                                                                (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import json
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from common import (
    added_lines,
    functions,
    main_guarded,
    parser,
    resolve_base,
    run,
    src_files,
    tempdir,
    touched,
)
from config import Config, GateError, load, where
from gate_red import TEST_NAME_RE, changed_tests

HERE = Path(__file__).resolve().parent
COPY_IGNORE = shutil.ignore_patterns(
    ".venv", "venv", "node_modules", "mutants", "__pycache__", ".git", "htmlcov",
    "build", "dist", ".pytest_cache", ".ruff_cache", ".mypy_cache", "*.egg-info", ".mutmut-cache",
)
LISTED = 15  # mutants non détectés détaillés dans le rapport
# Codes de sortie d'un mutant dans mutmut (mutmut/stats.py, 3.10.0).
# Le code 3 (erreur INTERNE de pytest) y compte pour « tué » ; ici il est écarté :
# il ne prouve pas qu'un test a vu la mutation (constaté : rapports de couverture
# écrits en même temps par plusieurs mutants).
MUTMUT_DETECTED = {1, 36, 24, -24, 152, 255, 37}  # tué, délai, refusé par le typage
MUTMUT_SURVIVED = {0}
MUTMUT_NO_TESTS = {5, 33}
MUTMUT_NOTHING_COVERED = "could not find any test case for any mutant"


class Mutant(NamedTuple):
    path: str  # relatif au dossier de la voie
    line: int
    what: str  # la mutation, lisible
    status: str  # "détecté" | "survivant" | "non couvert"


def merged_ranges(funcs) -> list[str]:
    """Plages `fichier:début-fin` pour Stryker, fusionnées quand elles se chevauchent
    (une closure touchée à l'intérieur d'une fonction elle-même touchée)."""
    by_file: dict[str, list[list[int]]] = {}
    for f in sorted(funcs, key=lambda f: (f.path, f.start)):
        spans = by_file.setdefault(f.path, [])
        if spans and f.start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], f.end)
        else:
            spans.append([f.start, f.end])
    return [f"{path}:{a}-{b}" for path, spans in by_file.items() for a, b in spans]


def added_ranges(funcs, added: dict[str, set[int]]) -> list[str]:
    """Plages `fichier:début-fin` des lignes AJOUTÉES, dans les fonctions touchées.

    Les lignes contiguës sont fusionnées ; une ligne ajoutée hors de toute
    fonction touchée (import, constante de module) est ignorée, faute de
    comportement à muter.
    """
    out: list[str] = []
    for path, lignes in sorted(added.items()):
        spans = [(f.start, f.end) for f in funcs if f.path == path]
        dedans = sorted(n for n in lignes if any(a <= n <= b for a, b in spans))
        debut = None
        for n, suivant in zip(dedans, dedans[1:] + [None]):
            debut = n if debut is None else debut
            if suivant != n + 1:
                out.append(f"{path}:{debut}-{n}")
                debut = None
    return out


def tests_to_run(cfg: Config, lane: str, base: str, extra: list[str]) -> list[str]:
    """Les tests à lancer contre les mutants, relatifs au dossier de la voie.

    Ceux du changement (fichiers de test ajoutés ou modifiés depuis la base ; un
    fichier auxiliaire — conftest, fixtures — ne se lance pas) et ceux de
    `--tests`. Repli backend : `mutation.tests`. Rien du tout : GateError.
    """
    ln = cfg.lane(lane)
    lane_dir = cfg.lane_dir(lane).resolve()
    found = [
        Path(path).relative_to(ln.dir).as_posix()
        for path, _ in changed_tests(cfg, base, lane)
        if TEST_NAME_RE.search(path)
    ]
    for given in extra:
        file, sep, node = given.partition("::")  # `fichier::test` de pytest accepté
        target = (cfg.root / file).resolve()
        if not target.exists() or not target.is_relative_to(lane_dir):
            raise GateError(
                f"--tests {given} : chemin introuvable dans {ln.dir}/ "
                f"(attendu : un fichier ou un dossier de tests {lane}, relatif à la racine {cfg.root})"
            )
        found.append(target.relative_to(lane_dir).as_posix() + sep + node)
    if not found and lane == "backend":
        found = (cfg.get("MUTATION_TESTS") or "").split()
    if not found:
        fallback = f", ou renseigne {where('MUTATION_TESTS')}" if lane == "backend" else ""
        raise GateError(
            f"aucun test à lancer contre les mutants : aucun fichier de test {lane} ajouté ou "
            f"modifié depuis {base[:8]} (motifs : {', '.join(ln.tests) or 'aucun'}). Passe "
            f"`--tests <chemin>` (répétable, relatif à la racine du projet){fallback}."
        )
    return list(dict.fromkeys(found))


def conclude(mutants: list[Mutant], others: int, threshold: float, seconds: float) -> int:
    """Le verdict et la liste des mutants non détectés, mêmes mots pour les deux voies."""
    if not mutants:
        # Au delta, c'est un cas COURANT : les lignes écrites peuvent être une
        # annotation de type, une accolade — rien que les tests auraient pu détecter.
        print("OK   aucun mutant sur les lignes ajoutées — rien à juger")
        return 0
    missed = sorted((m for m in mutants if m.status != "détecté"), key=lambda m: (m.path, m.line))
    survived = sum(1 for m in missed if m.status == "survivant")
    detected, total = len(mutants) - len(missed), len(mutants)
    score = 100.0 * detected / total
    ok = score >= threshold
    print(
        f"{'OK' if ok else 'KO'}   mutation {score:.1f}% {'≥' if ok else '<'} seuil {threshold:g}% "
        f"({detected}/{total} mutants des lignes ajoutées détectés, {survived} survivant(s), "
        f"{len(missed) - survived} non couvert(s)"
        + (f", {others} écarté(s) : statut inexploitable" if others else "")
        + f" ; {seconds:.0f} s)"
    )
    if missed:
        print(
            "     mutants non détectés — survivant : un test exécute ce code sans vérifier ce "
            "qu'il produit ; non couvert : aucun test lancé ne l'exécute :"
        )
        for m in missed[:LISTED]:
            print(f"     {m.path}:{m.line} {m.what} ({m.status})")
        if len(missed) > LISTED:
            print(f"     … et {len(missed) - LISTED} autre(s)")
    return 0 if ok else 1


# ── frontend : Stryker ───────────────────────────────────────────────────────

STRYKER_NOTHING_RAN = "No tests were executed"
STRYKER_STATUS = {"Killed": "détecté", "Timeout": "détecté", "Survived": "survivant", "NoCoverage": "non couvert"}


def mutate_front(cfg: Config, base: str, threshold: float, extra_tests: list[str] | None = None) -> int:
    start = time.monotonic()
    files = src_files(cfg, base, "frontend")
    added = {f: lg for f, lg in added_lines(cfg, base, "frontend").items() if f in files}
    funcs = touched(functions(cfg, files, "frontend"), added)
    ranges = added_ranges(funcs, added)
    if not ranges:
        print(f"OK   aucune ligne frontend ajoutée dans une fonction depuis {base[:8]} — rien à muter")
        return 0
    tests = tests_to_run(cfg, "frontend", base, extra_tests or [])
    with tempdir(cfg, "agentik-stryker-") as tmp:
        report = Path(tmp) / "mutation.json"
        conf = Path(tmp) / "stryker.conf.json"
        conf.write_text(
            json.dumps(
                {
                    "testRunner": "vitest",
                    "mutate": ranges,
                    "testFiles": tests,
                    "coverageAnalysis": "perTest",
                    "reporters": ["json"],
                    "jsonReporter": {"fileName": str(report)},
                    # className, libellés : des mutants de chaîne sans valeur de test
                    "mutator": {"excludedMutations": ["StringLiteral"]},
                    "cleanTempDir": "always",
                    "logLevel": "warn",
                }
            )
        )
        print(f"→ mutation frontend : {len(ranges)} plage(s) de lignes ajoutées, tests : {', '.join(tests)}")
        r = run(
            [*cfg.tool("stryker", "frontend"), "run", str(conf)],
            cfg.lane_dir("frontend"),
            int(cfg.number("MUTATION_TIMEOUT", 1800)),
        )
        output = r.stdout + r.stderr
        if r.returncode != 0 and STRYKER_NOTHING_RAN in output:
            # Les tests lancés n'importent pas le code muté : Stryker s'arrête avant
            # de générer. C'est un verdict (rien n'est couvert), pas une panne.
            print(
                "KO   aucun des tests lancés n'exécute le code muté : les lignes ajoutées ne sont "
                f"couvertes par aucun d'eux ({', '.join(tests)}). Ajoute par `--tests` ceux qui "
                "l'exercent, ou fais écrire le test manquant."
            )
            return 1
        if r.returncode != 0 or not report.exists():
            errors = [ln for ln in output.splitlines() if "ERROR" in ln][:3]
            raise GateError("stryker run a échoué :\n" + "\n".join([*errors, output[-800:]]))
        raw = [
            (path, m)
            for path, f in json.loads(report.read_text())["files"].items()
            for m in f["mutants"]
        ]
    mutants = [
        Mutant(
            path,
            m["location"]["start"]["line"],
            f"{m['mutatorName']} → {m.get('replacement', '')!r}",
            STRYKER_STATUS[m["status"]],
        )
        for path, m in raw
        if m["status"] in STRYKER_STATUS
    ]
    return conclude(mutants, len(raw) - len(mutants), threshold, time.monotonic() - start)


# ── backend : mutmut ─────────────────────────────────────────────────────────


def mutmut_scope(mutmut: list[str], work: Path, files: list[str]) -> dict[str, dict[str, list[int]]] | None:
    """{fichier: {mutant: [première ligne, dernière ligne]}} AVANT toute exécution,
    ou None si le repérage n'est pas possible (la gate filtrera après coup)."""
    if mutmut[-2:] != ["-m", "mutmut"]:
        return None
    r = run([*mutmut[:-2], str(HERE / "mutmut_scope.py"), *files], work, 300)
    try:
        scope = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else None
    except (ValueError, IndexError):
        scope = None
    return scope if isinstance(scope, dict) else None


def no_coverage_args(work: Path) -> list[str]:
    """`--no-cov` si la configuration pytest du projet active pytest-cov.

    Mesurer la couverture pour chaque mutant ne sert à rien, coûte cher (constaté :
    7 s par mutant au lieu de 0,1 s) et rend le verdict instable : les mutants
    tournent en parallèle dans le même dossier et s'y disputent les rapports.
    """
    for name in ("pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"):
        try:
            if "--cov" in (work / name).read_text(errors="ignore"):
                return ["--no-cov"]
        except OSError:
            pass
    return []


def on_added(span: list[int], added: set[int]) -> bool:
    """Le mutant modifie-t-il du code d'une ligne ajoutée ? `span` = lignes source
    du code muté, la première et la dernière en tête et en queue."""
    return any(n in added for n in range(span[0], span[-1] + 1))


def read_mutmut_results(work: Path, files: list[str], added: dict[str, set[int]]) -> list[tuple[str, str, int, object]]:
    """(fichier, mutant, ligne, code de sortie) des mutants du périmètre, lus dans
    les fichiers `.meta` de mutmut."""
    out = []
    for f in files:
        meta = work / "mutants" / (f + ".meta")
        try:
            data = json.loads(meta.read_text())
            spans, codes = data["source_span_by_key"], data["exit_code_by_key"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise GateError(
                f"résultats de mutmut illisibles pour {f} ({type(e).__name__}) — "
                "format attendu : mutmut 3.10 (`source_span_by_key` dans mutants/*.meta)"
            ) from None
        out += [
            (f, name, span[0], codes.get(name))
            for name, span in spans.items()
            # [ligne, colonne, ligne, colonne] : première et dernière ligne aux rangs 0 et 2
            if on_added([span[0], span[2]], added.get(f, set()))
        ]
    return out


def describe_mutmut(mutmut: list[str], work: Path, name: str) -> str:
    """La mutation en clair, tirée du diff de `mutmut show` : `avant` → `après`."""
    try:
        r = run([*mutmut, "show", name], work, 120)
    except GateError:
        return name
    old = [ln[1:].strip() for ln in r.stdout.splitlines() if ln.startswith("-") and not ln.startswith("---")]
    new = [ln[1:].strip() for ln in r.stdout.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
    if r.returncode != 0 or not (old or new):
        return name
    return f"`{' ⏎ '.join(old)}` → `{' ⏎ '.join(new)}`"


def mutate_back(cfg: Config, base: str, threshold: float, extra_tests: list[str] | None = None) -> int:
    start = time.monotonic()
    lane = cfg.lane("backend")
    files = src_files(cfg, base, "backend")
    added = {f: lg for f, lg in added_lines(cfg, base, "backend").items() if f in files}
    files = [f for f in files if added.get(f)]
    if not files:
        print(f"OK   aucune ligne backend ajoutée depuis {base[:8]} — rien à muter")
        return 0
    real = cfg.lane_dir("backend")
    if not (real / "pyproject.toml").exists():
        raise GateError(f"{lane.dir}/pyproject.toml absent : mutmut n'a pas de configuration à lire")
    also = cfg.list("MUTATION_ALSO_COPY")  # données que les tests lisent hors de src/ et tests/
    mutmut = cfg.tool("mutmut", "backend")
    with tempdir(cfg, "agentik-mutmut-") as tmp:
        work = Path(tmp) / "backend"
        shutil.copytree(real, work, ignore=COPY_IGNORE, symlinks=True)
        scope = mutmut_scope(mutmut, work, files)
        names = None
        if scope is not None:
            names = [n for f in files for n, span in scope.get(f, {}).items() if on_added(span, added[f])]
            if not names:
                return conclude([], 0, threshold, time.monotonic() - start)
        tests = tests_to_run(cfg, "backend", base, extra_tests or [])
        quiet = no_coverage_args(work)
        with (work / "pyproject.toml").open("a") as f:
            f.write(
                "\n\n[tool.mutmut]\n"
                f'source_paths = ["{lane.src}"]\n'
                f"only_mutate = {json.dumps(files)}\n"
                f"pytest_add_cli_args_test_selection = {json.dumps(tests)}\n"
                + (f"pytest_add_cli_args = {json.dumps(quiet)}\n" if quiet else "")
                + (f"also_copy = {json.dumps(list(also))}\n" if also else "")
            )
        print(
            f"→ mutation backend : {', '.join(files)} ; "
            + (
                f"{len(names)} mutant(s) sur les lignes ajoutées"
                if names is not None
                else "repérage des lignes indisponible, tous les mutants de ces fichiers sont exécutés puis filtrés"
            )
            + f" ; tests : {', '.join(tests)}"
        )
        r = run([*mutmut, "run", *(names or [])], work, int(cfg.number("MUTATION_TIMEOUT", 1800)))
        output = r.stdout + r.stderr
        # Les tests lancés n'exécutent AUCUNE fonction des fichiers mutés : mutmut
        # s'arrête avant de juger. C'est un verdict (tout est non couvert), pas une panne.
        nothing_covered = r.returncode != 0 and MUTMUT_NOTHING_COVERED in output
        if r.returncode != 0 and not nothing_covered:
            raise GateError(f"mutmut run a échoué (code {r.returncode}) :\n{output[-800:]}")
        results = read_mutmut_results(work, files, added)
        mutants, missed, others = [], [], 0
        for f, name, line, code in results:
            code = 33 if nothing_covered and code is None else code
            if code in MUTMUT_DETECTED:
                mutants.append(Mutant(f, line, name, "détecté"))
            elif code in MUTMUT_SURVIVED or code in MUTMUT_NO_TESTS:
                missed.append((f, name, line, "survivant" if code in MUTMUT_SURVIVED else "non couvert"))
            else:
                others += 1
        missed.sort(key=lambda m: (m[0], m[2]))
        with ThreadPoolExecutor(max_workers=8) as pool:
            texts = list(pool.map(lambda m: describe_mutmut(mutmut, work, m[1]), missed[:LISTED]))
        texts += [m[1] for m in missed[LISTED:]]
        mutants += [Mutant(f, line, what, status) for (f, _, line, status), what in zip(missed, texts)]
    return conclude(mutants, others, threshold, time.monotonic() - start)


def main(argv: list[str] | None = None) -> int:
    p = parser(__doc__, lane=True)
    p.add_argument(
        "--tests", action="append", default=[], metavar="CHEMIN",
        help="fichier ou dossier de tests à lancer en plus de ceux du changement "
        "(répétable, relatif à la racine du projet)",
    )
    args = p.parse_args(argv)
    cfg = load()
    threshold = cfg.seuil("mutation")
    base = resolve_base(cfg, args.base)
    return (mutate_front if args.lane == "frontend" else mutate_back)(cfg, base, threshold, args.tests)


if __name__ == "__main__":
    sys.exit(main_guarded(main))
