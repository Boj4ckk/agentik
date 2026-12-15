"""Contrôle de lint.py : le hook `PostToolUse`, sur le seul fichier écrit.

Les outils sont de faux scripts qui notent leur appel et sortent avec le code
demandé : ce test vérifie le routage (quel outil pour quel fichier, depuis quel
dossier) et le protocole du hook, pas ruff ni eslint.

Lancer : uvx pytest gates/tests/test_lint.py -q
"""

import json
import subprocess
import sys
from pathlib import Path

import lint
import pytest
from conftest import sh

LINT = Path(lint.__file__)
FAKE = """\
import os, pathlib, sys
name, rc, log = sys.argv[1], int(sys.argv[2]), pathlib.Path(sys.argv[3])
with log.open("a") as f:
    f.write(f"{name} {os.getcwd()} {' '.join(sys.argv[4:])}\\n")
if rc:
    print(f"{name}: erreur dans {sys.argv[4]}")
sys.exit(rc)
"""


@pytest.fixture
def tools(repo, monkeypatch):
    """Remplace ruff, basedpyright et eslint ; `tools(ruff=1)` en fait échouer un."""
    fake, log = repo.parent / "fake_tool.py", repo.parent / "calls.log"
    fake.write_text(FAKE)

    def set_codes(**codes):
        for name in ("ruff", "basedpyright", "eslint"):
            monkeypatch.setenv(
                f"AGENTIK_{name.upper()}_CMD", f"{sys.executable} {fake} {name} {codes.get(name, 0)} {log} {{file}}"
            )

    set_codes()
    set_codes.calls = lambda: log.read_text().splitlines() if log.exists() else []
    return set_codes


def event(repo, path, tool="Write"):
    return {"cwd": str(repo), "hook_event_name": "PostToolUse", "tool_name": tool,
            "tool_input": {"file_path": str(Path(repo) / path), "content": "x"},
            "tool_response": {"filePath": str(Path(repo) / path), "type": "update"}}


def hook(ev, *args):
    payload = ev if isinstance(ev, str) else json.dumps(ev)
    return subprocess.run([sys.executable, str(LINT), *args], input=payload, capture_output=True, text=True)


def test_python_file_runs_ruff_then_basedpyright_from_the_backend_dir(repo, tools):
    r = hook(event(repo, "backend/src/services/x.py", "Edit"))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    file = repo / "backend/src/services/x.py"
    assert tools.calls() == [f"ruff {repo / 'backend'} {file}", f"basedpyright {repo / 'backend'} {file}"]


def test_typescript_file_runs_eslint_only(repo, tools):
    assert hook(event(repo, "front/src/utils/a.ts")).stdout == ""
    assert tools.calls() == [f"eslint {repo / 'front'} {repo / 'front/src/utils/a.ts'}"]


def test_failure_is_returned_to_the_agent_as_a_block_decision(repo, tools):
    tools(ruff=1, basedpyright=1)
    r = hook(event(repo, "backend/src/services/x.py"))
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["decision"] == "block"  # jamais le code 2 : rien à empêcher
    assert "[ruff] backend/src/services/x.py" in out["reason"] and "ruff: erreur dans" in out["reason"]
    assert "[basedpyright]" in out["reason"]  # les deux tournent, l'agent reçoit tout


def test_no_types_skips_the_type_checker(repo, tools):
    tools(basedpyright=1)
    assert hook(event(repo, "backend/tests/test_x.py"), "--no-types").stdout == ""
    assert [c.split()[0] for c in tools.calls()] == ["ruff"]


@pytest.mark.parametrize("path", ["README.md", "backend/pyproject.toml", "scripts/x.py", "front/src/a.css", "backend/src/x.ts"])
def test_other_files_are_not_checked(repo, tools, path):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text("x")
    assert hook(event(repo, path)).stdout == "" and tools.calls() == []


def test_missing_file_and_other_tools_are_ignored(repo, tools):
    assert hook(event(repo, "backend/src/absent.py")).stdout == ""
    assert hook({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": "ls"}}).stdout == ""
    assert tools.calls() == []


def test_a_missing_tool_is_reported_not_passed_over(repo, tools, monkeypatch):
    monkeypatch.setenv("AGENTIK_RUFF_CMD", "ruff-qui-n-existe-pas {file}")
    out = json.loads(hook(event(repo, "backend/src/services/x.py")).stdout)
    assert "[ruff] n'a pas pu tourner" in out["reason"] and "outil introuvable" in out["reason"]
    assert [c.split()[0] for c in tools.calls()] == ["basedpyright"]  # le suivant tourne quand même


@pytest.mark.parametrize("payload", ["", "pas du json", "[1]"])
def test_unreadable_input_is_reported(payload):
    r = hook(payload)
    assert r.returncode == 0 and "n'a pas pu tourner" in json.loads(r.stdout)["reason"]


def test_default_commands():
    """Python via `uv run --no-sync`, TypeScript via l'ESLint du projet, pas de tsc."""
    import config

    assert config.TOOLS["ruff"].startswith("uv run --no-sync ruff check")
    assert config.TOOLS["basedpyright"].startswith("uv run --no-sync basedpyright")
    assert config.TOOLS["eslint"].startswith("{dir}/node_modules/.bin/eslint")
    assert not any("tsc" in cmd for cmd in config.TOOLS.values())


def test_the_file_is_checked_in_its_own_worktree(repo, tools, monkeypatch):
    """`cwd` = dépôt principal, fichier dans le worktree de la tâche : l'outil tourne
    dans le worktree, avec la configuration lue dans SON mise.toml."""
    wt = repo.parent / "proj-wt" / "tache"
    sh(repo, "git", "worktree", "add", "-q", "-b", "tache", str(wt))
    for k in ("ROOT", "BACKEND_DIR", "BACKEND_TESTS", "FRONTEND_DIR", "FRONTEND_TESTS"):
        monkeypatch.delenv(f"AGENTIK_{k}")
    (wt / "mise.toml").write_text('[env]\nAGENTIK_BACKEND_DIR = "backend"\n')
    ev = event(repo, "x")
    ev["tool_input"]["file_path"] = str(wt / "backend/src/services/x.py")
    assert hook(ev).stdout == ""
    assert tools.calls()[0] == f"ruff {wt / 'backend'} {wt / 'backend/src/services/x.py'}"
