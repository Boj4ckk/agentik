#!/usr/bin/env python3
"""gate_red.py — TESTS ROUGES : les tests que l'auteur vient d'écrire sont-ils
COLLECTÉS par le lanceur, et EN ÉCHEC sur le code actuel ?

Un test écrit avant l'implémentation ne vaut que s'il échoue aujourd'hui : un
test déjà vert ne prouve rien, un test que le lanceur ne voit pas ne sera
jamais joué, et un test qui casse à la collecte (faute de frappe, fixture)
échoue pour la mauvaise raison. Une fois gelé, aucun de ces défauts ne peut
plus être corrigé par l'implémenteur.

  - périmètre : les fichiers de test (AGENTIK_*_TESTS) ajoutés ou modifiés
                depuis le commit du gel (`--freeze`, sinon AGENTIK_FREEZE, sinon
                HEAD), fichiers non suivis compris. Chacun est lancé SEUL.
  - fichier NOUVEAU   → collecté (au moins un test, aucune erreur de collecte ni
                        de fixture) ET au moins un test en échec.
                        Test de CARACTÉRISATION (refactor) : le fichier porte le
                        mot `characterization` ou `caractérisation` (commentaire
                        ou docstring) ; il doit alors être entièrement VERT.
  - fichier MODIFIÉ   → collecté, sans erreur. Rouge ou vert : un test gelé
                        repris à la demande de l'orchestrateur (import déplacé)
                        n'a pas à redevenir rouge.
  - fichier auxiliaire (conftest, fixtures, setup : son nom n'est pas celui d'un
    test) → pas lancé. S'il DÉFINIT des tests, il est refusé : le lanceur ne le
    collectera pas.
  - aucun fichier de test touché → OK, rien à juger.

Un symbole qui n'existe pas encore s'importe DANS le test, pas en tête de
fichier : sinon le fichier casse à la collecte et rien ne distingue cet échec
d'une faute de frappe.

Commandes : AGENTIK_BACKEND_TESTFILE_CMD / AGENTIK_FRONTEND_TESTFILE_CMD (défauts
dans config.TOOLS). Contrat : lancer le fichier `{file}` depuis le dossier de la
voie et laisser dans `{out}` un rapport `report.xml` (JUnit) ou `report.json`
(format Jest). Le code de sortie n'est pas lu : rouge est l'état attendu.

Limites connues : « nom de test » = `test_*.py` / `*_test.py` et
`*.test.*` / `*.spec.*` (les défauts de pytest et de vitest) ; le verdict est
par FICHIER (un fichier neuf qui mêle des tests rouges et des tests déjà verts
passe) ; la gate ne lit pas POURQUOI un test échoue.

Usage :
  python3 gate_red.py [--freeze <commit>]                   (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple

from common import git, main_guarded, resolve_freeze, run, tempdir
from config import Config, GateError, load

TEST_NAME_RE = re.compile(r"(?:^|/)(?:test_[^/]*\.py|[^/]*_test\.py|[^/]*\.(?:test|spec)\.[cm]?[jt]sx?)$")
DEFINES_TESTS_RE = re.compile(
    r"^\s*(?:async\s+)?def\s+test_|^class\s+Test|^\s*(?:it|test|describe)(?:\.\w+)*\(", re.M
)
CHARACTERIZATION_RE = re.compile(r"characteri[sz]ation|caract[ée]risation", re.I)


class Counts(NamedTuple):
    tests: int
    failed: int
    errors: int  # collecte ou fixture : pas une assertion


def changed_tests(cfg: Config, freeze: str, lane: str) -> list[tuple[str, bool]]:
    """(chemin relatif à la racine, nouveau ?) des fichiers de test de la voie
    ajoutés ou modifiés depuis le gel."""
    ln = cfg.lane(lane)
    status = git(cfg, "diff", "--name-status", "--no-renames", freeze, "--", ln.dir)
    found = {}
    for line in filter(None, status.splitlines()):
        code, _, path = line.partition("\t")
        if code in ("A", "M"):
            found[path] = code == "A"
    untracked = git(cfg, "ls-files", "--others", "--exclude-standard", "-z", "--", ln.dir)
    found.update({f: True for f in filter(None, untracked.split("\0"))})
    return sorted(
        (path, new) for path, new in found.items() if path.endswith(ln.exts) and ln.is_test(path)
    )


def read_junit(path: Path) -> Counts:
    try:
        cases = list(ET.parse(path).getroot().iter("testcase"))
    except ET.ParseError as e:
        raise GateError(f"rapport JUnit illisible ({path.name}) : {e}") from None
    errors = sum(1 for c in cases if c.find("error") is not None)
    failed = sum(1 for c in cases if c.find("failure") is not None and c.find("error") is None)
    # une erreur de collecte est rapportée comme un cas : ce n'est pas un test
    return Counts(len(cases) - errors, failed, errors)


def read_jest(path: Path) -> Counts:
    try:
        results = json.loads(path.read_text())["testResults"]
    except (ValueError, KeyError, TypeError) as e:
        raise GateError(f"rapport JSON illisible ({path.name}) : {e}") from None
    tests = failed = errors = 0
    for r in results:
        asserts = r.get("assertionResults") or []
        tests += len(asserts)
        failed += sum(1 for a in asserts if a.get("status") == "failed")
        if not asserts and r.get("status") == "failed":
            errors += 1  # le fichier n'a pas pu être chargé
    return Counts(tests, failed, errors)


def run_file(cfg: Config, lane: str, path: str) -> tuple[Counts | None, str]:
    """Lance UN fichier de test. (comptes, fin de la sortie) ; comptes None si le
    lanceur n'a laissé aucun rapport."""
    rel = Path(path).relative_to(cfg.lane(lane).dir).as_posix()
    with tempdir(cfg, "agentik-red-") as tmp:
        out = Path(tmp)
        cmd = cfg.tool(f"{lane}_testfile", lane, out=tmp, file=rel)
        r = run(cmd, cfg.lane_dir(lane), int(cfg.number("TEST_TIMEOUT", 1800)))
        tail = (r.stdout + r.stderr).strip()[-600:]
        if (out / "report.xml").is_file():
            return read_junit(out / "report.xml"), tail
        if (out / "report.json").is_file():
            return read_jest(out / "report.json"), tail
    return None, tail


