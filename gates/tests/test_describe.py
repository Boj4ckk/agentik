"""Contrôle de `run.py --describe` : un bloc court, en français, qui porte les
seuils RÉELS du projet et aucun nom de fichier de gate.

Lancer : uvx pytest gates/tests/test_describe.py -q
"""

import run as launcher


def out(capsys, *argv):
    assert launcher.main(["--describe", *argv]) == 0
    return capsys.readouterr().out


def test_backend_block_carries_the_default_thresholds(repo, capsys):
    text = out(capsys, "backend")
    assert "(backend)" in text and "ruff puis basedpyright" in text
    assert "70 %" in text and "complexité ≤ 10" in text and "≤ 30" in text
    assert "aucun bloc dupliqué nouveau" in text and "Au plus 3 refus de suite" in text
    assert "eslint sur" not in text and "CSS" not in text


def test_thresholds_come_from_the_project_configuration(repo, capsys, monkeypatch):
    for key, value in {"COMPLEXITE": "8", "CRAP": "20", "COUVERTURE": "85.5", "DUPLICATION": "2"}.items():
        monkeypatch.setenv(f"AGENTIK_SEUIL_{key}", value)
    monkeypatch.setenv("AGENTIK_MAX_BLOCKS", "2")
    text = out(capsys, "backend")
    assert "85.5 %" in text and "complexité ≤ 8" in text and "≤ 20" in text
    assert "au plus 2 bloc(s)" in text and "Au plus 2 refus de suite" in text


def test_frontend_block_names_eslint_and_css_only_when_configured(repo, capsys, monkeypatch):
    text = out(capsys, "frontend")
    assert "eslint sur un fichier .ts/.tsx" in text and "ruff" not in text and "CSS" not in text
    monkeypatch.setenv("AGENTIK_CSS_TOKEN_FILES", "front/src/tokens.css")
    assert "CSS : toute `var(--x)`" in out(capsys, "frontend")


def test_all_covers_both_sides(repo, capsys):
    text = out(capsys, "all")
    assert "(backend et frontend)" in text and "ruff" in text and "eslint" in text


def test_author_block_describes_the_red_test_plan(repo, capsys):
    text = out(capsys, "--author", "all")
    assert "auteur de tests" in text and "backend/tests/**" in text and "front/src/**/*.test.*" in text
    assert "au moins un test en échec" in text and "sans contrôle de types" in text
    assert "basedpyright" not in text and "couvertes" not in text


def test_every_writing_agent_is_told_about_lock_and_configuration_files(repo, capsys, monkeypatch):
    for argv in (["backend"], ["frontend"], ["all"], ["--author", "all"]):
        text = out(capsys, *argv)
        assert "aucun fichier de verrou (`uv.lock`, `poetry.lock`" in text and "même par une commande" in text
        assert "`uv run --no-sync`" in text and "git checkout -- <fichier>" in text and "demande-le" in text
    monkeypatch.setenv("AGENTIK_LOCK_FILES", "deps.lock")
    assert "aucun fichier de verrou (`deps.lock`)" in out(capsys, "backend")


def test_the_block_is_short_and_free_of_internal_names(repo, capsys):
    for argv in (["backend"], ["frontend"], ["all"], ["--author", "all"]):
        text = out(capsys, *argv)
        assert len(text.strip().splitlines()) <= 18, text
        for word in ("gate_", "run.py", "guard", "lint.py", "hook", "AGENTIK_"):
            assert word not in text, word


def test_the_project_task_is_announced_only_when_declared(repo, capsys):
    assert "contrôles du projet entier" in out(capsys, "backend")  # pas de mise.toml lisible : dans le doute
    (repo / "mise.toml").write_text("[tasks.local]\nrun = 'true'\n")
    assert "contrôles du projet entier" not in out(capsys, "backend")
    (repo / "mise.toml").write_text("[tasks.\"gates:backend\"]\nrun = 'true'\n")
    assert "contrôles du projet entier" in out(capsys, "backend")


def test_an_unconfigured_side_fails_with_a_message(repo, capsys, monkeypatch):
    monkeypatch.delenv("AGENTIK_FRONTEND_DIR")
    assert launcher.main(["--describe", "frontend"]) == 1
    assert "AGENTIK_FRONTEND_DIR" in capsys.readouterr().out
