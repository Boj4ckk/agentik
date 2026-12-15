"""Contrôle de gate_gm.py : ce qu'un refactor peut changer dans un test existant.

Porté de HiLite `.opencode/pipeline/tests/test_gate_gm.py` : la table de cas est
inchangée. Les imports TS sont lus sans Node ; le périmètre vient des motifs de
test de la configuration ; les dérogations de tests.md ont disparu.

Lancer : uvx pytest gates/tests/test_gate_gm.py -q
"""

import gate_gm as gm
import pytest
from conftest import sh

PY_LAYERS = {"services", "repositories", "models", "api"}  # paquets internes du backend

TS_OLD = """\
import { describe, expect, it } from 'vitest'
import {
  buildA,
  buildB,
} from '../services/builders'

vi.mock('../services/api', () => ({}))
vi.mock('react-router-dom')

describe('x', () => {
  it('works', () => {
    expect(buildA()).toBe(1)
  })
})
"""

PY_OLD = """\
from unittest.mock import patch

from services.clips import (
    ClipService,
    other,
)


@patch("services.clips.fetch")
@patch("httpx.AsyncClient.post")
def test_x(m1, m2):
    assert ClipService().name("clip.mp4") == "clip.mp4"
"""


def check(path, old, removed_lines, added):
    """Lignes retirées désignées par leur numéro dans `old`."""
    lines = old.splitlines()
    change = gm.Change(path, path, [(n, lines[n - 1]) for n in removed_lines], added)
    return gm.violations(change, old, PY_LAYERS, strict=False)


TS = "frontend-react/src/utils/x.test.ts"
PY = "backend/tests/unit_tests/test_x.py"


@pytest.mark.parametrize(
    "path,old,removed,added,ok",
    [
        # ── autorisé : ce qu'un déplacement de code impose ──
        (
            TS,
            TS_OLD,
            [4, 5],
            ["  buildC,", "} from '../lib/builders'"],
            True,
        ),  # import multi-lignes
        (
            TS,
            TS_OLD,
            [7],
            ["vi.mock('../lib/api', () => ({}))"],
            True,
        ),  # chemin interne
        (TS, TS_OLD, [], ["  it('also works', () => {})"], True),  # ajout pur
        (TS, TS_OLD, [6], [], True),  # ligne vide
        (PY, PY_OLD, [5], ["    ClipAdapter,"], True),  # import multi-lignes
        (
            PY,
            PY_OLD,
            [9],
            ['@patch("repositories.clips.fetch")'],
            True,
        ),  # cible interne déplacée
        # ── refusé : l'oracle change ──
        (
            TS,
            TS_OLD,
            [12],
            ["    expect(buildA()).toBe(2)"],
            False,
        ),  # assertion modifiée
        (TS, TS_OLD, [12], [], False),  # assertion retirée
        (TS, TS_OLD, [11], ["  it.skip('works', () => {"], False),  # test désactivé
        (
            TS,
            TS_OLD,
            [8],
            ["vi.mock('react-router')"],
            False,
        ),  # paquet tiers, pas un déplacement
        (PY, PY_OLD, [10], ['@patch("httpx.Client.post")'], False),  # cible tierce
        (
            PY,
            PY_OLD,
            [12],
            ['    assert ClipService().name("clip.mov") == "clip.mov"'],
            False,
        ),  # donnée
    ],
)
def test_violations(path, old, removed, added, ok):
    assert (check(path, old, removed, added) == []) is ok


def test_strict_is_the_default_and_refuses_import_and_path_changes_too():
    """Mode strict (défaut) : la règle des agents dev — même un import ne se touche pas."""
    lines = TS_OLD.splitlines()
    change = gm.Change(TS, TS, [(7, lines[6])], ["vi.mock('../lib/api', () => ({}))"])
    assert gm.violations(change, TS_OLD, PY_LAYERS, strict=False) == []
    assert len(gm.violations(change, TS_OLD, PY_LAYERS)) == 1
    blank = gm.Change(TS, TS, [(6, lines[5])], [])
    assert gm.violations(blank, TS_OLD, PY_LAYERS) == []  # ligne vide


def test_moved_import_is_refused_unless_lenient(cfg, repo, capsys):
    """De bout en bout : un import déplacé dans un test gelé bloque par défaut ;
    `--lenient` le tolère ; `--strict` reste accepté (c'est le défaut)."""
    test = repo / "backend/tests/test_x.py"
    test.write_text("from services.x import f\n\n\ndef test_f():\n    assert f(1) == 1\n")
    commit(repo, "gel")
    test.write_text("from services.y import f\n\n\ndef test_f():\n    assert f(1) == 1\n")
    assert gm.main([]) == 1
    assert "L1 : from services.x import f" in capsys.readouterr().out
    assert gm.main(["--strict"]) == 1
    assert gm.main(["--lenient"]) == 0


def test_perimetre(cfg):
    assert cfg.is_test("backend/tests/unit_tests/test_x.py")
    assert cfg.is_test("front/src/a/b.test.tsx") and cfg.is_test("front/src/a.spec.ts")
    assert cfg.is_test("front/src/test/setup.ts")
    assert not cfg.is_test("front/src/a/b.ts") and not cfg.is_test("backend/src/x.py")
    assert gm.internal_layers(cfg) == {"services", "models", "api"}


def commit(repo, msg):
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)


def test_end_to_end(cfg, repo, capsys):
    """git réel : ajouter un test passe, modifier une assertion ou supprimer un test bloque."""
    (repo / "backend/tests/test_new.py").write_text("def test_n():\n    assert 1\n")
    (repo / "backend/tests/test_x.py").write_text("def test_f():\n    assert True\n\n\ndef test_g():\n    assert 1\n")
    assert gm.main([]) == 0
    assert "intacts" in capsys.readouterr().out

    (repo / "backend/tests/test_x.py").write_text("def test_f():\n    assert 1 == 1\n")
    assert gm.main([]) == 1
    assert "backend/tests/test_x.py L2 : assert True" in capsys.readouterr().out

    sh(repo, "git", "checkout", "-q", "--", "backend/tests/test_x.py")
    (repo / "front/src/utils/a.test.ts").unlink()
    assert gm.main([]) == 1
    assert "front/src/utils/a.test.ts : fichier de test supprimé" in capsys.readouterr().out


def test_freeze_commit_is_the_reference(cfg, repo, capsys):
    """Un test modifié puis COMMITÉ échappe au défaut (HEAD) mais pas au gel nommé."""
    freeze = sh(repo, "git", "rev-parse", "HEAD").strip()
    (repo / "backend/tests/test_x.py").write_text("def test_f():\n    assert 1 == 1\n")
    commit(repo, "triche")
    assert gm.main([]) == 0
    assert gm.main(["--freeze", freeze]) == 1
    assert "L2 : assert True" in capsys.readouterr().out


def test_unknown_freeze_commit_is_an_error(cfg, repo):
    with pytest.raises(gm.GateError, match="commit du gel introuvable"):
        gm.main(["--freeze", "deadbeefdeadbeef"])