def judge(new: bool, characterization: bool, c: Counts | None) -> tuple[bool, str]:
    """(accepté ?, explication) pour un fichier de test lancé."""
    if c is None:
        return False, "le lanceur n'a laissé aucun rapport : il n'a pas collecté ce fichier"
    if c.errors:
        return False, (
            f"{c.errors} erreur(s) de collecte ou de fixture : ce n'est pas un échec "
            "d'assertion. Un symbole à créer s'importe dans le test, pas en tête de fichier"
        )
    if c.tests == 0:
        return False, "aucun test collecté dans ce fichier"
    counts = f"{c.tests} test(s), {c.failed} en échec"
    if not new:
        return True, f"modifié, collecté ({counts})"
    if characterization:
        if c.failed:
            return False, f"caractérisation déclarée mais {counts} : elle épingle l'existant, elle doit être verte"
        return True, f"caractérisation, verte ({counts})"
    if c.failed == 0:
        return False, (
            f"déjà vert sur le code actuel ({counts}) : il ne prouve rien. Si c'est un "
            "test de caractérisation (refactor), écris-le dans le fichier"
        )
    return True, f"rouge ({counts})"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--freeze", help="commit du gel (défaut : AGENTIK_FREEZE, sinon HEAD)")
    args = p.parse_args(argv)
    cfg = load()
    if not cfg.lanes:
        raise GateError("aucune voie configurée (`[backend] dir` / `[frontend] dir` dans agentik.toml)")
    freeze = resolve_freeze(cfg, args.freeze)

    ok, ko = [], []
    for lane in sorted(cfg.lanes):
        for path, new in changed_tests(cfg, freeze, lane):
            text = (cfg.root / path).read_text(errors="ignore")
            if not TEST_NAME_RE.search(path):
                if DEFINES_TESTS_RE.search(text):
                    ko.append(f"{path} : définit des tests mais son nom n'est pas celui d'un test — le lanceur ne le collectera pas")
                else:
                    ok.append(f"{path} : auxiliaire, pas lancé")
                continue
            counts, tail = run_file(cfg, lane, path)
            accepted, why = judge(new, bool(CHARACTERIZATION_RE.search(text)), counts)
            if accepted:
                ok.append(f"{path} : {why}")
            else:
                ko.append(f"{path} : {why}\n" + "\n".join("       | " + ln for ln in tail.splitlines()[-8:]))

    if not ok and not ko:
        print(f"OK   aucun fichier de test ajouté ni modifié depuis {freeze[:8]} — rien à juger")
        return 0
    if ko:
        print(f"KO   {len(ko)} fichier(s) de test à reprendre (gel : {freeze[:8]}) :")
        print("\n".join("     " + k for k in ko))
        return 1
    print(f"OK   {len(ok)} fichier(s) de test collecté(s), dans l'état attendu (gel : {freeze[:8]})")
    print("\n".join("     " + o for o in ok))
    return 0


if __name__ == "__main__":
    sys.exit(main_guarded(main))
