"""Contrôle de gate_noqa.py : toute désactivation AJOUTÉE est refusée, jamais l'existant.

Lancer : uvx pytest gates/tests/test_gate_noqa.py -q
"""

import gate_noqa as gn
import pytest
from conftest import sh


@pytest.mark.parametrize(
    "path,line",
    [
        ("a.ts", "// eslint-disable-next-line no-console"),
        ("a.tsx", "{/* eslint-disable */}"),
        ("a.ts", "// @ts-ignore"),
        ("a.ts", "// @ts-expect-error tant pis"),
        ("a.ts", "// @ts-nocheck"),
        ("a.py", "x = f()  # type: ignore[arg-type]"),
        ("a.py", "x = f()  #type:ignore"),
        ("a.py", "x = f()  # pyright: ignore[reportCallIssue]"),
        ("a.py", "import os  # noqa: F401"),
        ("a.py", "import os  # NOQA".lower()),
        ("a.css", "/* stylelint-disable-next-line declaration-no-important */"),
        ("a.py", "if debug:  # pragma: no cover"),
    ],
)
def test_disabling_comments_are_refused(path, line):
    out = gn.violations([(path, 7, line)])
    assert len(out) == 1 and f"{path}:7" in out[0]


@pytest.mark.parametrize(
    "path,line",
    [
        ("a.py", "x = 1  # le type est ignoré plus bas"),
        ("a.py", "noqa = load()"),
        ("a.ts", "const tsIgnore = 1 // voir la doc eslint"),
        ("notes.md", "On interdit `# type: ignore` et eslint-disable."),  # pas du code
        ("a.json", '{"rule": "eslint-disable"}'),
    ],
)
def test_ordinary_lines_pass(path, line):
    assert gn.violations([(path, 1, line)]) == []


def test_only_added_lines_are_billed(cfg, repo, capsys):
    """La dette existante passe ; une ligne ajoutée ou un fichier neuf, non."""
    f = repo / "backend/src/services/x.py"
    f.write_text("import os  # noqa\n\n\ndef f(x):\n    return x\n")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "dette")
    f.write_text(f.read_text() + "\n\ndef g(y):\n    return y\n")
    assert gn.main(["--base", "HEAD"]) == 0

    f.write_text(f.read_text() + "z = g(1)  # type: ignore\n")
    (repo / "front/src/utils/new.ts").write_text("// @ts-ignore\nexport const n: number = 'x'\n")
    assert gn.main(["--base", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "backend/src/services/x.py:10" in out and "front/src/utils/new.ts:1" in out
    assert "x.py:1 " not in out  # le `# noqa` déjà commité n'est pas facturé


def test_tests_are_in_scope(cfg, repo):
    (repo / "backend/tests/test_x.py").write_text("def test_f():  # pragma: no cover\n    assert True\n")
    assert gn.main(["--base", "HEAD"]) == 1


def test_without_any_lane_the_gate_cannot_run(repo, monkeypatch):
    monkeypatch.delenv("AGENTIK_BACKEND_DIR")
    monkeypatch.delenv("AGENTIK_FRONTEND_DIR")
    with pytest.raises(gn.GateError, match="aucune voie"):
        gn.main(["--base", "HEAD"])
