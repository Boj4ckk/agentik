#!/usr/bin/env python3
"""gate_risk.py — suite verte, couverture du diff et risque (CRAP) d'une voie,
en UNE exécution des tests.

Réunit `gate_crap.py` (backend) et `gate_front.py` (frontend) de HiLite : les deux
faisaient la même chose avec deux lanceurs de tests. Trois contrôles, un seul
rapport de couverture :

  1. RÉGRESSION — la suite de la voie est verte.
  2. COUVERTURE DU DIFF — par fichier, les lignes AJOUTÉES depuis la base et
     exécutables sont couvertes ≥ AGENTIK_SEUIL_COUVERTURE (défaut 70 %).
     Un fichier qu'aucun test n'importe compte pour 0 %, pas pour « non mesurable ».
  3. RISQUE AU DELTA (common.delta_risk) — une fonction NOUVELLE est jugée au
     CRAP (complexité² × (1 − couverture)³ + complexité ≤ AGENTIK_SEUIL_CRAP,
     défaut 30) ; une fonction EXISTANTE, sur la couverture de ses seules LIGNES
     AJOUTÉES, sa dette de complexité étant gelée. Attrape ce que (2) rate : une
     fonction jamais testée dans un fichier par ailleurs couvert.

La complexité seule (« trop complexe, même testée ») est gate_cx, qui ne lance
aucun test.

Pourquoi le DIFF et pas le fichier : un périmètre contient des fichiers de 3 000
lignes portant de la dette que le changement ne touche pas. Une gate rouge pour
des raisons étrangères au changement est une gate qu'on désactive.

La commande de test vient de la configuration (AGENTIK_<VOIE>_TEST_CMD, voir
config.TOOLS). Son contrat : lancer la suite une fois, sortir en 0 si elle est
verte, laisser `coverage.json` (coverage.py) ou `lcov.info` dans `{out}`. Tout ce
qu'elle écrit de mesuré va dans un dossier temporaire propre à l'exécution.

Abandonné de l'original : le périmètre déclaré dans plan.md et le contrôle
« fichier hors périmètre », les seuils et la dérogation lus dans tests.md, le
plancher de couverture qui allait avec.

Usage :
  python3 gate_risk.py [--base <commit>] backend|frontend   (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import os
import sys
from pathlib import Path

from common import (
    added_lines,
    delta_risk,
    main_guarded,
    parser,
    read_coverage_json,
    read_lcov,
    resolve_base,
    run,
    src_files,
    tempdir,
    with_baseline,
)
from config import Config, GateError, load, where

Hits = dict[str, dict[int, int]]


def run_suite(cfg: Config, lane: str, out: Path) -> tuple[bool, str]:
    """Lance la suite de la voie une fois. (verte ?, fin de sa sortie)."""
    cmd = cfg.tool(f"{lane}_test", lane, out=str(out))
    # `.coverage` (données brutes de coverage.py) hors du projet : deux exécutions
    # simultanées dans le même dossier se corrompraient l'une l'autre.
    env = {**os.environ, "COVERAGE_FILE": str(out / ".coverage")}
    r = run(cmd, cfg.lane_dir(lane), int(cfg.number("TEST_TIMEOUT", 1800)), env=env)
    return r.returncode == 0, (r.stdout + r.stderr).strip()[-1500:]


def read_report(cfg: Config, lane: str, out: Path) -> Hits:
    lane_dir = cfg.lane_dir(lane)
    if (out / "coverage.json").is_file():
        return read_coverage_json(out / "coverage.json", lane_dir, cfg.root)
    if (out / "lcov.info").is_file():
        return read_lcov(out / "lcov.info", lane_dir)
    raise GateError(
        f"la commande de test {lane} n'a laissé ni coverage.json ni lcov.info dans "
        f"son dossier de sortie — vérifie {where(lane.upper() + '_TEST_CMD')} (joker {{out}})"
    )


def diff_coverage(touchees: dict[str, set[int]], hits: Hits, seuil: float) -> list[str]:
    """Fichiers dont les lignes ajoutées exécutables sont couvertes sous le seuil."""
    manquants = []
    for f, lignes in sorted(touchees.items()):
        h = hits.get(f)
        # Absent du rapport = aucun test ne l'importe. C'est 0 %, pas « non
        # mesurable » : sans ça, ne PAS tester un module est plus sûr que le
        # tester mal.
        if h is None:
            if seuil > 0 and lignes:
                manquants.append(f"{f} 0% — aucun test ne l'importe")
            continue
        # seules les lignes exécutables comptent : le rapport ignore types,
        # imports de type, accolades — les inclure ferait mentir le pourcentage.
        exe = [n for n in lignes if n in h]
        if not exe:
            continue
        pct = sum(1 for n in exe if h[n] > 0) / len(exe) * 100
        if pct < seuil:
            manquants.append(f"{f} {pct:.0f}% < {seuil:.0f}% ({len(exe)} lignes)")
    return manquants


def judge(cfg: Config, lane: str, base: str, hits: Hits) -> int:
    """Contrôles 2 et 3 sur un rapport de couverture déjà lu."""
    seuil_cov, seuil_crap = cfg.seuil("couverture"), cfg.seuil("crap")
    files = src_files(cfg, base, lane)
    touchees = {f: lg for f, lg in added_lines(cfg, base, lane).items() if f in files}
    if not any(touchees.values()):
        print(f"OK   aucune ligne {lane} ajoutée depuis {base[:8]} — rien à mesurer")
        return 0

    manquants = diff_coverage(touchees, hits, seuil_cov)
    if manquants:
        print("KO   couverture du diff sous le seuil :\n     " + "\n     ".join(manquants))
        return 1
    print(f"OK   diff couvert ≥ {seuil_cov:.0f}% sur {len(touchees)} fichier(s)")

    risques = []
    pairs = with_baseline(cfg, files, lane, base)
    for f, base_cx in pairs:
        raison = delta_risk(
            f, base_cx, touchees.get(f.path, set()), hits.get(f.path), seuil_crap, seuil_cov
        )
        if raison:
            risques.append(f"{f.path}:{f.start} {f.name} → {raison}")
    if risques:
        print(
            "KO   risque sur les fonctions touchées — à découper ou mieux tester :\n     "
            + "\n     ".join(risques)
        )
        return 1
    print(f"OK   fonctions touchées sans risque ({len(pairs)} mesurée(s) : CRAP neuf, lignes ajoutées testées)")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser(__doc__, lane=True).parse_args(argv)
    lane = args.lane
    cfg = load()
    base = resolve_base(cfg, args.base)
    cfg.lane(lane)
    with tempdir(cfg, f"agentik-{lane}-") as tmp:
        out = Path(tmp)
        verte, tail = run_suite(cfg, lane, out)
        if not verte:
            print(f"KO   suite {lane} rouge — régression, ou test du contrat non rempli :\n{tail}")
            return 1
        print(f"OK   suite {lane} verte")
        hits = read_report(cfg, lane, out)
    return judge(cfg, lane, base, hits)


if __name__ == "__main__":
    sys.exit(main_guarded(main))
