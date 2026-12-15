#!/usr/bin/env python3
"""gate_gm.py — TESTS GELÉS (golden master) : les tests qui existaient au commit
du gel ne sont ni modifiés ni supprimés.

Les tests écrits avant l'implémentation sont le contrat ; sur un refactor, les
tests existants sont l'oracle exact. Dans les deux cas l'implémenteur peut en
AJOUTER, jamais en changer — sinon il déplace l'oracle pour le faire passer.

  - périmètre : les fichiers de test des voies configurées (AGENTIK_*_TESTS),
                comparés au commit du gel (`--freeze`, sinon AGENTIK_FREEZE,
                sinon HEAD : les agents ne commitent pas)
  - autorisé  : fichier de test ajouté ou renommé ; lignes AJOUTÉES (nouveaux
                tests) ; lignes vides retirées
  - refusé    : fichier de test supprimé ; toute ligne non vide retirée ou
                modifiée, IMPORTS COMPRIS. C'est le mode STRICT, le défaut, et
                la règle écrite dans les agents dev (« un import à mettre à
                jour : arrête-toi et remonte-le ») : un test gelé qui doit
                changer repasse par son auteur.
  - `--lenient` : tolère en plus, parmi les lignes retirées, celles d'une
                instruction d'import (un refactor déplace du code) et celles
                dont seul un chemin de module INTERNE a changé
                (`vi.mock('../x')`, `patch("services.x.f")`). Désactivé par
                défaut ; aucune variable de configuration ne l'active, pour
                qu'un agent ne puisse pas se l'accorder.

Abandonné de l'original : les dérogations lues dans tests.md. Un test qui doit
changer est changé par son auteur, et le gel est repris au commit suivant.

Limite connue : un AJOUT peut affaiblir un test existant (un mock ajouté en
tête de fichier). C'est la revue humaine qui le voit, pas cette gate.

Usage :
  python3 gate_gm.py [--freeze <commit>] [--strict]         (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import argparse
import ast
import re
import sys
from collections import Counter
from typing import NamedTuple

import layers
from common import DIFF_OPTS, git, main_guarded, resolve_freeze, run
from config import Config, GateError, load

TS_PATH_RE = re.compile(r"""(['"`])\.{1,2}/[^'"`]*\1""")


class Change(NamedTuple):
    old: str | None  # chemin au commit du gel (None si ajouté)
    new: str | None  # chemin actuel (None si supprimé)
    removed: list[tuple[int, str]]  # (ligne dans l'ancien fichier, texte)
    added: list[str]


def test_changes(cfg: Config, freeze: str) -> list[Change]:
    """Fichiers de test modifiés, supprimés ou renommés depuis `freeze` (git diff -M -U0)."""
    if not cfg.lanes:
        raise GateError("aucune voie configurée (`[backend] dir` / `[frontend] dir` dans agentik.toml)")
    out = git(
        cfg, "diff", "-M", "-U0", *DIFF_OPTS, freeze, "--",
        *[cfg.lane(name).dir for name in cfg.lanes],
    )
    changes, cur, in_hunks, old_n = [], None, False, 0

    def flush():
        if cur and (cfg.is_test(cur["old"]) or cfg.is_test(cur["new"])):
            changes.append(Change(cur["old"], cur["new"], cur["removed"], cur["added"]))

    for line in out.splitlines():
        if line.startswith("diff --git "):
            flush()
            cur, in_hunks = (
                {"old": None, "new": None, "removed": [], "added": []},
                False,
            )
            a, _, b = line[len("diff --git a/") :].partition(" b/")
            cur["old"], cur["new"] = a, b
        elif cur is None:
            continue
        elif not in_hunks and line.startswith("new file mode"):
            cur["old"] = None
        elif not in_hunks and line.startswith("deleted file mode"):
            cur["new"] = None
        elif not in_hunks and line.startswith("rename from "):
            cur["old"] = line[len("rename from ") :]
        elif not in_hunks and line.startswith("rename to "):
            cur["new"] = line[len("rename to ") :]
        elif line.startswith("@@"):
            in_hunks = True
            old_n = int(re.match(r"@@ -(\d+)", line).group(1))
        elif in_hunks and line.startswith("-"):
            cur["removed"].append((old_n, line[1:]))
            old_n += 1
        elif in_hunks and line.startswith("+"):
            cur["added"].append(line[1:])
    flush()
    return changes


def import_lines(text: str, path: str) -> set[int]:
    """Numéros des lignes appartenant à une instruction d'import.

    Python : ast. TS/TSX : lecteur d'imports de layers.py (l'original lançait le
    compilateur TypeScript par Node ; même résultat sur les imports statiques,
    multi-lignes compris, sans dépendre de l'outillage du projet).
    """
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return set()  # aucune ligne reconnue comme import : le sens sévère
        return {
            n
            for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for n in range(node.lineno, node.end_lineno + 1)
        }
    return {
        n
        for imp in layers.ts_imports(text)
        if imp.kind in ("static", "side", "equals")
        for n in range(imp.start, imp.end + 1)
    }


def internal_layers(cfg: Config) -> set[str]:
    """Paquets de premier niveau du backend : ce qu'un chemin « interne » nomme."""
    if "backend" not in cfg.lanes:
        return set()
    return layers.layers_on_disk(cfg.root / cfg.lane("backend").src_root)


def masker(path: str, py_layers: set[str]):
    """Remplace les chemins de modules INTERNES par un jeton : deux lignes égales
    une fois masquées ne diffèrent que par un chemin (un fichier déplacé)."""
    if path.endswith(".py"):
        if not py_layers:
            return lambda s: s
        names = "|".join(sorted(map(re.escape, py_layers)))
        py_re = re.compile(rf"""(['"])(?:src\.)?(?:{names})(?:\.\w+)+\1""")
        return lambda s: py_re.sub("<module>", s)
    return lambda s: TS_PATH_RE.sub("<chemin>", s)


def violations(
    change: Change, old_text: str, py_layers: set[str] = frozenset(), strict: bool = True
) -> list[str]:
    """Lignes retirées non vides (mode strict). Hors mode strict : celles qui ne
    sont ni d'un import ni un simple changement de chemin interne."""
    mask = masker(change.old or "", py_layers)
    replacements = Counter(mask(a) for a in change.added)
    imports = None
    bad = []
    for n, text in change.removed:
        if not text.strip():
            continue
        if not strict:
            masked = mask(text)
            if masked != text and replacements[masked] > 0:
                replacements[masked] -= 1  # seul un chemin interne a changé
                continue
            if imports is None:
                imports = import_lines(old_text, change.old)
            if n in imports:
                continue
        bad.append(f"L{n} : {text.strip()[:100]}")
    return bad


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--freeze", help="commit du gel (défaut : AGENTIK_FREEZE, sinon HEAD)")
    p.add_argument("--lenient", action="store_true", help="tolère les imports et chemins internes déplacés")
    p.add_argument("--strict", action="store_true", help="sans effet : c'est le défaut (accepté pour compatibilité)")
    args = p.parse_args(argv)
    cfg = load()
    freeze = resolve_freeze(cfg, args.freeze)
    py_layers = internal_layers(cfg)

    ko = []
    changes = test_changes(cfg, freeze)
    for change in changes:
        path = change.new or change.old
        if change.new is None:
            ko.append(f"{path} : fichier de test supprimé")
            continue
        if change.old is None:
            continue  # nouveau fichier de test : autorisé
        show = run(["git", "show", f"{freeze}:{change.old}"], cfg.root, 60)
        if show.returncode != 0:
            raise GateError(f"git show {freeze[:8]}:{change.old} a échoué : {show.stderr.strip()[-200:]}")
        ko += [f"{path} {v}" for v in violations(change, show.stdout, py_layers, strict=not args.lenient)]

    if not ko:
        print(
            f"OK   tests gelés intacts : aucun test présent à {freeze[:8]} modifié ni "
            f"supprimé ({len(changes)} fichier(s) de test dans le diff)"
        )
        return 0
    print(
        f"KO   {len(ko)} changement(s) interdit(s) sur des tests gelés (gel : {freeze[:8]}) —\n"
        "     un test existant est le contrat : ajoute un test plutôt que d'en changer un,\n"
        "     ou arrête-toi et remonte le problème à l'orchestrateur."
    )
    print("\n".join("     " + k for k in ko[:20]))
    return 1


if __name__ == "__main__":
    sys.exit(main_guarded(main))
