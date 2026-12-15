"""Contrôle de config.py : les deux sources de la configuration (`agentik.toml`
du projet, recouvert par l'environnement), la validation du fichier, le refus
d'une configuration restée dans `mise.toml`, et l'état partagé des hooks.

Lancer : uvx pytest gates/tests/test_config.py -q
"""

import subprocess
import sys
from pathlib import Path

import config
import pytest

TOML = """\
main_branch = "main"
max_blocks = 2
test_timeout = 90.5

[roles]
mon-agent = "dev"
autre = "qa"

[backend]
dir = "backend"
tests = ["backend/tests/**"]

[css]
token_files = ["front/src/a.css", "front/src/b.css"]
prefixes = { space = "--space-", z = "--z-" }

[secrets]
allow = ["cle-publique"]
allow_jwt_issuers = ["demo"]

[thresholds]
coverage = 85
crap = 12.5

[mutation]
tests = "tests/unit"
also_copy = ["fonts", "data"]
timeout = 300

[commands]
radon = "radon-du-projet --x"
jscpd = "jscpd-du-projet"
"""


@pytest.fixture
def bare(repo, monkeypatch):
    """Le dépôt jetable SANS aucune AGENTIK_* dans l'environnement, comme dans un hook."""
    for k in ("BACKEND_DIR", "BACKEND_TESTS", "FRONTEND_DIR", "FRONTEND_TESTS", "MAIN_BRANCH", "ROOT"):
        monkeypatch.delenv(f"AGENTIK_{k}")
    monkeypatch.chdir(repo)
    return repo


def test_without_env_the_values_come_from_agentik_toml(bare):
    (bare / "agentik.toml").write_text(TOML)
    cfg = config.load()
    assert cfg.root == bare and set(cfg.lanes) == {"backend"}
    assert cfg.lane("backend").tests == ("backend/tests/**",) and cfg.lane("backend").src == "src"
    assert cfg.main_branch == "main" and cfg.number("MAX_BLOCKS", 3) == 2
    assert cfg.number("TEST_TIMEOUT", 1800) == 90.5
    assert cfg.seuil("couverture") == 85.0 and cfg.seuil("crap") == 12.5
    assert cfg.seuil("complexite") == 10.0  # absent du fichier : le défaut
    assert cfg.list("CSS_TOKEN_FILES") == ("front/src/a.css", "front/src/b.css")
    assert cfg.list("CSS_PREFIXES") == ("space=--space-", "z=--z-")
    assert cfg.list("ROLES") == ("mon-agent=dev", "autre=qa")
    assert cfg.list("SECRET_ALLOW") == ("cle-publique",) and cfg.list("SECRET_ALLOW_JWT_ISS") == ("demo",)
    assert cfg.get("MUTATION_TESTS") == "tests/unit" and cfg.list("MUTATION_ALSO_COPY") == ("fonts", "data")
    assert cfg.number("MUTATION_TIMEOUT", 1800) == 300
    assert cfg.tool("radon") == ["radon-du-projet", "--x"] and cfg.get("JSCPD_CMD") == "jscpd-du-projet"


def test_every_documented_key_maps_to_one_variable():
    names = [var for keys in config.FILE_KEYS.values() for var, _ in keys.values()]
    assert len(names) == len(set(names))
    assert config.key_of("BACKEND_TESTS") == "backend.tests" and config.key_of("MAIN_BRANCH") == "main_branch"
    assert config.key_of("SEUIL_COUVERTURE") == "thresholds.coverage"
    assert config.key_of("BASEDPYRIGHT_CMD") == "commands.basedpyright"
    assert config.key_of("ROOT") is None and config.key_of("BASE") is None  # par invocation : environnement seul
    for tool in config.TOOLS:
        assert config.key_of(f"{tool.upper()}_CMD") == f"commands.{tool}"


def test_the_environment_wins_over_agentik_toml(bare, monkeypatch):
    (bare / "agentik.toml").write_text(TOML)
    monkeypatch.setenv("AGENTIK_SEUIL_COUVERTURE", "40")
    monkeypatch.setenv("AGENTIK_FRONTEND_DIR", "front")
    cfg = config.load()
    assert cfg.seuil("couverture") == 40.0 and set(cfg.lanes) == {"backend", "frontend"}
    assert cfg.main_branch == "main"  # absente de l'environnement : toujours lue dans le fichier


def test_agentik_toml_is_read_from_the_project_root_not_from_cwd(bare, monkeypatch):
    (bare / "agentik.toml").write_text(TOML)
    monkeypatch.chdir(bare / "backend/src")
    assert config.load().lane("backend").dir == "backend"
    assert config.load(bare / "front").main_branch == "main"


def test_no_file_and_no_env_is_an_empty_configuration(bare):
    cfg = config.load()
    assert cfg.lanes == {} and cfg.raw == {}


