"""Contrôle de run.py : gates en parallèle, tests lancés une fois par côté, tâche
facultative du projet (`mise run gates:<voie>`), mode hook (les deux protocoles,
compteur de refus commun, mémoire du vert).

Dépôt jetable, fausse commande de test qui compte ses lancements. git, radon et
jscpd (s'il est joignable) sont réels ; les tests `mise` sont sautés sans mise.

Lancer : uvx pytest gates/tests/test_run.py -q
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import config
import pytest
import run as launcher

RUN = Path(launcher.__file__)
FAKE = """\
import json, sys, pathlib
out, rc = sys.argv[1], int(sys.argv[2])
log = pathlib.Path(sys.argv[3]); log.write_text(log.read_text() + "x" if log.exists() else "x")
open(out + "/coverage.json", "w").write(json.dumps({"files": {}}))
sys.exit(rc)
"""


@pytest.fixture
def proj(repo, monkeypatch):
    """Projet backend seul ; jscpd remplacé par un faux qui ne trouve aucun clone."""
    fake = repo.parent / "fake_tests.py"
    fake.write_text(FAKE)
    jscpd = repo.parent / "fake_jscpd.py"
    jscpd.write_text(
        "import sys, json\nout = sys.argv[sys.argv.index('--output') + 1]\n"
        "open(out + '/jscpd-report.json', 'w').write(json.dumps({'duplicates': []}))\n"
    )
    monkeypatch.delenv("AGENTIK_FRONTEND_DIR")
    monkeypatch.setenv("AGENTIK_JSCPD_CMD", f"{sys.executable} {jscpd}")
    monkeypatch.setenv("MISE_TRUSTED_CONFIG_PATHS", str(repo))
    monkeypatch.setenv("AGENTIK_TMPDIR", str(repo.parent))

    def tests(rc=0):
        monkeypatch.setenv(
            "AGENTIK_BACKEND_TEST_CMD", f"{sys.executable} {fake} {{out}} {rc} {repo.parent / 'runs.log'}"
        )

    tests(0)

    class Proj(type(repo)):
        pass

    p = Proj(repo)
    p.tests, p.runs = tests, lambda: len((repo.parent / "runs.log").read_text())
    return p


def test_all_green(proj, capsys):
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    out = capsys.readouterr().out
    for name in ("tests gelés", "désactivations", "duplication", "complexité backend", "tests+couverture+risque backend"):
        assert f"] {name} (" in out
    assert "VERT : 5/5" in out and "absente — ignorée" in out
    assert proj.runs() == 1  # la suite n'a tourné qu'UNE fois


def test_one_failure_blocks_but_every_gate_still_reports(proj, capsys):
    (proj / "backend/src/services/x.py").write_text("def f(x):\n    return x  # type: ignore\n")
    (proj / "backend/tests/test_x.py").write_text("def test_f():\n    assert 1 == 1\n")
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "[KO      ] désactivations" in out and "[KO      ] tests gelés" in out
    assert "[OK      ] complexité backend" in out and "BLOQUÉ : 2/5" in out


def test_red_suite_blocks(proj, capsys):
    proj.tests(rc=1)
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    assert "suite backend rouge" in capsys.readouterr().out


def test_a_gate_that_cannot_run_blocks(proj, capsys, monkeypatch):
    monkeypatch.setenv("AGENTIK_JSCPD_CMD", "jscpd-qui-n-existe-pas")
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "[ERREUR  ] duplication" in out and "n'a pas pu tourner" in out


def test_unknown_base_blocks_with_a_clear_message(proj, capsys):
    assert launcher.main(["--base", "deadbeefdeadbeef", "backend"]) == 1
    assert "commit de base introuvable" in capsys.readouterr().out


def test_unconfigured_lane_blocks(proj, capsys):
    assert launcher.main(["--base", "HEAD", "frontend"]) == 1
    assert "AGENTIK_FRONTEND_DIR" in capsys.readouterr().out


mise = pytest.mark.skipif(not shutil.which("mise"), reason="mise absent")


def mise_task(proj, body):
    (proj / "mise.toml").write_text(f'[tasks."gates:backend"]\nrun = """{body}"""\n')


@mise
def test_project_task_present_and_green(proj, capsys):
    mise_task(proj, "echo lint-ok")
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    out = capsys.readouterr().out
    assert "[OK      ] mise run gates:backend" in out and "VERT : 6/6" in out


@mise
def test_project_task_failing_blocks_with_its_message(proj, capsys):
    mise_task(proj, "echo 'ruff: 3 erreurs dans api/x.py' ; exit 1")
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "mise run gates:backend" in out and "ruff: 3 erreurs dans api/x.py" in out and "BLOQUÉ" in out


@mise
def test_project_task_runs_even_when_an_agentik_gate_blocks(proj, capsys):
    """Lint cassé ET gate d'agentik rouge : le rapport montre les deux d'un coup,
    l'agent ne corrige pas en deux temps."""
    mise_task(proj, "echo 'ruff: 3 erreurs dans api/x.py' ; exit 1")
    (proj / "backend/src/services/x.py").write_text("def f(x):\n    return x  # noqa\n")
    for extra in ([], ["--always-project"]):  # l'option reste acceptée, sans effet
        assert launcher.main(["--base", "HEAD", *extra, "backend"]) == 1
        out = capsys.readouterr().out
        assert "[KO      ] désactivations" in out and "[KO      ] mise run gates:backend" in out
        assert "ruff: 3 erreurs dans api/x.py" in out and "BLOQUÉ : 3/6" in out
        assert "non lancée" not in out


