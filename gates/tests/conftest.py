"""Rend les modules des gates importables et fournit des dépôts git jetables.

Aucun test n'écrit dans un vrai projet. Les tests qui ont besoin d'un frontend
outillé (ESLint, TypeScript, architecture.json) lisent `GATES_TEST_PROJECT` : la
racine d'une COPIE jetable d'un projet, et sa configuration dans des variables
`GATES_TEST_AGENTIK_*`. Sans elle ils sont sautés.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402


def sh(cwd, *cmd):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Les tests ne dépendent pas des AGENTIK_* du shell qui les lance."""
    for k in list(os.environ):
        if k.startswith(config.PREFIX):
            monkeypatch.delenv(k)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Dépôt git minimal `backend/src`, `backend/tests`, `front/src`, un commit."""
    root = tmp_path / "proj"
    for d in ("backend/src/services", "backend/src/models", "backend/src/api", "backend/tests", "front/src/utils"):
        (root / d).mkdir(parents=True)
    (root / "backend/src/services/x.py").write_text("def f(x):\n    return x\n")
    (root / "backend/src/models/m.py").write_text("M = 1\n")
    (root / "backend/src/api/routes.py").write_text("R = 1\n")
    (root / "backend/tests/test_x.py").write_text("def test_f():\n    assert True\n")
    (root / "front/src/utils/a.ts").write_text("export const a = 1\n")
    (root / "front/src/utils/a.test.ts").write_text("it('a', () => {})\n")
    sh(root, "git", "init", "-q", "-b", "main")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    env = {
        "AGENTIK_ROOT": str(root),
        "AGENTIK_BACKEND_DIR": "backend",
        "AGENTIK_BACKEND_TESTS": "backend/tests/**",
        "AGENTIK_FRONTEND_DIR": "front",
        "AGENTIK_FRONTEND_TESTS": "front/src/**/*.test.*,front/src/**/*.spec.*,front/src/test/**",
        "AGENTIK_MAIN_BRANCH": "main",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return root


@pytest.fixture
def cfg(repo):
    return config.load()


@pytest.fixture
def project(monkeypatch):
    """Copie jetable d'un vrai projet outillé (voir l'en-tête).

    `GATES_TEST_PROJECT` = sa racine ; chaque `GATES_TEST_AGENTIK_X` devient
    `AGENTIK_X` le temps du test.
    """
    root = os.environ.get("GATES_TEST_PROJECT")
    if not root:
        pytest.skip("GATES_TEST_PROJECT non défini (copie jetable d'un projet outillé)")
    monkeypatch.setenv("AGENTIK_ROOT", root)
    for k, v in os.environ.items():
        if k.startswith("GATES_TEST_AGENTIK_"):
            monkeypatch.setenv(k.removeprefix("GATES_TEST_"), v)
    return config.load()
