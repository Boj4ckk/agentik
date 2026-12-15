"""Contrôle de gate_red.py : les tests de l'auteur sont collectés et rouges.

Deux groupes : les verdicts sur de faux rapports (JUnit et format Jest), et un
bout en bout avec le VRAI pytest (celui qui lance cette suite) sur un dépôt jetable.

Lancer : uvx pytest gates/tests/test_gate_red.py -q
"""

import json
import sys

import gate_red as red
import pytest
from gate_red import Counts

JUNIT = """<?xml version="1.0"?><testsuites><testsuite name="pytest" errors="1" failures="1" tests="4">
<testcase classname="tests.test_x" name="test_a"/>
<testcase classname="tests.test_x" name="test_b"><failure message="assert 1 == 2">…</failure></testcase>
<testcase classname="tests.test_x" name="test_c"><skipped/></testcase>
<testcase classname="" name="tests.test_y"><error message="collection failure">ImportError</error></testcase>
</testsuite></testsuites>"""


def test_read_junit(tmp_path):
    (tmp_path / "report.xml").write_text(JUNIT)
    assert red.read_junit(tmp_path / "report.xml") == Counts(tests=3, failed=1, errors=1)
    (tmp_path / "report.xml").write_text("<testsuite")
    with pytest.raises(red.GateError, match="JUnit illisible"):
        red.read_junit(tmp_path / "report.xml")


def test_read_jest(tmp_path):
    report = {"testResults": [
        {"name": "/p/a.test.ts", "status": "failed",
         "assertionResults": [{"status": "passed"}, {"status": "failed"}]},
        {"name": "/p/b.test.ts", "status": "failed", "message": "Failed to resolve import", "assertionResults": []},
    ]}
    (tmp_path / "report.json").write_text(json.dumps(report))
    assert red.read_jest(tmp_path / "report.json") == Counts(tests=2, failed=1, errors=1)
    (tmp_path / "report.json").write_text("{}")
    with pytest.raises(red.GateError, match="JSON illisible"):
        red.read_jest(tmp_path / "report.json")


@pytest.mark.parametrize(
    "new, characterization, counts, ok, fragment",
    [
        (True, False, Counts(3, 2, 0), True, "rouge"),
        (True, False, Counts(3, 0, 0), False, "déjà vert"),
        (True, False, Counts(0, 0, 0), False, "aucun test collecté"),
        (True, False, Counts(0, 0, 1), False, "erreur(s) de collecte"),
        (True, False, Counts(2, 1, 1), False, "erreur(s) de collecte"),
        (True, False, None, False, "aucun rapport"),
        (True, True, Counts(3, 0, 0), True, "caractérisation, verte"),
        (True, True, Counts(3, 1, 0), False, "doit être verte"),
        (False, False, Counts(3, 0, 0), True, "modifié"),  # test gelé repris : vert admis
        (False, False, Counts(3, 3, 0), True, "modifié"),
        (False, False, Counts(0, 0, 1), False, "erreur(s) de collecte"),
    ],
)
def test_judge(new, characterization, counts, ok, fragment):
    accepted, why = red.judge(new, characterization, counts)
    assert accepted is ok and fragment in why


@pytest.mark.parametrize("path, is_test", [
    ("backend/tests/test_x.py", True), ("backend/tests/unit/x_test.py", True),
    ("front/src/a/B.test.tsx", True), ("front/src/a.spec.ts", True),
    ("backend/tests/conftest.py", False), ("backend/tests/factories.py", False), ("front/src/test/setup.ts", False),
])
def test_test_file_names(path, is_test):
    assert bool(red.TEST_NAME_RE.search(path)) is is_test


# ── bout en bout, avec le vrai pytest ────────────────────────────────────────


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.delenv("AGENTIK_FRONTEND_DIR")
    monkeypatch.setenv("AGENTIK_TMPDIR", str(repo.parent))
    monkeypatch.setenv(
        "AGENTIK_BACKEND_TESTFILE_CMD",
        f"{sys.executable} -m pytest -q -p no:cacheprovider --junitxml={{out}}/report.xml {{file}}",
    )
    monkeypatch.chdir(repo)
    return repo


def new_test(proj, name, body):
    (proj / "backend/tests" / name).write_text(body)


