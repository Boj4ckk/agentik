#!/usr/bin/env python3
"""gate_cx.py — gate de COMPLEXITÉ CYCLOMATIQUE, voie backend ou frontend.

Question : le changement rend-il le code plus complexe qu'il ne l'a trouvé ?
Indépendante des tests — c'est `delta_risk` (gate_crap / gate_front) qui pondère
la complexité par la couverture.

CLIQUET, pas audit. Deux régimes, parce qu'une fonction neuve et une fonction
legacy n'engagent pas la même chose :

  - fonction NOUVELLE  → doit respecter le seuil : sur du code neuf, découper est
                         gratuit ;
  - fonction EXISTANTE → ne doit pas dépasser max(seuil, sa complexité au commit
                         de base) : sa dette antérieure est GELÉE, pas facturée au
                         changement, et une amélioration passe même si elle reste
                         au-dessus du seuil (49 → 30 est un OK).

Sans ce cliquet, toucher une ligne d'un composant de 49 de complexité coûte 49 :
le refactor du legacy devient impossible et la gate pousse à contourner.

  - périmètre : fonctions des fichiers source de la voie touchées depuis la base
                (diff + fichiers non suivis, tests exclus)
  - seuil     : AGENTIK_SEUIL_COMPLEXITE ; défaut 10 (McCabe 1976, NIST SP
                500-235 ; radon : note B = 6-10)
  - échoue si UNE fonction nouvelle dépasse le seuil, ou si UNE fonction
    existante est aggravée

La mesure vit dans common.py (radon pour le backend, la règle `complexity`
d'ESLint pour le frontend), partagée avec gate_crap.py et gate_front.py.

Usage :
  python3 gate_cx.py [--base <commit>] backend|frontend     (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import sys

from common import main_guarded, parser, resolve_base, src_files, with_baseline
from config import load


def _ligne(f, base: int | None) -> str:
    """Une ligne de rapport : l'état de base d'abord, c'est lui qui explique le verdict."""
    etat = "nouvelle" if base is None else f"{base} → {f.complexity}"
    return f"    {f.path}:{f.start} {f.name} → complexité {f.complexity} ({etat})"


def main(argv: list[str] | None = None) -> int:
    args = parser(__doc__, lane=True).parse_args(argv)
    lane = args.lane
    cfg = load()
    seuil = cfg.seuil("complexite")
    base = resolve_base(cfg, args.base)

    files = src_files(cfg, base, lane)
    pairs = with_baseline(cfg, files, lane, base) if files else []
    if not pairs:
        print(f"OK   aucune fonction {lane} touchée depuis {base[:8]}")
        return 0

    # Deux régimes, deux causes. Une fonction NOUVELLE doit respecter le seuil :
    # sur du code neuf, le découpage est gratuit. Une fonction EXISTANTE ne doit
    # pas devenir plus complexe qu'au commit de base — sa dette antérieure n'est
    # pas facturée au changement.
    neuves = [(f, b) for f, b in pairs if b is None and f.complexity > seuil]
    aggravees = [
        (f, b) for f, b in pairs if b is not None and f.complexity > max(seuil, b)
    ]
    if not neuves and not aggravees:
        pire = max(pairs, key=lambda x: x[0].complexity)[0]
        print(
            f"OK   complexité maîtrisée sur {len(pairs)} fonction(s) {lane} touchée(s)"
            f" depuis {base[:8]} — pire : {pire.complexity}"
        )
        print("\n".join(_ligne(f, b) for f, b in pairs[:6]))
        return 0

    if neuves:
        print(
            f"KO   {len(neuves)} fonction(s) {lane} nouvelle(s) au-dessus du seuil"
            f" {seuil:g} — à découper :"
        )
        print("\n".join(_ligne(f, b) for f, b in neuves))
    if aggravees:
        print(
            f"KO   {len(aggravees)} fonction(s) {lane} existante(s) aggravée(s) —"
            f" la dette est gelée, pas rouverte :"
        )
        print("\n".join(_ligne(f, b) for f, b in aggravees))
    return 1


if __name__ == "__main__":
    sys.exit(main_guarded(main))
