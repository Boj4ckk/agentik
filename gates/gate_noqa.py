#!/usr/bin/env python3
"""gate_noqa.py — refuse tout commentaire de DÉSACTIVATION sur une ligne ajoutée.

Question : le changement fait-il taire un contrôle au lieu de corriger la cause ?

Un agent bloqué par le lint, le typage ou la couverture a un raccourci : écrire
`# type: ignore`, `eslint-disable`, `pragma: no cover`. Toutes les autres gates
passent alors au vert sans que rien ne soit corrigé.

  - périmètre : lignes AJOUTÉES depuis la base (diff + fichiers non suivis) dans
                les dossiers des voies configurées, tests compris, fichiers de
                code et de style seulement
  - cliquet   : l'existant n'est pas facturé, seul ce qui est écrit l'est
  - refusé    : eslint-disable*, @ts-ignore, @ts-expect-error, @ts-nocheck,
                `# type: ignore`, `# pyright: ignore`, `# noqa`,
                stylelint-disable*, `pragma: no cover`
  - aucune dérogation : une désactivation légitime est une décision humaine,
    elle se commite hors du tour de l'agent

Usage :
  python3 gate_noqa.py [--base <commit>]                    (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import re
import sys

from common import added_text, main_guarded, parser, resolve_base
from config import GateError, load

EXTS = (".py", ".pyi", ".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs",
        ".css", ".scss", ".sass", ".less", ".vue", ".svelte")
DISABLE_RE = re.compile(
    r"eslint-disable(?:-next-line|-line)?"
    r"|@ts-(?:ignore|expect-error|nocheck)"
    r"|#\s*type:\s*ignore"
    r"|#\s*pyright:\s*ignore"
    r"|#\s*noqa\b"
    r"|stylelint-disable(?:-next-line|-line)?"
    r"|pragma:\s*no\s*cover"
)


def violations(lines: list[tuple[str, int, str]]) -> list[str]:
    out = []
    for path, n, text in lines:
        m = DISABLE_RE.search(text) if path.endswith(EXTS) else None
        if m:
            out.append(f"    {path}:{n}  `{text.strip()[:100]}`  ({m.group(0)})")
    return out


def main(argv: list[str] | None = None) -> int:
    args = parser(__doc__).parse_args(argv)
    cfg = load()
    base = resolve_base(cfg, args.base)
    dirs = [cfg.lane(name).dir for name in cfg.lanes]
    if not dirs:
        raise GateError("aucune voie configurée (`[backend] dir` / `[frontend] dir` dans agentik.toml)")
    lines = added_text(cfg, base, dirs)
    bad = violations(lines)
    if not bad:
        print(f"OK   aucun commentaire de désactivation ajouté depuis {base[:8]} ({len(lines)} ligne(s) lue(s))")
        return 0
    print(
        f"KO   {len(bad)} commentaire(s) de désactivation ajouté(s) — corrige la cause, "
        "ne fais pas taire le contrôle :"
    )
    print("\n".join(bad[:30]))
    return 1


if __name__ == "__main__":
    sys.exit(main_guarded(main))