def test_nothing_written_is_nothing_to_judge(proj, capsys):
    assert red.main([]) == 0
    assert "rien à juger" in capsys.readouterr().out


def test_a_new_failing_test_passes_the_gate(proj, capsys):
    new_test(proj, "test_new.py", "def test_ok():\n    assert True\n\n\ndef test_wanted():\n    assert 1 == 2\n")
    assert red.main([]) == 0
    assert "backend/tests/test_new.py : rouge (2 test(s), 1 en échec)" in capsys.readouterr().out


def test_a_new_test_already_green_is_refused(proj, capsys):
    new_test(proj, "test_new.py", "def test_ok():\n    assert True\n")
    assert red.main([]) == 1
    assert "déjà vert sur le code actuel" in capsys.readouterr().out


def test_a_declared_characterization_test_must_be_green(proj, capsys):
    new_test(proj, "test_pin.py", '"""Characterization tests: pin the current behaviour."""\n\n\ndef test_pin():\n    assert True\n')
    assert red.main([]) == 0
    assert "caractérisation, verte" in capsys.readouterr().out
    new_test(proj, "test_pin.py", "# caractérisation\ndef test_pin():\n    assert False\n")
    assert red.main([]) == 1
    assert "doit être verte" in capsys.readouterr().out


def test_a_collection_error_is_not_a_red_test(proj, capsys):
    new_test(proj, "test_new.py", "from services.absent import f\n\n\ndef test_f():\n    assert f() == 1\n")
    assert red.main([]) == 1
    out = capsys.readouterr().out
    assert "erreur(s) de collecte" in out and "s'importe dans le test" in out and "ModuleNotFoundError" in out
    new_test(proj, "test_new.py", "def test_f():\n    from services.absent import f\n\n    assert f() == 1\n")
    assert red.main([]) == 0  # même symbole manquant, importé DANS le test : collecté, rouge


def test_a_misnamed_file_that_defines_tests_is_refused_but_helpers_are_not_run(proj, capsys):
    new_test(proj, "conftest.py", "import pytest\n\n\n@pytest.fixture\ndef thing():\n    return 1\n")
    new_test(proj, "test_new.py", "def test_wanted(thing):\n    assert thing == 2\n")
    assert red.main([]) == 0
    assert "backend/tests/conftest.py : auxiliaire, pas lancé" in capsys.readouterr().out
    new_test(proj, "check_new.py", "def test_wanted():\n    assert 1 == 2\n")
    assert red.main([]) == 1
    assert "check_new.py : définit des tests mais son nom" in capsys.readouterr().out


def test_a_modified_frozen_test_only_has_to_be_collected(proj, capsys):
    new_test(proj, "test_x.py", "def test_f():\n    assert 1 == 1\n")  # existait au gel, toujours vert
    assert red.main([]) == 0
    assert "modifié, collecté" in capsys.readouterr().out
    new_test(proj, "test_x.py", "def test_f(:\n")
    assert red.main([]) == 1


def test_freeze_commit_is_the_reference(proj):
    """Un test rouge déjà commité (le gel) n'est plus « nouveau » : rien à juger au
    défaut (HEAD), et il redevient jugé contre le commit d'avant."""
    from conftest import sh

    before = sh(proj, "git", "rev-parse", "HEAD").strip()
    new_test(proj, "test_new.py", "def test_ok():\n    assert True\n")
    sh(proj, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(proj, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "gel")
    assert red.main([]) == 0
    assert red.main(["--freeze", before]) == 1


def test_a_missing_runner_is_an_error_not_a_pass(proj, monkeypatch):
    monkeypatch.setenv("AGENTIK_BACKEND_TESTFILE_CMD", "lanceur-qui-n-existe-pas {file}")
    new_test(proj, "test_new.py", "def test_wanted():\n    assert 1 == 2\n")
    with pytest.raises(red.GateError, match="outil introuvable"):
        red.main([])


def test_a_runner_that_leaves_no_report_did_not_collect_the_file(proj, monkeypatch, capsys):
    monkeypatch.setenv("AGENTIK_BACKEND_TESTFILE_CMD", f"{sys.executable} -c pass {{file}}")
    new_test(proj, "test_new.py", "def test_wanted():\n    assert 1 == 2\n")
    assert red.main([]) == 1
    assert "aucun rapport" in capsys.readouterr().out