@mise
def test_project_task_runs_while_the_agentik_gates_run(proj, capsys, monkeypatch):
    """La tâche du projet et la suite de tests s'attendent l'une l'autre : chacune
    ne finit verte que si l'autre a démarré pendant qu'elle tournait."""
    tmp = proj.parent
    wait = "for i in $(seq 100); do [ -e {other} ] && exit 0; sleep 0.1; done; echo jamais-vu; exit 1"
    mise_task(proj, f"touch {tmp}/task.started; " + wait.format(other=tmp / "tests.started"))
    suite = tmp / "slow_tests.sh"
    suite.write_text(
        f"touch {tmp}/tests.started; echo '{{\"files\": {{}}}}' > $1/coverage.json\n"
        + wait.format(other=tmp / "task.started") + "\n"
    )
    monkeypatch.setenv("AGENTIK_BACKEND_TEST_CMD", f"sh {suite} {{out}}")
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    out = capsys.readouterr().out
    assert "[OK      ] mise run gates:backend" in out and "VERT : 6/6" in out


@mise
def test_project_task_crashing_blocks(proj, capsys):
    mise_task(proj, "commande-qui-n-existe-pas-du-tout")
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    assert "[PLANTAGE] mise run gates:backend" in capsys.readouterr().out


@mise
def test_broken_mise_config_blocks(proj, capsys):
    (proj / "mise.toml").write_text("[tasks\nceci n'est pas du toml")
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out  # la configuration n'y est plus lue : c'est la tâche qui ne se liste pas
    assert "[PLANTAGE] gates:backend" in out and "impossible de lister les tâches mise" in out


def test_a_project_still_configured_in_mise_toml_is_told_to_migrate(proj, capsys):
    (proj / "mise.toml").write_text('[env]\nAGENTIK_SEUIL_COMPLEXITE = "3"\n')
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "n'a pas pu tourner" in out and "Migre ces valeurs" in out and "agentik.toml" in out


def test_agentik_toml_is_part_of_the_green_memory(proj):
    (proj / ".gitignore").write_text("agentik.toml\n")  # même ignoré par git, son contenu compte
    sh_commit(proj)
    (proj / "agentik.toml").write_text("# un\n")
    assert hook(proj).stdout == "" and hook(proj).stdout == "" and proj.runs() == 1
    (proj / "agentik.toml").write_text("# deux\n")
    assert hook(proj).stdout == "" and proj.runs() == 2


@mise
def test_other_tasks_do_not_count_as_the_extension_point(proj, capsys):
    (proj / "mise.toml").write_text('[tasks.local]\nrun = "exit 1"\n')
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    assert "absente — ignorée" in capsys.readouterr().out


# ── mode hook (Stop / SubagentStop) ──────────────────────────────────────────


def hook(proj, noted=True, **extra):
    """Rejoue un hook. `noted` : le garde a noté que cet agent a écrit dans `proj`."""
    ev = {"cwd": str(proj), "hook_event_name": "SubagentStop", "session_id": "s1", "agent_id": "a1",
          "agent_type": "dev-fastapi", "stop_hook_active": False, **extra}
    if noted and ev.get("agent_id"):
        config.state_file(ev, "root").write_text(str(proj))
    return subprocess.run([sys.executable, str(RUN), "--hook", "--base", "HEAD", "backend"],
                          input=json.dumps(ev), capture_output=True, text=True)


