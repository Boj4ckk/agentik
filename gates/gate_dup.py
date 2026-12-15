#!/usr/bin/env python3
"""gate_dup.py — gate de DUPLICATION, toutes les voies en une passe.

Question : le changement a-t-il introduit du code copié-collé ?

C'est le signal n°1 de code écrit par un LLM : ne voyant pas toujours
l'existant, il recopie au lieu de factoriser. Aucune autre gate ne l'attrape —
un clone est peu complexe, bien typé et couvert par les tests de son original.

Moteur : jscpd (≥ 5.2, pour `--baseline-from-ref`). Empreinte glissante de
`min-tokens` tokens sur le flux tokenisé, donc insensible au reformatage et aux
commentaires. Détecte le type-1 (copie littérale) et le type-2 (identifiants et
littéraux renommés).

  Limite connue : le type-3 (copie paraphrasée, lignes réordonnées, condition
  insérée) échappe à la détection par tokens. C'est la revue humaine qui le voit.

  - périmètre : les dossiers de sources de TOUTES les voies configurées — un
                clone n'existe pas dans un fichier, il existe ENTRE deux. Les
                tests sont exclus : la répétition arrange/act/assert y est légitime.
  - cliquet   : `--baseline-from-ref <base>` rescanne l'arbre du commit de base
                et marque `isNew` les clones absents de celui-ci. Les clones
                préexistants ne sont donc pas facturés au changement.
  - seuil     : AGENTIK_SEUIL_DUPLICATION ; défaut 0
  - échoue si le nombre de clones NOUVEAUX dépasse ce seuil, ou si jscpd ne
    tourne pas (l'original passait avec un WARN)

Outil : AGENTIK_JSCPD_CMD ; à défaut le jscpd installé dans le frontend du
projet, sinon `npx jscpd@<version fixée>`.

Usage :
  python3 gate_dup.py [--base <commit>]                     (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import json
import shlex
import sys
from pathlib import Path

from common import main_guarded, parser, resolve_base, run, tempdir
from config import Config, GateError, load

MIN_TOKENS = 50  # défaut jscpd ; en deçà, les fragments fortuits dominent
JSCPD_PINNED = "npx --yes jscpd@5.2.0"
FORMATS = {".py": ["python"], ".ts": ["typescript"], ".tsx": ["tsx"]}
IGNORE = ["**/node_modules/**", "**/__pycache__/**", "**/*.egg-info/**"]


def jscpd_cmd(cfg: Config) -> list[str]:
    explicit = cfg.get("JSCPD_CMD")
    if explicit:
        return shlex.split(explicit)
    for lane in cfg.lanes.values():
        local = cfg.root / lane.dir / "node_modules" / ".bin" / "jscpd"
        if local.exists():
            return [str(local)]
    return shlex.split(JSCPD_PINNED)


def scan_roots(cfg: Config) -> dict[str, str]:
    """{format jscpd: dossier de sources} — jscpd nomme les fichiers relativement
    à leur racine de scan, le format dit donc de quelle voie vient un clone."""
    out = {}
    for name in cfg.lanes:
        lane = cfg.lane(name)
        for ext in lane.exts:
            for fmt in FORMATS[ext]:
                out[fmt] = lane.src_root
    return out


def new_clones(cfg: Config, base: str) -> list[dict]:
    """Clones absents de l'arbre de `base`. GateError si jscpd ne produit rien."""
    roots = scan_roots(cfg)
    if not roots:
        raise GateError("aucune voie configurée (`[backend] dir` / `[frontend] dir` dans agentik.toml)")
    ignore = IGNORE + [
        "**/" + pat for lane in cfg.lanes.values() for pat in lane.tests
    ]
    with tempdir(cfg) as tmp:
        r = run(
            [
                *jscpd_cmd(cfg),
                *sorted(set(roots.values())),
                "--min-tokens",
                str(MIN_TOKENS),
                "--format",
                ",".join(roots),
                "--ignore",
                ",".join(ignore),
                "--baseline-from-ref",
                base,
                "--reporters",
                "json",
                "--output",
                tmp,
                "--no-colors",
            ],
            cfg.root,
            600,
        )
        report = Path(tmp) / "jscpd-report.json"
        if not report.exists():
            raise GateError(
                "jscpd n'a produit aucun rapport : " + (r.stdout + r.stderr).strip()[-300:]
            )
        try:
            data = json.loads(report.read_text())
        except json.JSONDecodeError as e:
            raise GateError(f"rapport jscpd illisible : {e}") from None
    return [d for d in data.get("duplicates", []) if d.get("isNew")]


def describe(d: dict, roots: dict[str, str]) -> str:
    root = roots.get(d.get("format", ""), "")
    a, b = d["firstFile"], d["secondFile"]

    def loc(f):
        return f"{root}/{f['name']}:{f['start']}" if root else f"{f['name']}:{f['start']}"

    kind = "" if d.get("kind") == "exact" else f" [{d.get('kind')}]"
    return f"    {loc(a)} ≡ {loc(b)} ({d['lines']} lignes){kind}"


def main(argv: list[str] | None = None) -> int:
    args = parser(__doc__).parse_args(argv)
    cfg = load()
    seuil = int(cfg.seuil("duplication"))
    base = resolve_base(cfg, args.base)
    clones = new_clones(cfg, base)

    n = len(clones)
    if n <= seuil:
        print(f"OK   {n} clone(s) nouveau(x) ≤ seuil {seuil} (vs {base[:8]})")
        return 0
    print(
        f"KO   {n} clone(s) nouveau(x) > seuil {seuil} (vs {base[:8]}) — "
        "factorise plutôt que de recopier :"
    )
    roots = scan_roots(cfg)
    print("\n".join(describe(d, roots) for d in clones[:10]))
    if n > 10:
        print(f"    … et {n - 10} autre(s)")
    return 1


if __name__ == "__main__":
    sys.exit(main_guarded(main))
