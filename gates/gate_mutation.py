#!/usr/bin/env python3
"""gate_mutation.py — gate de MUTATION : les tests détectent-ils un changement de
comportement du code touché ?

Un mutant qui survit = un test exécute ce code sans vérifier ce qu'il produit.
Il désigne un test trop faible, pas un défaut du code.

  - backend  : mutmut (≥ 3.10 : `source_paths`, `only_mutate`), sur les FICHIERS
               source touchés depuis la base. Score : tués / total.
               mutmut tourne dans une COPIE jetable du dossier backend (hors du
               projet) : l'original écrivait `[tool.mutmut]` dans le
               pyproject.toml du projet, le retirait ensuite, et laissait
               `mutants/` sur place — deux agents s'y seraient marché dessus.
  - frontend : Stryker (lanceur vitest), sur les LIGNES AJOUTÉES des fonctions
               touchées — muter la fonction entière ferait payer sa dette au
               changement. Score : détectés (tués + délai) / (détectés +
               survivants + non couverts). Stryker tourne dans le projet (son bac
               à sable `.stryker-tmp` y est créé puis supprimé).
  - seuil    : AGENTIK_SEUIL_MUTATION (défaut 50 %)
  - tests    : AGENTIK_MUTATION_TESTS (backend, relatif au dossier backend ;
               défaut `tests`)
  - données  : AGENTIK_MUTATION_ALSO_COPY (backend : dossiers que les tests lisent
               hors des sources et des tests, séparés par des virgules)
  - délai    : AGENTIK_MUTATION_TIMEOUT (défaut 1800 s) ; dépassé = la gate n'a
               pas pu tourner (code 2), jamais un succès

Asymétrie héritée de l'original : le backend mute des fichiers entiers, le
frontend seulement les lignes ajoutées.

Usage :
  python3 gate_mutation.py [--base <commit>] backend|frontend   (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import json
import shutil
import sys
from pathlib import Path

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
from config import Config, GateError, load

COPY_IGNORE = shutil.ignore_patterns(
    ".venv", "venv", "node_modules", "mutants", "__pycache__", ".git", "htmlcov",
    "build", "dist", ".pytest_cache", ".ruff_cache", ".mypy_cache", "*.egg-info", ".mutmut-cache",
)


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


def verdict(detected: int, total: int, threshold: float, detail: str) -> int:
    score = 100.0 * detected / total
    ok = score >= threshold
    print(
        f"{'OK' if ok else 'KO'}   mutation {score:.1f}% {'≥' if ok else '<'} seuil {threshold:g}% ({detail})"
    )
    return 0 if ok else 1


def mutate_front(cfg: Config, base: str, threshold: float) -> int:
    files = src_files(cfg, base, "frontend")
    added = {f: lg for f, lg in added_lines(cfg, base, "frontend").items() if f in files}
    funcs = touched(functions(cfg, files, "frontend"), added)
    ranges = added_ranges(funcs, added)
    if not ranges:
        print(f"OK   aucune ligne frontend ajoutée dans une fonction depuis {base[:8]} — rien à muter")
        return 0
    with tempdir(cfg, "agentik-stryker-") as tmp:
        report = Path(tmp) / "mutation.json"
        conf = Path(tmp) / "stryker.conf.json"
        conf.write_text(
            json.dumps(
                {
                    "testRunner": "vitest",
                    "mutate": ranges,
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
        print(f"→ mutation ({len(funcs)} fonction(s) frontend touchée(s), {len(ranges)} plage(s))")
        r = run(
            [*cfg.tool("stryker", "frontend"), "run", str(conf)],
            cfg.lane_dir("frontend"),
            int(cfg.number("MUTATION_TIMEOUT", 1800)),
        )
        if r.returncode != 0 or not report.exists():
            raise GateError(f"stryker run a échoué :\n{(r.stdout + r.stderr)[-800:]}")
        mutants = [
            (path, m)
            for path, f in json.loads(report.read_text())["files"].items()
            for m in f["mutants"]
        ]
    detected = [x for x in mutants if x[1]["status"] in ("Killed", "Timeout")]
    undetected = [x for x in mutants if x[1]["status"] in ("Survived", "NoCoverage")]
    total = len(detected) + len(undetected)
    if total == 0:
        # Au delta, c'est le cas COURANT : les lignes écrites peuvent être une
        # annotation de type, une accolade — rien que les tests auraient pu détecter.
        print("OK   aucun mutant sur les lignes ajoutées — rien à muter")
        return 0
    rc = verdict(len(detected), total, threshold, f"{len(detected)}/{total} détectés, {len(undetected)} non détectés")
    if rc:
        print("     mutants non détectés — un test exécute ce code sans vérifier ce qu'il produit :")
        for path, m in undetected[:15]:
            line = m["location"]["start"]["line"]
            print(f"     {path}:{line} {m['mutatorName']} → {m.get('replacement', '')!r} ({m['status']})")
    return rc


def mutate_back(cfg: Config, base: str, threshold: float) -> int:
    lane = cfg.lane("backend")
    files = src_files(cfg, base, "backend")
    if not files:
        print(f"OK   aucun fichier backend touché depuis {base[:8]} — rien à muter")
        return 0
    real = cfg.lane_dir("backend")
    if not (real / "pyproject.toml").exists():
        raise GateError(f"{lane.dir}/pyproject.toml absent : mutmut n'a pas de configuration à lire")
    tests = cfg.get("MUTATION_TESTS", "tests")
    also = cfg.list("MUTATION_ALSO_COPY")  # données que les tests lisent hors de src/ et tests/
    with tempdir(cfg, "agentik-mutmut-") as tmp:
        work = Path(tmp) / "backend"
        shutil.copytree(real, work, ignore=COPY_IGNORE, symlinks=True)
        with (work / "pyproject.toml").open("a") as f:
            f.write(
                "\n\n[tool.mutmut]\n"
                f'source_paths = ["{lane.src}"]\n'
                f"only_mutate = {json.dumps(files)}\n"
                f"pytest_add_cli_args_test_selection = {json.dumps(tests.split())}\n"
                + (f"also_copy = {json.dumps(list(also))}\n" if also else "")
            )
        print(f"→ mutation ({len(files)} fichier(s) : {', '.join(files)})")
        mutmut = cfg.tool("mutmut", "backend")
        r = run([*mutmut, "run"], work, int(cfg.number("MUTATION_TIMEOUT", 1800)))
        tail = (r.stdout + r.stderr)[-800:]
        if r.returncode != 0:
            raise GateError(f"mutmut run a échoué (code {r.returncode}) :\n{tail}")
        run([*mutmut, "export-cicd-stats"], work, 120)
        stats_file = work / "mutants" / "mutmut-cicd-stats.json"
        if not stats_file.exists():
            raise GateError(f"mutmut n'a pas produit de statistiques :\n{tail}")
        stats = json.loads(stats_file.read_text())
    total, killed = stats.get("total", 0), stats.get("killed", 0)
    if total == 0:
        raise GateError("aucun mutant généré alors que des fichiers sont touchés (périmètre vide ?)")
    return verdict(
        killed, total, threshold,
        f"{killed}/{total} tués, {stats.get('survived', 0)} survivants, {stats.get('no_tests', 0)} non couverts",
    )


def main(argv: list[str] | None = None) -> int:
    args = parser(__doc__, lane=True).parse_args(argv)
    cfg = load()
    threshold = cfg.seuil("mutation")
    base = resolve_base(cfg, args.base)
    return (mutate_front if args.lane == "frontend" else mutate_back)(cfg, base, threshold)


if __name__ == "__main__":
    sys.exit(main_guarded(main))