def test_hook_green_is_silent(proj):
    r = hook(proj)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_hook_blocks_with_decision_json_then_releases_after_the_limit(proj, monkeypatch):
    monkeypatch.setenv("AGENTIK_MAX_BLOCKS", "2")
    (proj / "backend/src/services/x.py").write_text("def f(x):\n    return x  # noqa\n")
    for n in (1, 2):
        r = hook(proj)
        out = json.loads(r.stdout)
        assert r.returncode == 0 and out["decision"] == "block"
        assert "désactivations" in out["reason"] and f"Refus {n}/2" in out["reason"]
    released = json.loads(hook(proj).stdout)
    assert "decision" not in released and "toujours rouges" in released["systemMessage"]
    assert json.loads(hook(proj, agent_id="a2").stdout)["decision"] == "block"  # compteur par agent


def test_hook_cannot_run_blocks(proj, monkeypatch):
    monkeypatch.delenv("AGENTIK_BACKEND_DIR")
    out = json.loads(hook(proj).stdout)
    assert out["decision"] == "block" and "AGENTIK_BACKEND_DIR" in out["reason"]


def test_hook_that_cannot_run_is_released_after_the_limit_too(proj, monkeypatch):
    """Un lanceur qui ne peut pas tourner (configuration) ne se corrige pas en
    insistant : la limite de boucle s'applique aussi à ce cas."""
    monkeypatch.delenv("AGENTIK_BACKEND_DIR")
    monkeypatch.setenv("AGENTIK_MAX_BLOCKS", "1")
    assert json.loads(hook(proj).stdout)["decision"] == "block"
    released = json.loads(hook(proj).stdout)
    assert "decision" not in released and "AGENTIK_BACKEND_DIR" in released["systemMessage"]


def test_hook_default_limit_is_three_and_the_last_refusal_says_so(proj):
    (proj / "backend/src/services/x.py").write_text("def f(x):\n    return x  # noqa\n")
    reasons = [json.loads(hook(proj).stdout).get("reason", "") for _ in range(3)]
    assert all(f"Refus {n}/3" in r for n, r in zip((1, 2, 3), reasons))
    assert "dernier refus" not in reasons[1] and "dernier refus" in reasons[2]
    assert "decision" not in json.loads(hook(proj).stdout)  # quatrième arrêt : libre
    assert launcher.main(["--base", "HEAD", "backend"]) == 1  # le verdict, lui, reste rouge


def test_hook_a_green_turn_resets_the_count(proj, monkeypatch):
    monkeypatch.setenv("AGENTIK_MAX_BLOCKS", "2")
    src = proj / "backend/src/services/x.py"
    for _ in range(2):  # rouge, vert, rouge, vert : jamais deux refus CONSÉCUTIFS
        src.write_text("def f(x):\n    return x  # noqa\n")
        assert "Refus 1/2" in json.loads(hook(proj).stdout)["reason"]
        src.write_text("def f(x):\n    return x\n")
        assert hook(proj).stdout == ""


def test_hook_measures_the_tree_the_agent_wrote_in_not_cwd(proj, monkeypatch):
    """Sous-agent : `cwd` = dépôt principal (propre), écritures dans le worktree de
    la tâche. Le verdict porte sur le worktree."""
    from conftest import sh

    import guard

    wt = proj.parent / "proj-wt" / "tache"
    sh(proj, "git", "worktree", "add", "-q", "-b", "tache", str(wt))
    monkeypatch.delenv("AGENTIK_ROOT")
    (wt / "backend/src/services/x.py").write_text("def f(x):\n    return x  # noqa\n")
    assert hook(proj, noted=False).stdout == ""  # rien de noté : rien n'est mesuré
    ids = {"session_id": "s1", "agent_id": "a1", "agent_type": "qa-author"}
    assert guard.decide({"cwd": str(proj), "tool_name": "Write", **ids,
                         "tool_input": {"file_path": str(wt / "backend/tests/test_n.py"), "content": "x = 1"}}) is None
    out = json.loads(hook(proj, noted=False).stdout)
    assert out["decision"] == "block" and f"arbre mesuré : {wt}" in out["reason"]
    assert "backend/src/services/x.py:2" in out["reason"]


# ── hook PreToolUse sur SubagentHandback : avant la remise du rapport ────────

RED = "def f(x):\n    return x  # noqa\n"


def handback(proj, **extra):
    return hook(proj, hook_event_name="PreToolUse", tool_name="SubagentHandback",
                tool_input={"message": "rapport"}, **extra)


