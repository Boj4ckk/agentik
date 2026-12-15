"""Contrôle de gate_risk.py (ex gate_crap.py + gate_front.py) : suite verte,
couverture du diff, risque au delta — sur un dépôt jetable et une fausse commande
de test qui respecte le contrat (code de sortie + rapport dans `{out}`).

L'original n'avait pas de test propre pour ces deux gates (la logique pure est
couverte par test_common.py). radon est réel ici.

Lancer : uvx pytest gates/tests/test_gate_risk.py -q
"""

import json
import sys

import gate_risk as gr
import pytest

FAKE = """\
import json, sys
out, rc = sys.argv[1], int(sys.argv[2])
report = json.loads(sys.argv[3])
if report is not None:
    open(out + "/coverage.json", "w").write(json.dumps({"files": report}))
sys.exit(rc)
"""


@pytest.fixture
def suite(repo, monkeypatch):
    """Configure une commande de test factice : (code de sortie, rapport coverage.py)."""
    (repo.parent / "fake_tests.py").write_text(FAKE)

    def configure(rc=0, report=None):
        monkeypatch.setenv(
            "AGENTIK_BACKEND_TEST_CMD",
            f"{sys.executable} {repo.parent / 'fake_tests.py'} {{out}} {rc} '{json.dumps(report)}'",
        )

    return configure


def cov(executed=(), missing=()):
    return {"executed_lines": list(executed), "missing_lines": list(missing)}


NEW_FUNC = "def f(x):\n    return x\n\n\ndef g(x):\n" + "".join(
    f"    if x == {i}:\n        return {i}\n" for i in range(7)
) + "    return x\n"  # g : lignes 5-20, complexité 8


def test_red_suite_blocks_before_any_measure(repo, suite, capsys):
    suite(rc=1, report={})
    assert gr.main(["--base", "HEAD", "backend"]) == 1
    assert "suite backend rouge" in capsys.readouterr().out


def test_green_suite_and_nothing_added_is_ok(repo, suite, capsys):
    suite(rc=0, report={})
    assert gr.main(["--base", "HEAD", "backend"]) == 0
    out = capsys.readouterr().out
    assert "suite backend verte" in out and "rien à mesurer" in out


def test_green_suite_without_report_is_an_error_not_a_pass(repo, suite):
    suite(rc=0, report=None)
    with pytest.raises(gr.GateError, match="ni coverage.json ni lcov.info"):
        gr.main(["--base", "HEAD", "backend"])


def test_missing_test_runner_is_an_error(repo, monkeypatch):
    monkeypatch.setenv("AGENTIK_BACKEND_TEST_CMD", "lanceur-qui-n-existe-pas {out}")
    with pytest.raises(gr.GateError, match="introuvable"):
        gr.main(["--base", "HEAD", "backend"])


def test_untested_new_file_is_zero_percent(repo, suite, capsys):
    (repo / "backend/src/services/new.py").write_text("def h():\n    return 1\n")
    suite(rc=0, report={"src/services/x.py": cov(executed=[1, 2])})
    assert gr.main(["--base", "HEAD", "backend"]) == 1
    assert "src/services/new.py 0% — aucun test ne l'importe" in capsys.readouterr().out


def test_diff_coverage_under_threshold(repo, suite, capsys):
    (repo / "backend/src/services/x.py").write_text(NEW_FUNC)
    suite(rc=0, report={"src/services/x.py": cov(executed=[1, 2, 5, 6, 7], missing=range(8, 21))})
    assert gr.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "couverture du diff sous le seuil" in out and "src/services/x.py 19% < 70%" in out


def test_new_function_is_judged_on_crap(repo, suite, capsys, monkeypatch):
    """Diff couvert à 75 % (≥ 70) mais g, complexité 8 couverte à 75 % : CRAP 9 → passe ;
    avec un seuil CRAP de 8, la même fonction est refusée."""
    (repo / "backend/src/services/x.py").write_text(NEW_FUNC)
    suite(rc=0, report={"src/services/x.py": cov(executed=[1, 2, *range(5, 17)], missing=range(17, 21))})
    assert gr.main(["--base", "HEAD", "backend"]) == 0
    assert "sans risque" in capsys.readouterr().out
    monkeypatch.setenv("AGENTIK_SEUIL_CRAP", "8")
    assert gr.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "g → crap 9 > 8 (nouvelle, complexité 8, couverture 75%)" in out


def test_existing_function_is_judged_on_its_added_lines(repo, suite, capsys):
    """f existait : seule sa ligne ajoutée compte, la couverture du reste ne la rachète pas."""
    (repo / "backend/src/services/x.py").write_text("def f(x):\n    y = x\n    z = y\n    return x\n")
    (repo / "backend/src/services/other.py").write_text("A = 1\n")  # dilue le fichier ? non : par fichier
    suite(rc=0, report={"src/services/x.py": cov(executed=[1, 2, 3, 4]), "src/services/other.py": cov(executed=[1])})
    assert gr.main(["--base", "HEAD", "backend"]) == 0
    suite(rc=0, report={"src/services/x.py": cov(executed=[1, 4], missing=[2, 3]), "src/services/other.py": cov(executed=[1])})
    assert gr.main(["--base", "HEAD", "backend"]) == 1
    assert "src/services/x.py 0% < 70%" in capsys.readouterr().out


def test_lcov_report_is_accepted_on_any_lane(repo, monkeypatch, capsys):
    """Le format du rapport n'est pas lié à la voie : lcov côté frontend (vitest, jest)."""
    (repo / "front/src/utils/a.ts").write_text("export const a = 1\nexport const b = 2\n")
    script = repo.parent / "fake_front.py"
    script.write_text(
        "import sys\nopen(sys.argv[1] + '/lcov.info', 'w').write("
        "'SF:src/utils/a.ts\\nDA:1,3\\nDA:2,0\\nend_of_record\\n')\n"
    )
    monkeypatch.setenv("AGENTIK_FRONTEND_TEST_CMD", f"{sys.executable} {script} {{out}}")
    assert gr.main(["--base", "HEAD", "frontend"]) == 1
    assert "src/utils/a.ts 0% < 70% (1 lignes)" in capsys.readouterr().out


def test_report_paths_relative_to_root_or_absolute_are_normalised(cfg, repo, tmp_path):
    rep = tmp_path / "coverage.json"
    rep.write_text(json.dumps({"files": {
        "backend/src/a.py": cov([1]), str(repo / "backend/src/b.py"): cov([1]), "src/c.py": cov([1])}}))
    assert set(gr.read_coverage_json(rep, repo / "backend", repo)) == {"src/a.py", "src/b.py", "src/c.py"}
