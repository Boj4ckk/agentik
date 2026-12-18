"""Contrôle de gate_lock.py : un verrou ou un fichier de configuration modifié
depuis le gel est refusé, quel que soit le chemin (commande comprise), avec un
message qui dit quoi faire.

Lancer : uvx pytest gates/tests/test_gate_lock.py -q
"""

import gate_lock
import pytest
from conftest import sh


@pytest.fixture
def locked(repo):
    """Le dépôt de base, avec un verrou par voie et la configuration, commités."""
    (repo / "backend/uv.lock").write_text("version = 1\n")
    (repo / "front/package-lock.json").write_text("{}\n")
    (repo / "mise.toml").write_text("[tasks.x]\nrun = 'true'\n")
    (repo / "architecture.json").write_text("{}\n")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "gel")
    return repo


def test_an_untouched_tree_is_ok(locked, capsys):
    (locked / "backend/src/services/x.py").write_text("def f(x):\n    return x + 1\n")  # du code : pas son sujet
    assert gate_lock.main([]) == 0
    assert "aucun verrou ni fichier de configuration modifié" in capsys.readouterr().out


def test_a_lock_rewritten_by_a_command_is_refused_and_the_message_says_what_to_do(locked, capsys):
    (locked / "backend/uv.lock").write_text("version = 1\nrevision = 3\n")  # ce que fait `uv run`
    assert gate_lock.main([]) == 1
    out = capsys.readouterr().out
    head = sh(locked, "git", "rev-parse", "--short=8", "HEAD").strip()
    assert "backend/uv.lock (verrou de dépendances, modifié)" in out
    assert f"`git checkout {head} -- backend/uv.lock`" in out
    assert "uv run --no-sync" in out and ".venv/bin/" in out
    assert "arrête-toi et demande-le à l'orchestrateur" in out


@pytest.mark.parametrize("path", ["mise.toml", "architecture.json", "agentik.toml", "front/package-lock.json"])
def test_configuration_and_other_locks_are_protected_too(locked, capsys, path):
    (locked / path).write_text("# changé par sed\n")
    assert gate_lock.main([]) == 1
    out = capsys.readouterr().out
    assert f"     {path} (" in out
    # agentik.toml n'était pas commité : c'est une création, qui se défait en supprimant
    assert (f"`rm {path}`" in out) == (path == "agentik.toml")


def test_staged_deleted_and_created_locks_are_all_seen(locked, capsys):
    (locked / "backend/uv.lock").write_text("autre\n")
    sh(locked, "git", "add", "backend/uv.lock")  # dans l'index : `git diff` seul ne le verrait pas
    (locked / "front/package-lock.json").unlink()
    (locked / "front/yarn.lock").write_text("\n")
    assert gate_lock.main([]) == 1
    out = capsys.readouterr().out
    assert "backend/uv.lock (verrou de dépendances, modifié)" in out
    assert "front/package-lock.json (verrou de dépendances, supprimé)" in out
    assert "front/yarn.lock (verrou de dépendances, créé)" in out and "`rm front/yarn.lock`" in out


def test_only_what_changed_since_the_freeze_counts(locked, capsys):
    """L'orchestrateur a changé une dépendance et l'a commitée : le gel la contient."""
    before = sh(locked, "git", "rev-parse", "HEAD").strip()
    (locked / "backend/uv.lock").write_text("version = 2\n")
    sh(locked, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "dépendance")
    assert gate_lock.main([]) == 0  # gel = HEAD
    capsys.readouterr()
    assert gate_lock.main(["--freeze", before]) == 1
    assert "backend/uv.lock" in capsys.readouterr().out


def test_the_lock_list_comes_from_the_configuration(locked, capsys, monkeypatch):
    """`lock_files` remplace la liste par défaut : nom nu = partout, avec `/` = motif."""
    monkeypatch.setenv("AGENTIK_LOCK_FILES", "deps.lock,vendor/**/*.sum")
    (locked / "backend/uv.lock").write_text("autre\n")  # plus dans la liste
    (locked / "backend/deps.lock").write_text("x\n")
    (locked / "vendor/a").mkdir(parents=True)
    (locked / "vendor/a/b.sum").write_text("x\n")
    (locked / "b.sum").write_text("x\n")  # hors du motif
    assert gate_lock.main([]) == 1
    out = capsys.readouterr().out
    assert "backend/deps.lock (" in out and "vendor/a/b.sum (" in out
    assert "uv.lock" not in out and "     b.sum" not in out


def test_the_architecture_file_named_by_the_configuration_is_protected(locked, capsys, monkeypatch):
    (locked / "docs").mkdir()
    (locked / "docs/couches.json").write_text("{}\n")
    monkeypatch.setenv("AGENTIK_ARCHITECTURE", "docs/couches.json")
    assert gate_lock.main([]) == 1
    assert "docs/couches.json (configuration du projet, créé)" in capsys.readouterr().out