def test_handback_green_passes_silently(proj):
    r = handback(proj)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_handback_red_is_held_back_with_exit_2_and_the_reason_on_stderr(proj):
    (proj / "backend/src/services/x.py").write_text(RED)
    r = handback(proj)
    assert r.returncode == 2 and r.stdout == ""
    assert "Rapport retenu" in r.stderr and "désactivations" in r.stderr
    assert "Refus 1/3" in r.stderr and "rends ton rapport à nouveau" in r.stderr
    assert "dernière retenue" not in r.stderr


def test_handback_that_cannot_run_is_held_back_too(proj, monkeypatch):
    monkeypatch.delenv("AGENTIK_BACKEND_DIR")
    r = handback(proj)
    assert r.returncode == 2 and "AGENTIK_BACKEND_DIR" in r.stderr


def test_the_refusal_count_is_shared_by_both_hooks(proj):
    """Stop, remise, Stop : trois refus EN TOUT, puis le rapport passe. L'arrêt
    qui suit ne relance rien et ne refuse pas : l'arbre n'a pas changé."""
    (proj / "backend/src/services/x.py").write_text(RED)
    assert "Refus 1/3" in json.loads(hook(proj).stdout)["reason"]
    second = handback(proj)
    assert second.returncode == 2 and "Refus 2/3" in second.stderr
    third = json.loads(hook(proj).stdout)
    assert "Refus 3/3" in third["reason"] and "dernier refus" in third["reason"]
    passed = handback(proj)
    assert passed.returncode == 0 and passed.stderr == ""
    assert "son rapport est transmis" in json.loads(passed.stdout)["systemMessage"]
    runs = proj.runs()
    after = hook(proj)  # SubagentStop juste après la remise
    assert after.returncode == 0 and "decision" not in json.loads(after.stdout)
    assert proj.runs() == runs
    assert handback(proj, agent_id="a2").returncode == 2  # un autre agent a son compteur


def test_the_last_handback_refusal_asks_for_the_red_gates_in_the_report(proj):
    (proj / "backend/src/services/x.py").write_text(RED)
    errs = [handback(proj).stderr for _ in range(3)]
    assert "dernière retenue" not in errs[1] and "Refus 3/3" in errs[2]
    assert "dernière retenue" in errs[2] and "quelles gates restent rouges et pourquoi" in errs[2]
    assert handback(proj).returncode == 0


def test_handback_is_never_held_back_more_than_three_times(proj, monkeypatch):
    """Claude Code ne redemande le rapport que trois fois : au-delà l'agent
    finirait sans rapport, quelle que soit AGENTIK_MAX_BLOCKS."""
    monkeypatch.setenv("AGENTIK_MAX_BLOCKS", "5")
    (proj / "backend/src/services/x.py").write_text(RED)
    assert [handback(proj).returncode for _ in range(4)] == [2, 2, 2, 0]


def test_after_the_release_a_changed_tree_starts_a_new_cycle(proj, monkeypatch):
    monkeypatch.setenv("AGENTIK_MAX_BLOCKS", "1")
    (proj / "backend/src/services/x.py").write_text(RED)
    assert [handback(proj).returncode for _ in range(3)] == [2, 0, 0]
    (proj / "backend/src/services/x.py").write_text(RED + "# encore\n")
    again = handback(proj)
    assert again.returncode == 2 and "Refus 1/1" in again.stderr


# ── un sous-agent qui n'a rien écrit n'est pas jugé ──────────────────────────


@pytest.mark.parametrize("event", ["PreToolUse", "SubagentStop"])
def test_a_subagent_that_wrote_nothing_passes_unmeasured_and_uncounted(proj, event):
    """Il s'arrête tôt (question, blocage) : `cwd` est le dossier de la session de
    l'orchestrateur, pas son arbre. Rouge ou non, on ne le mesure pas."""
    (proj / "backend/src/services/x.py").write_text(RED)  # modifications de quelqu'un d'autre
    for _ in range(4):
        r = hook(proj, noted=False, hook_event_name=event)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not (proj.parent / "runs.log").exists()
    assert not config.state_file({"session_id": "s1", "agent_id": "a1"}, "blocks").exists()
    assert "Refus 1/3" in handback(proj).stderr  # dès qu'il a écrit : jugé, premier refus