def test_a_gate_reads_agentik_toml_end_to_end(bare):
    """gate_gm dans un sous-processus à l'environnement vidé : seule source, le fichier."""
    (bare / "agentik.toml").write_text(TOML)
    (bare / "backend/tests/test_x.py").write_text("def test_f():\n    assert 1 == 1\n")
    env = {"PATH": __import__("os").environ["PATH"], "HOME": str(bare.parent)}
    gate = Path(config.__file__).with_name("gate_gm.py")
    r = subprocess.run([sys.executable, str(gate)], cwd=bare, env=env, capture_output=True, text=True)
    assert r.returncode == 1 and "backend/tests/test_x.py L2" in r.stdout
    (bare / "agentik.toml").unlink()
    r = subprocess.run([sys.executable, str(gate)], cwd=bare, env=env, capture_output=True, text=True)
    assert r.returncode == 2 and "aucune voie configurée" in r.stdout


@pytest.mark.parametrize(
    "body, message",
    [
        ("[backend\ndir = ", "agentik.toml illisible"),
        ('[thresholds]\ncoverege = 80\n', r"clé inconnue `thresholds\.coverege` — voulais-tu `coverage`"),
        ('[tresholds]\ncoverage = 80\n', r"clé inconnue `tresholds` — voulais-tu `thresholds`"),
        ('main_branche = "main"\n', r"clé inconnue `main_branche` — voulais-tu `main_branch`"),
        ('[commands]\npytest = "pytest"\n', r"clé inconnue `commands\.pytest`"),
        ('[thresholds]\ncoverage = "80"\n', r"`thresholds\.coverage` doit être un nombre"),
        ("[thresholds]\ncoverage = true\n", r"`thresholds\.coverage` doit être un nombre"),
        ("max_blocks = 2.5\n", "`max_blocks` doit être un entier"),
        ('[backend]\ntests = "backend/tests/**"\n', r"`backend\.tests` doit être une liste de chaînes"),
        ('[backend]\ntests = ["a,b"]\n', r"`backend\.tests` doit être une liste de chaînes sans virgule"),
        ("[backend]\ndir = 3\n", r"`backend\.dir` doit être une chaîne"),
        ('[css]\nprefixes = "space=--space-"\n', r"`css\.prefixes` doit être une table de chaînes"),
        ('backend = "backend"\n', "`backend` doit être une table"),
        ('[roles]\ndev = 1\n', "`roles` doit être une table de chaînes"),
    ],
)
def test_a_wrong_file_fails_and_names_the_key(bare, body, message):
    (bare / "agentik.toml").write_text(body)
    with pytest.raises(config.GateError, match=message):
        config.load()


@pytest.mark.parametrize(
    "body",
    [
        '[env]\nAGENTIK_BACKEND_DIR = "backend"\n',
        '[[env]]\nX = "1"\n[[env]]\nAGENTIK_SEUIL_CRAP = "5"\n',
        "[env\nAGENTIK_BACKEND_DIR = ",  # illisible : le préfixe dans le texte suffit
    ],
)
def test_a_configuration_left_in_mise_toml_must_be_migrated(bare, monkeypatch, body):
    (bare / "mise.toml").write_text(body)
    with pytest.raises(config.GateError, match="Migre ces valeurs"):
        config.load()
    monkeypatch.setenv("AGENTIK_BACKEND_DIR", "backend")  # la surcharge ne dispense pas de migrer
    with pytest.raises(config.GateError, match="agentik.toml"):
        config.load()
    (bare / "agentik.toml").write_text('[backend]\ndir = "backend"\n')
    assert config.load().lane("backend").dir == "backend"  # migré : mise.toml n'est plus lu


def test_a_mise_toml_without_agentik_variables_is_ignored(bare):
    (bare / "mise.toml").write_text(
        '# les AGENTIK_* vivent dans agentik.toml\n[env]\nCOMPOSE_PROJECT_NAME = "x"\n[tasks."gates:backend"]\nrun = "true"\n'
    )
    assert config.load().raw == {}


def test_a_missing_value_names_the_file_key_and_the_override(bare):
    with pytest.raises(config.GateError, match=r"`backend\.dir` dans agentik\.toml \(ou AGENTIK_BACKEND_DIR\)"):
        config.load().lane("backend")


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


def test_the_readme_example_is_a_valid_file_that_uses_every_key(bare):
    """L'exemple commenté du contrat se charge, et aucune clé n'y manque (hors `frontend.src` et outils de mesure)."""
    readme = Path(config.__file__).with_name("README.md").read_text()
    (bare / "agentik.toml").write_text(readme.split("```toml\n")[1].split("```")[0])
    raw = config.load().raw
    documented = {var for keys in config.FILE_KEYS.values() for var, _ in keys.values()}
    assert documented - set(raw) == {"FRONTEND_SRC", "RADON_CMD", "JSCPD_CMD", "MUTMUT_CMD", "STRYKER_CMD"}
