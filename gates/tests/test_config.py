"""Contrôle de config.py : les deux sources de la configuration (environnement,
puis `[env]` du `mise.toml` du projet lu SANS mise) et l'état partagé des hooks.

Lancer : uvx pytest gates/tests/test_config.py -q
"""

import subprocess
import sys
from pathlib import Path

import config
import pytest

MISE = """\
[tools]
python = "3.12"

[env]
COMPOSE_PROJECT_NAME = "x"
AGENTIK_BACKEND_DIR = "backend"
AGENTIK_BACKEND_TESTS = "backend/tests/**"
AGENTIK_MAIN_BRANCH = "main"
AGENTIK_SEUIL_COUVERTURE = 85
AGENTIK_RADON_CMD = { value = "radon-du-projet" }
AGENTIK_FRONTEND_DIR = false

[tasks."gates:backend"]
run = "true"
"""


@pytest.fixture
def bare(repo, monkeypatch):
    """Le dépôt jetable SANS aucune AGENTIK_* dans l'environnement, comme dans un hook."""
    for k in ("BACKEND_DIR", "BACKEND_TESTS", "FRONTEND_DIR", "FRONTEND_TESTS", "MAIN_BRANCH", "ROOT"):
        monkeypatch.delenv(f"AGENTIK_{k}")
    monkeypatch.chdir(repo)
    return repo


def test_without_env_the_values_come_from_mise_toml(bare):
    (bare / "mise.toml").write_text(MISE)
    cfg = config.load()
    assert cfg.root == bare and set(cfg.lanes) == {"backend"}  # `false` = variable retirée
    assert cfg.lane("backend").tests == ("backend/tests/**",)
    assert cfg.main_branch == "main"
    assert cfg.seuil("couverture") == 85.0  # un entier TOML
    assert cfg.tool("radon") == ["radon-du-projet"]  # forme `{ value = … }`
    assert "COMPOSE_PROJECT_NAME" not in cfg.raw  # seules les AGENTIK_* sont lues


def test_the_environment_wins_over_mise_toml(bare, monkeypatch):
    (bare / "mise.toml").write_text(MISE)
    monkeypatch.setenv("AGENTIK_SEUIL_COUVERTURE", "40")
    monkeypatch.setenv("AGENTIK_FRONTEND_DIR", "front")
    cfg = config.load()
    assert cfg.seuil("couverture") == 40.0 and set(cfg.lanes) == {"backend", "frontend"}
    assert cfg.main_branch == "main"  # absente de l'environnement : toujours lue dans le fichier


def test_mise_toml_is_read_from_the_project_root_not_from_cwd(bare, monkeypatch):
    (bare / "mise.toml").write_text(MISE)
    monkeypatch.chdir(bare / "backend/src")
    assert config.load().lane("backend").dir == "backend"
    assert config.load(bare / "front").main_branch == "main"


def test_no_mise_toml_and_no_env_is_an_empty_configuration(bare):
    cfg = config.load()
    assert cfg.lanes == {} and cfg.raw == {}


def test_a_gate_reads_mise_toml_end_to_end(bare):
    """gate_gm dans un sous-processus à l'environnement vidé : seule source, le fichier."""
    (bare / "mise.toml").write_text(MISE)
    (bare / "backend/tests/test_x.py").write_text("def test_f():\n    assert 1 == 1\n")
    env = {"PATH": __import__("os").environ["PATH"], "HOME": str(bare.parent)}
    gate = Path(config.__file__).with_name("gate_gm.py")
    r = subprocess.run([sys.executable, str(gate)], cwd=bare, env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "backend/tests/test_x.py L2" in r.stdout
    (bare / "mise.toml").unlink()
    r = subprocess.run([sys.executable, str(gate)], cwd=bare, env=env, capture_output=True, text=True)
    assert r.returncode == 2 and "aucune voie configurée" in r.stdout


@pytest.mark.parametrize(
    "body, message",
    [
        ('[env]\nAGENTIK_BACKEND_DIR = "{{config_root}}/backend"\n', "gabarit mise"),
        ("[env\nAGENTIK_BACKEND_DIR = ", "mise.toml illisible"),
    ],
)
def test_what_cannot_be_read_without_mise_is_an_error_not_a_default(bare, body, message):
    (bare / "mise.toml").write_text(body)
    with pytest.raises(config.GateError, match=message):
        config.load()


def test_a_template_is_not_read_when_the_environment_provides_the_value(bare, monkeypatch):
    """mise a évalué le gabarit et exporté la variable : le fichier n'est pas consulté pour elle."""
    (bare / "mise.toml").write_text('[env]\nAGENTIK_BACKEND_DIR = "{{config_root}}/backend"\n')
    monkeypatch.setenv("AGENTIK_BACKEND_DIR", "backend")
    assert config.load().lane("backend").dir == "backend"


def test_env_as_an_array_of_tables(bare):
    (bare / "mise.toml").write_text(
        '[[env]]\nAGENTIK_BACKEND_DIR = "a"\n[[env]]\nAGENTIK_BACKEND_DIR = "backend"\nAGENTIK_MAIN_BRANCH = "main"\n'
    )
    assert config.load().lane("backend").dir == "backend"


def test_state_file_is_per_agent_and_outside_the_project(bare, monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTIK_TMPDIR", str(tmp_path))
    a = config.state_file({"session_id": "s", "agent_id": "a"}, "root")
    assert a.parent.parent == tmp_path and bare not in a.parents
    assert a == config.state_file({"session_id": "s", "agent_id": "a", "cwd": "/x"}, "root")
    assert a != config.state_file({"session_id": "s", "agent_id": "b"}, "root")
    assert a != config.state_file({"session_id": "s", "agent_id": "a"}, "blocks")


def test_git_root_and_nearest_dir(bare, tmp_path):
    assert config.nearest_dir(bare / "backend/src/new/pkg/x.py") == bare / "backend/src"
    assert config.git_root(bare / "backend/src") == bare
    assert config.git_root(tmp_path) is None