def test_a_subagent_that_wrote_nothing_passes_even_outside_any_project(proj, tmp_path):
    r = hook(proj, noted=False, cwd=str(tmp_path))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_the_main_session_is_still_measured_in_cwd(proj):
    """Sans `agent_id` (agent lancé comme session principale), `cwd` est son dossier."""
    (proj / "backend/src/services/x.py").write_text(RED)
    out = json.loads(hook(proj, agent_id=None).stdout)
    assert out["decision"] == "block" and f"arbre mesuré : {proj}" in out["reason"]


def test_a_noted_root_that_no_longer_exists_is_not_measured(proj):
    ev = {"session_id": "s1", "agent_id": "a1"}
    config.state_file(ev, "root").write_text(str(proj.parent / "worktree-supprimé"))
    assert hook(proj, noted=False).stdout == ""


# ── mémoire du vert : ne rien relancer quand rien n'a changé ─────────────────


def test_green_is_reused_by_the_next_hook_of_the_same_agent(proj):
    assert handback(proj).returncode == 0 and proj.runs() == 1
    r = hook(proj)  # SubagentStop juste après
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "") and proj.runs() == 1
    assert hook(proj, agent_id="a2").stdout == "" and proj.runs() == 2  # mémoire par agent


def test_red_is_never_reused(proj):
    (proj / "backend/src/services/x.py").write_text(RED)
    assert handback(proj).returncode == 2 and handback(proj).returncode == 2
    assert proj.runs() == 2


def test_a_launcher_error_is_never_reused(proj, monkeypatch):
    monkeypatch.setenv("AGENTIK_JSCPD_CMD", "jscpd-qui-n-existe-pas")
    assert handback(proj).returncode == 2 and handback(proj).returncode == 2
    assert proj.runs() == 2


def test_a_manual_run_ignores_the_memory_unless_asked(proj, capsys):
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    assert proj.runs() == 2  # l'orchestrateur mesure pour de bon
    assert launcher.main(["--base", "HEAD", "--cache", "backend"]) == 0
    capsys.readouterr()
    assert launcher.main(["--base", "HEAD", "--cache", "backend"]) == 0
    assert proj.runs() == 3 and "gates non relancées" in capsys.readouterr().out


def test_no_cache_turns_the_memory_off_in_hook_mode(proj):
    for _ in range(2):
        ev = {"cwd": str(proj), "hook_event_name": "SubagentStop", "session_id": "s1"}
        subprocess.run([sys.executable, str(RUN), "--hook", "--no-cache", "--base", "HEAD", "backend"],
                       input=json.dumps(ev), capture_output=True, text=True, check=True)
    assert proj.runs() == 2


@pytest.mark.parametrize("change", ["suivi", "non suivi", "configuration", "commit", "plan"])
def test_the_memory_is_invalidated_by(proj, monkeypatch, change):
    assert hook(proj).stdout == "" and hook(proj).stdout == "" and proj.runs() == 1
    extra = []
    if change == "suivi":
        (proj / "front/src/utils/a.ts").write_text("export const a = 2\n")
    elif change == "non suivi":
        (proj / "notes.txt").write_text("nouveau\n")
    elif change == "configuration":
        monkeypatch.setenv("AGENTIK_SEUIL_COMPLEXITE", "9")
    elif change == "commit":
        (proj / "front/src/utils/a.ts").write_text("export const a = 2\n")
        assert hook(proj).stdout == "" and proj.runs() == 2
        sh_commit(proj)  # même contenu, mais HEAD a bougé
        assert hook(proj).stdout == "" and proj.runs() == 3
        return
    else:
        extra = ["--lenient-tests"]
    ev = {"cwd": str(proj), "hook_event_name": "SubagentStop", "session_id": "s1", "agent_id": "a1"}
    r = subprocess.run([sys.executable, str(RUN), "--hook", *extra, "--base", "HEAD", "backend"],
                       input=json.dumps(ev), capture_output=True, text=True)
    assert r.stdout == "" and proj.runs() == 2


def test_an_untracked_file_edited_again_invalidates_the_memory(proj):
    (proj / "notes.txt").write_text("un\n")
    assert hook(proj).stdout == "" and proj.runs() == 1
    (proj / "notes.txt").write_text("deux\n")  # `git status` rend la même sortie : seul le contenu diffère
    assert hook(proj).stdout == "" and proj.runs() == 2


# ── fichiers protégés : dans le plan des agents, pas dans celui lancé à la main ──


def lock(proj, text="version = 1\n"):
    (proj / "backend/uv.lock").write_text(text)


def test_a_lock_changed_by_a_command_holds_back_the_report_of_a_dev(proj):
    lock(proj)
    sh_commit(proj)
    assert handback(proj).returncode == 0  # verrou intact
    lock(proj, "version = 1\nrevision = 3\n")  # `uv run` l'a réécrit
    r = handback(proj)
    assert r.returncode == 2 and "[KO      ] fichiers protégés" in r.stderr
    assert "backend/uv.lock (verrou de dépendances, modifié)" in r.stderr
    assert "git checkout" in r.stderr and "uv run --no-sync" in r.stderr
    lock(proj)  # restauré
    assert handback(proj).returncode == 0


def test_the_author_plan_refuses_a_changed_lock_too(proj, monkeypatch):
    lock(proj)
    sh_commit(proj)
    lock(proj, "autre\n")
    ev = {"cwd": str(proj), "hook_event_name": "SubagentStop", "session_id": "s1", "agent_id": "q1"}
    config.state_file(ev, "root").write_text(str(proj))
    r = subprocess.run([sys.executable, str(RUN), "--hook", "--base", "HEAD", "--author", "all"],
                       input=json.dumps(ev), capture_output=True, text=True)
    reason = json.loads(r.stdout)["reason"]
    assert "[KO      ] fichiers protégés" in reason and "[OK      ] tests rouges" in reason


def test_by_hand_the_orchestrator_may_change_a_lock_unless_it_asks(proj, capsys):
    """À la main l'arbre contient aussi les changements de l'orchestrateur : la
    vérification n'est pas dans le plan, sauf `--locks`. `--no-locks` la retire d'un hook."""
    lock(proj)
    assert launcher.main(["--base", "HEAD", "backend"]) == 0
    assert "fichiers protégés" not in capsys.readouterr().out
    assert launcher.main(["--base", "HEAD", "--locks", "backend"]) == 1
    out = capsys.readouterr().out
    assert "[KO      ] fichiers protégés" in out and "backend/uv.lock (verrou de dépendances, créé)" in out
    ev = {"cwd": str(proj), "hook_event_name": "SubagentStop", "session_id": "s1"}
    r = subprocess.run([sys.executable, str(RUN), "--hook", "--no-locks", "--base", "HEAD", "backend"],
                       input=json.dumps(ev), capture_output=True, text=True)
    assert r.stdout == ""


# ── options des tests gelés et plan de l'auteur de tests ─────────────────────


def test_frozen_tests_are_strict_by_default(proj, capsys):
    test = proj / "backend/tests/test_x.py"
    test.write_text("from services.x import f\n\n\ndef test_f():\n    assert True\n")
    sh_commit(proj)
    test.write_text("from services.y import f\n\n\ndef test_f():\n    assert True\n")
    assert launcher.main(["--base", "HEAD", "backend"]) == 1
    assert "[KO      ] tests gelés" in capsys.readouterr().out
    assert launcher.main(["--base", "HEAD", "--strict-tests", "backend"]) == 1  # accepté, sans effet
    capsys.readouterr()
    assert launcher.main(["--base", "HEAD", "--lenient-tests", "backend"]) == 0
    assert "[OK      ] tests gelés" in capsys.readouterr().out


def sh_commit(proj):
    for cmd in (("add", "-A"), ("commit", "-qm", "gel")):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *cmd], cwd=proj, check=True)


def test_author_plan_checks_red_tests_and_not_the_suite(proj, capsys, monkeypatch):
    monkeypatch.setenv(
        "AGENTIK_BACKEND_TESTFILE_CMD",
        f"{sys.executable} -m pytest -q -p no:cacheprovider --junitxml={{out}}/report.xml {{file}}",
    )
    proj.tests(rc=1)  # suite rouge : normal avant l'implémentation, et pas lancée ici
    (proj / "backend/tests/test_new.py").write_text("def test_wanted():\n    assert 1 == 2\n")
    assert launcher.main(["--base", "HEAD", "--author", "all"]) == 0
    out = capsys.readouterr().out
    assert "[OK      ] tests rouges" in out and "[OK      ] désactivations" in out and "VERT : 2/2" in out
    assert "tests+couverture" not in out and not (proj.parent / "runs.log").exists()

    (proj / "backend/tests/test_new.py").write_text("def test_wanted():\n    assert 1 == 1  # noqa\n")
    assert launcher.main(["--base", "HEAD", "--author", "all"]) == 1
    out = capsys.readouterr().out
    assert "[KO      ] tests rouges" in out and "déjà vert" in out and "[KO      ] désactivations" in out
