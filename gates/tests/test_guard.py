"""Rejoue des événements `PreToolUse` de Claude Code (Write / Edit / Bash) contre
guard.decide() et vérifie le verdict.

Porté de HiLite `.opencode/pipeline/tests/test_guardrails_eval.py`. Deux groupes :
  - règles génériques, sur un dépôt jetable et un architecture.json minimal ;
  - les cas réels d'origine (couches de HiLite), rejoués en LECTURE sur une copie
    du projet (fixture `project`, sautés sans elle).
Les cas `apply_patch`, STATE, SCOPE et « figé à l'étape » ont disparu avec leurs
règles. Les cas frontend ne lancent plus ESLint.

Lancer : uvx pytest gates/tests/test_guard.py -q
"""

import base64
import json
import subprocess
import sys
from pathlib import Path

import guard as g
import pytest
from conftest import sh

GUARD = Path(g.__file__)

ARCH = {
    "backend": {
        "src": "backend/src",
        "allowed": {"models": [], "services": ["models"], "api": ["services", "models"]},
        "capabilities": {"web": {"layers": ["api"], "modules": ["fastapi"]}},
        "kinds": {"model": {"layers": ["models"]}},
    },
    "frontend": {
        "src": "front/src",
        "allowed": {"utils": [], "lib": ["utils"], "services": ["lib", "utils"],
                    "components": ["utils"], "pages": ["components", "services", "utils"]},
        "capabilities": {
            "network": {"layers": ["services", "lib"], "globals": ["fetch"], "modules": ["lib/apiClient"]},
            "deprecated_ui": {"layers": [], "modules": ["components/OldSpinner"], "$fix": "utiliser ui/Spinner"},
        },
        "kinds": {"hook": {"layers": []}},
    },
}


@pytest.fixture
def root(repo):
    (repo / "architecture.json").write_text(json.dumps(ARCH))
    return repo


def write(root, path, content, **extra):
    return {"cwd": str(root), "tool_name": "Write",
            "tool_input": {"file_path": str(root / path), "content": content}, **extra}


def edit(root, path, new, old="", **extra):
    return {"cwd": str(root), "tool_name": "Edit",
            "tool_input": {"file_path": str(root / path), "old_string": old, "new_string": new,
                           "replace_all": False}, **extra}


def append(root, path, added, **extra):
    """Edit réaliste sur un fichier existant : insère `added` après sa première ligne."""
    first = (Path(root) / path).read_text().splitlines()[0]
    return edit(root, path, f"{first}\n{added}", old=first, **extra)


def bash(root, command, **extra):
    return {"cwd": str(root), "tool_name": "Bash", "tool_input": {"command": command}, **extra}


def b64(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


DEMO_JWT = f"{b64({'alg': 'HS256'})}.{b64({'iss': 'supabase-demo', 'role': 'anon'})}.sigsigsigsigsig"
REAL_JWT = f"{b64({'alg': 'HS256'})}.{b64({'iss': 'supabase', 'role': 'service_role'})}.sigsigsigsigsig"
DEV = {"agent_type": "dev-fastapi"}
QA = {"agent_type": "qa-author"}


def verdict(ev, role=None):
    v = g.decide(ev, role)
    return ("DENY", f"[{v[0]}] {v[1]}") if v else ("ALLOW", "")


def check(ev, action, fragment="", role=None):
    got, reason = verdict(ev, role)
    assert got == action, reason
    assert fragment in reason


# ── secrets ──────────────────────────────────────────────────────────────────


def test_secret_stripe_key(root):
    check(write(root, "backend/src/services/p.py", 'KEY = "sk_live_51HxAbCdEfGhIjKlMn"'), "DENY", "SECRET")


def test_secret_real_jwt(root):
    check(edit(root, "backend/src/services/p.py", f'X = "{REAL_JWT}"'), "DENY", "SECRET")


def test_secret_former_false_positive(root):
    check(edit(root, "backend/src/services/p.py", "user = self.supabase.auth.get_user(token)"), "ALLOW")


def test_secret_exceptions_come_from_the_project_not_from_the_code(root, monkeypatch):
    """L'original autorisait en dur le JWT `supabase-demo` et une clé de la pile
    locale de HiLite. Ici : refusés par défaut, autorisés si le projet le déclare."""
    key = 'K = "sb_secret_N7UND0UgjKTVK-Uodkm0Hg_xSvEMPvz"'
    check(edit(root, "backend/tests/p.py", f'X = "{DEMO_JWT}"'), "DENY", "SECRET")
    check(edit(root, "backend/tests/p.py", key), "DENY", "SECRET")
    monkeypatch.setenv("AGENTIK_SECRET_ALLOW_JWT_ISS", "supabase-demo")
    monkeypatch.setenv("AGENTIK_SECRET_ALLOW", "sb_secret_N7UND0UgjKTVK-Uodkm0Hg_xSvEMPvz")
    check(edit(root, "backend/tests/p.py", f'X = "{DEMO_JWT}"'), "ALLOW")
    check(edit(root, "backend/tests/p.py", key), "ALLOW")
    check(edit(root, "backend/tests/p.py", f'X = "{REAL_JWT}"'), "DENY", "SECRET")


# ── commandes ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cmd", ["rm -rf /tmp/x", "git push --force origin x", "git push -f",
                                 "psql -c 'DROP TABLE users'", "psql -c 'truncate clips'"])
def test_destructive_commands_are_refused_for_everyone(root, cmd):
    check(bash(root, cmd), "DENY", "DESTRUCT")


@pytest.mark.parametrize("cmd", ["git commit -m x", "git -C backend commit -am x", "cd a && git push",
                                 "git -c user.name=x commit -m y", "FOO=1 git push origin tache"])
def test_commit_and_push_are_refused_to_subagents_only(root, cmd):
    check(bash(root, cmd, **DEV), "DENY", "GIT")
    check(bash(root, cmd, agent_type="evaluateur"), "DENY", "GIT")  # tout sous-agent
    check(bash(root, cmd), "ALLOW")  # l'orchestrateur (pas d'agent_type) commite


@pytest.mark.parametrize("cmd", ["git status", "git diff HEAD", "git log --oneline -3", "git stash list",
                                 "grep -rn 'git commit' docs/", "echo commit && git show HEAD"])
def test_other_git_commands_pass(root, cmd):
    check(bash(root, cmd, **DEV), "ALLOW")


@pytest.mark.parametrize("cmd", ["mise run local", "mise stack:up", "docker compose up -d", "docker-compose down",
                                 "cd backend && docker compose -f x.yml up", "supabase start", "supabase stop",
                                 "supabase db reset", "npx supabase db reset", "sudo docker compose restart api"])
def test_service_commands_are_refused_to_subagents_only(root, cmd):
    check(bash(root, cmd, **DEV), "DENY", "SERVICE")
    check(bash(root, cmd, **QA), "DENY", "SERVICE")
    check(bash(root, cmd), "ALLOW")


@pytest.mark.parametrize("cmd", ["supabase status", "supabase db diff", "docker ps", "mise exec -- pytest -q",
                                 "mise which python", "grep -n mise notes.md", "uv run pytest tests -q",
                                 "cat docs/mise-en-place.md"])
def test_harmless_commands_pass(root, cmd):
    check(bash(root, cmd, **DEV), "ALLOW")


# ── tests gelés / rôle qa ────────────────────────────────────────────────────


def test_dev_cannot_edit_or_rewrite_a_test_present_at_the_freeze(root):
    check(edit(root, "backend/tests/test_x.py", "assert False", old="assert True", **DEV), "DENY", "GEL")
    check(write(root, "front/src/utils/a.test.ts", "it.skip('a', () => {})", agent_type="dev-react"), "DENY", "GEL")


def test_dev_can_add_a_new_test_and_edit_it_again(root):
    check(write(root, "backend/tests/test_new.py", "def test_n():\n    assert 1\n", **DEV), "ALLOW")
    (root / "backend/tests/test_new.py").write_text("def test_n():\n    assert 1\n")
    check(edit(root, "backend/tests/test_new.py", "assert 2", old="assert 1", **DEV), "ALLOW")


def test_freeze_commit_can_be_given_explicitly(root, monkeypatch):
    """Un test commité APRÈS le gel n'est pas gelé si le gel est nommé."""
    freeze = sh(root, "git", "rev-parse", "HEAD").strip()
    (root / "backend/tests/test_later.py").write_text("def test_l():\n    assert 1\n")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "later")
    ev = edit(root, "backend/tests/test_later.py", "assert 2", old="assert 1", **DEV)
    check(ev, "DENY", "GEL")  # défaut : gel = HEAD
    monkeypatch.setenv("AGENTIK_FREEZE", freeze)
    check(ev, "ALLOW")


def test_frozen_rule_only_binds_the_dev_role(root):
    ev = edit(root, "backend/tests/test_x.py", "assert False", old="assert True")
    check(ev, "ALLOW")  # session principale
    check({**ev, **QA}, "ALLOW")  # qa-author : l'orchestrateur lui a demandé
    check(ev, "DENY", "GEL", role="dev")  # rôle forcé par --role
    check({**ev, "agent_type": "mon-dev"}, "ALLOW")


def test_roles_can_be_remapped_by_the_project(root, monkeypatch):
    monkeypatch.setenv("AGENTIK_ROLES", "mon-dev=dev")
    ev = edit(root, "backend/tests/test_x.py", "assert False", old="assert True", agent_type="mon-dev")
    check(ev, "DENY", "GEL")


def test_qa_only_writes_tests(root):
    check(write(root, "backend/src/services/y.py", "x = 1\n", **QA), "DENY", "TESTS")
    check(write(root, "backend/tests/test_y.py", "def test_y():\n    assert 0\n", **QA), "ALLOW")
    check(write(root, "front/src/utils/b.test.ts", "it('b', () => {})", **QA), "ALLOW")


def test_frozen_rule_without_test_patterns_fails_closed(root, monkeypatch):
    monkeypatch.delenv("AGENTIK_BACKEND_TESTS")
    with pytest.raises(g.GateError, match="AGENTIK_BACKEND_TESTS"):
        g.decide(edit(root, "backend/tests/test_x.py", "x", **DEV))


# ── couches, architecture.json minimal ───────────────────────────────────────

LAYER_CASES = [
    ("back: arête autorisée", "backend/src/api/p.py", "from services.x import f", "ALLOW", ""),
    ("back: arête interdite", "backend/src/models/p.py", "from api.routes import r", "DENY", "models/ ne peut pas importer api/"),
    ("back: capacité", "backend/src/services/p.py", "from fastapi import HTTPException", "DENY", "capacité web"),
    ("back: genre", "backend/src/services/p.py", "from pydantic import BaseModel\n\n\nclass P(BaseModel):\n    x: int", "DENY", "genre model"),
    ("back: fichier non analysable", "backend/src/models/p.py", "def (", "ALLOW", ""),
    ("back: nouvelle couche", "backend/src/helpers/p.py", "x = 1", "DENY", "non déclarée"),
    ("back: point d'entrée", "backend/src/run.py", "from api.routes import r", "ALLOW", ""),
    ("front: arête interdite", "front/src/utils/p.ts", "import { A } from '../components/A'", "DENY", "utils/ ne peut pas importer components/"),
    ("front: arête autorisée", "front/src/pages/p.tsx", "import { A } from '../components/A'", "ALLOW", ""),
    ("front: ré-export interdit", "front/src/utils/p.ts", "export * from '../services/s'", "DENY", "ne peut pas importer services/"),
    ("front: import() interdit", "front/src/utils/p.ts", "const m = () => import('../pages/P')", "DENY", "ne peut pas importer pages/"),
    ("front: import multi-lignes", "front/src/utils/p.ts", "import {\n  A,\n  B,\n} from '../components/A'", "DENY", "components/"),
    ("front: import de type", "front/src/utils/p.ts", "import type { A } from '../components/A'", "DENY", "components/"),
    ("front: import en commentaire", "front/src/utils/p.ts", "// import { A } from '../components/A'\n/*\nimport { B } from '../components/B'\n*/", "ALLOW", ""),
    ("front: import dans une chaîne", "front/src/utils/p.ts", "export const doc = `\nimport { A } from '../components/A'\n`", "ALLOW", ""),
    ("front: même couche", "front/src/utils/deep/p.ts", "import { a } from '../a'", "ALLOW", ""),
    ("front: paquet tiers", "front/src/utils/p.ts", "import { x } from 'components/A'", "ALLOW", ""),
    ("front: point d'entrée", "front/src/App.tsx", "import { S } from './services/s'", "ALLOW", ""),
    ("front: fichier de test", "front/src/utils/p.test.ts", "import { A } from '../components/A'", "ALLOW", ""),
    ("front: nouvelle couche", "front/src/shared/x.ts", "export const x = 1", "DENY", "non déclarée"),
    ("front: capacité par module", "front/src/pages/p.tsx", "import { api } from '../lib/apiClient'", "DENY", "pages/ ne peut pas importer lib/"),
    ("front: module déprécié", "front/src/pages/p.tsx", "import { OldSpinner } from '../components/OldSpinner'", "DENY", "utiliser ui/Spinner"),
    # ── ÉCART connu : ces règles demandent un AST, elles restent à ESLint en fin de tour ──
    ("front: capacité par global (non couverte)", "front/src/pages/p.tsx", "export const load = () => fetch('/x')", "ALLOW", ""),
    ("front: genre hook (non couvert)", "front/src/pages/p.tsx", "export function useProbe() { return 1 }", "ALLOW", ""),
]


@pytest.mark.parametrize("path,content,action,fragment", [c[1:] for c in LAYER_CASES], ids=[c[0] for c in LAYER_CASES])
def test_layers(root, path, content, action, fragment):
    check(write(root, path, content), action, fragment)


def test_layers_only_gained_violations_are_refused(root):
    """Dette existante : le fichier reste éditable tant qu'il n'ajoute rien."""
    debt = root / "front/src/utils/debt.ts"
    debt.write_text("import { A } from '../components/A'\nexport const a = 1\n")
    check(append(root, "front/src/utils/debt.ts", "export const neutral = 1"), "ALLOW")
    # une occurrence de plus de la même arête : refusée, comme le gel par compte d'ESLint
    check(append(root, "front/src/utils/debt.ts", "import { B } from '../components/B'"), "DENY", "2 dans le fichier, 1 avant")
    back = root / "backend/src/services/debt.py"
    back.write_text("from fastapi import HTTPException\n")
    check(append(root, "backend/src/services/debt.py", "from fastapi import Depends"), "ALLOW")
    check(append(root, "backend/src/services/debt.py", "from api.routes import r"), "DENY", "api/")


def test_edit_replace_all_is_reconstructed(root):
    f = root / "front/src/utils/r.ts"
    f.write_text("import { a } from './a'\nimport { b } from './a'\n")
    ev = edit(root, "front/src/utils/r.ts", "'../components/A'", old="'./a'")
    ev["tool_input"]["replace_all"] = True
    check(ev, "DENY", "2 dans le fichier, 0 avant")


def test_missing_architecture_blocks_a_dev_but_not_the_main_session(repo):
    with pytest.raises(g.GateError, match="architecture.json introuvable"):
        g.decide(write(repo, "backend/src/services/p.py", "x = 1", **DEV))
    check(write(repo, "backend/src/services/p.py", "x = 1"), "ALLOW")
    check(write(repo, "README.md", "x", **DEV), "ALLOW")  # pas du code


def test_paths_outside_the_project_and_other_tools_pass(root, tmp_path):
    check(write(root, str(tmp_path / "notes.py"), "from api import x", **DEV), "ALLOW")
    check({"cwd": str(root), "tool_name": "Read", "tool_input": {"file_path": str(root / "x")}}, "ALLOW")


# ── le protocole du hook, de bout en bout ────────────────────────────────────


def hook(ev, *args):
    payload = ev if isinstance(ev, str) else json.dumps(ev)
    return subprocess.run([sys.executable, str(GUARD), *args], input=payload, capture_output=True, text=True)


def test_hook_blocks_with_exit_2_and_reason_on_stderr(root):
    r = hook(bash(root, "git push", session_id="s", hook_event_name="PreToolUse", tool_use_id="t", **DEV))
    assert r.returncode == 2 and r.stdout == ""
    assert "REFUS [GIT]" in r.stderr and "orchestrateur" in r.stderr


def test_hook_allows_with_exit_0_and_no_output(root):
    r = hook(bash(root, "git status", **DEV))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_hook_role_flag(root):
    ev = edit(root, "backend/tests/test_x.py", "assert False", old="assert True")
    assert hook(ev).returncode == 0
    assert hook(ev, "--role", "dev").returncode == 2


@pytest.mark.parametrize("payload", ["", "pas du json", "[1, 2]"])
def test_hook_fails_closed_on_unreadable_input(payload):
    """Un hook qui plante (code ≠ 2) ne bloque pas : le garde doit sortir en 2."""
    r = hook(payload)
    assert r.returncode == 2 and "REFUS [GARDE]" in r.stderr


def test_hook_fails_closed_when_it_cannot_judge(repo):
    r = hook(write(repo, "backend/src/services/p.py", "x = 1", **DEV))
    assert r.returncode == 2 and "n'a pas pu juger" in r.stderr and "architecture.json" in r.stderr


# ── les cas réels d'origine, sur une copie de HiLite (lecture seule) ─────────

FROZEN_FRONT = "frontend-react/src/utils/quickEdit/panelSurface.ts"  # utils → components gelé
FROZEN_BACK = "backend/src/buisness/editor_business.py"  # buisness → fastapi gelé

REAL_CASES = [
    ("front: arête interdite", "write", "frontend-react/src/utils/__p.ts", "import { A } from '../components/A'", "DENY", "utils/ ne peut pas importer components/"),
    ("front: arête de plus dans un fichier gelé", "append", FROZEN_FRONT, "import { B } from '../../components/B'", "DENY", "avant l'écriture"),
    ("front: édition neutre d'un fichier gelé", "append", FROZEN_FRONT, "export const neutral = 1", "ALLOW", ""),
    ("front: import en commentaire", "write", "frontend-react/src/utils/__p.ts", "// import { A } from '../components/A'", "ALLOW", ""),
    ("front: point d'entrée à la racine", "write", "frontend-react/src/App.tsx", "import { S } from './services/s'", "ALLOW", ""),
    ("front: nouvelle couche", "write", "frontend-react/src/shared/x.ts", "export const x = 1", "DENY", "non déclarée"),
    ("front: module déprécié", "write", "frontend-react/src/pages/__p.tsx", "import Spinner from '../components/Spinner'", "DENY", "capacité deprecated_ui"),
    # ÉCART avec l'original (ESLint les refusait avant écriture) : laissés à la fin de tour
    ("front: capacité network par global — écart", "write", "frontend-react/src/pages/__p.tsx", "export const load = () => fetch('/x')", "ALLOW", ""),
    ("front: genre hook dans une page — écart", "write", "frontend-react/src/pages/__p.tsx", "export function useProbe() { return 1 }", "ALLOW", ""),
    ("front: JSX dans un service — écart", "write", "frontend-react/src/services/__p.tsx", "export const X = () => <div />", "ALLOW", ""),
    ("back: arête autorisée", "write", "backend/src/api/__p.py", "from buisness.clips import Clips", "ALLOW", ""),
    ("back: arête interdite", "write", "backend/src/models/__p.py", "from api.routes import r", "DENY", "models/ ne peut pas importer api/"),
    ("back: capacité", "write", "backend/src/repositories/__p.py", "from fastapi import HTTPException", "DENY", "capacité web"),
    ("back: genre", "write", "backend/src/buisness/__p.py", "from pydantic import BaseModel\n\n\nclass Probe(BaseModel):\n    x: int", "DENY", "genre model"),
    ("back: capacité déjà gelée dans ce fichier", "append", FROZEN_BACK, "from fastapi import Depends", "ALLOW", ""),
    ("back: fichier non analysable", "write", "backend/src/models/__p.py", "def (", "ALLOW", ""),
]


@pytest.mark.parametrize("how,path,text,action,fragment", [c[1:] for c in REAL_CASES], ids=[c[0] for c in REAL_CASES])
def test_real_project_layers(project, how, path, text, action, fragment):
    make = write if how == "write" else append
    check(make(project.root, path, text), action, fragment)


# ── rôles en lecture : qa-functional (func) et evaluateur (eval) ─────────────

FUNC = {"agent_type": "qa-functional"}
EVAL = {"agent_type": "evaluateur"}


def read(root, path, **extra):
    return {"cwd": str(root), "tool_name": "Read", "tool_input": {"file_path": str(Path(root) / path)}, **extra}


def test_func_writes_its_sheet_outside_any_repo_and_nothing_inside(root, tmp_path):
    check(write(root, str(tmp_path / "tache/fiche.md"), "# fiche", **FUNC), "ALLOW")
    check(write(root, "docs/fiche.md", "# fiche", **FUNC), "DENY", "ECRITURE")
    check(write(root, "backend/tests/test_new.py", "def test(): pass", **FUNC), "DENY", "ECRITURE")
    check(edit(root, "backend/src/services/x.py", "y", old="x", **FUNC), "DENY", "ECRITURE")


def test_func_cannot_write_into_another_repo_either(root, tmp_path, monkeypatch):
    """« Hors du dépôt » = hors de TOUT dépôt git, pas seulement de celui de `cwd`."""
    other = tmp_path / "autre"
    other.mkdir()
    sh(other, "git", "init", "-q")
    monkeypatch.delenv("AGENTIK_ROOT")
    check(write(root, str(other / "fiche.md"), "# fiche", **FUNC), "DENY", "dépôt git")


def test_eval_writes_nothing(root, tmp_path):
    check(write(root, str(tmp_path / "rapport.md"), "x", **EVAL), "DENY", "ECRITURE")


@pytest.mark.parametrize("cmd", [
    "git stash", "git checkout main", "git checkout -- backend", "git reset --hard HEAD~1", "git restore .",
    "git clean -fd", "git switch main", "git -C /x worktree add ../y", "cd /x && git pull", "git add -A",
])
def test_working_tree_commands_are_refused_to_read_only_roles(root, cmd):
    check(bash(root, cmd, **FUNC), "DENY", "ARBRE")
    check(bash(root, cmd, **EVAL), "DENY", "ARBRE")
    check(bash(root, cmd, **DEV), "ALLOW")  # règle propre aux rôles en lecture


@pytest.mark.parametrize("cmd", [
    "git diff main..HEAD", "git show HEAD~1:backend/src/x.py", "git log --oneline -5", "git worktree list",
    "git status", "cd /tmp/t && playwright-cli -s=slot1 open http://localhost:5183",
])
def test_reading_git_and_driving_the_browser_pass_for_func(root, cmd):
    check(bash(root, cmd, **FUNC), "ALLOW")


@pytest.mark.parametrize("cmd", ["git commit -m x", "git push", "mise run stack:up", "docker compose up -d", "supabase db reset"])
def test_commit_and_services_stay_refused_to_read_only_roles(root, cmd):
    for who in (FUNC, EVAL):
        assert verdict(bash(root, cmd, **who))[0] == "DENY"


def test_eval_cannot_read_sources_or_tests_but_reads_the_rest(root, tmp_path):
    check(read(root, "backend/src/services/x.py", **EVAL), "DENY", "LECTURE")
    check(read(root, "backend/tests/test_x.py", **EVAL), "DENY", "LECTURE")
    check(read(root, "front/src/utils/a.ts", **EVAL), "DENY", "LECTURE")
    check(read(root, "docs/ui-map.md", **EVAL), "ALLOW")
    check(read(root, str(tmp_path / "tache/fiche.md"), **EVAL), "ALLOW")
    check(read(root, "backend/src/services/x.py", **DEV), "ALLOW")  # les autres rôles lisent tout
    check(read(root, "backend/src/services/x.py", **FUNC), "ALLOW")


@pytest.mark.parametrize("cmd, action", [
    ("cat backend/src/services/x.py", "DENY"),
    ("grep -rn publish front/src", "DENY"),
    ("cd /w && ls backend/tests/", "DENY"),
    ("cd /tmp/t && playwright-cli -s=slot1 snapshot", "ALLOW"),
    ("curl -s http://localhost:8010/health", "ALLOW"),
    ("psql -c 'select count(*) from clips'", "ALLOW"),
    ("ls backend/srcs", "ALLOW"),  # un autre dossier, pas les sources
])
def test_eval_commands_naming_the_code_folders_are_refused(root, cmd, action):
    check(bash(root, cmd, **EVAL), action, "LECTURE" if action == "DENY" else "")


def test_eval_without_configured_lanes_fails_closed(root, monkeypatch):
    monkeypatch.delenv("AGENTIK_BACKEND_DIR")
    monkeypatch.delenv("AGENTIK_FRONTEND_DIR")
    with pytest.raises(g.GateError, match="aucune voie configurée"):
        g.decide(read(root, "backend/src/services/x.py", **EVAL))


def test_role_flag_accepts_the_read_only_roles(root, tmp_path):
    assert hook(write(root, "docs/fiche.md", "x"), "--role", "func").returncode == 2
    assert hook(write(root, str(tmp_path / "fiche.md"), "x"), "--role", "func").returncode == 0
    r = hook(read(root, "backend/src/services/x.py"), "--role", "eval")
    assert r.returncode == 2 and "REFUS [LECTURE]" in r.stderr
    assert hook(read(root, "x"), "--role", "inconnu").returncode == 2


# ── un worktree par tâche : la racine est celle du fichier écrit, pas de `cwd` ──


@pytest.fixture
def worktree(root, monkeypatch, tmp_path):
    """Worktree voisin du dépôt, sur une branche de tâche ; `cwd` reste le dépôt
    principal, comme pour un sous-agent, et AGENTIK_ROOT n'est pas exporté."""
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(root, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "architecture")
    wt = root.parent / "proj-wt" / "tache"
    sh(root, "git", "worktree", "add", "-q", "-b", "tache", str(wt))
    monkeypatch.delenv("AGENTIK_ROOT")
    monkeypatch.setenv("AGENTIK_TMPDIR", str(tmp_path))
    return wt


def test_rules_apply_in_the_task_worktree_although_cwd_is_the_main_checkout(root, worktree):
    frozen = edit(root, str(worktree / "backend/tests/test_x.py"), "assert False", old="assert True", **DEV)
    check(frozen, "DENY", "GEL")
    check(write(root, str(worktree / "backend/src/models/m.py"), "from services import x", **DEV), "DENY", "COUCHES")
    check(write(root, str(worktree / "backend/src/services/p.py"), "x = 1", **QA), "DENY", "TESTS")
    check(write(root, str(worktree / "backend/tests/test_new.py"), "def test(): assert 0", **QA), "ALLOW")
    check(write(root, str(worktree / "notes.md"), "x", **FUNC), "DENY", "ECRITURE")


def test_freeze_is_the_head_of_the_worktree_not_of_the_main_checkout(root, worktree):
    """Un test commité sur la branche de la tâche (le gel) est gelé dans le worktree,
    alors qu'il n'existe pas dans le dépôt principal."""
    (worktree / "backend/tests/test_new.py").write_text("def test_n():\n    assert 0\n")
    sh(worktree, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(worktree, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "gel")
    check(write(root, str(worktree / "backend/tests/test_new.py"), "def test_n(): pass", **DEV), "DENY", "GEL")
    check(write(root, "backend/tests/test_new.py", "def test_n(): pass", **DEV), "ALLOW")  # dépôt principal


def test_the_root_an_agent_writes_in_is_noted_for_the_end_of_turn_hook(root, worktree):
    ids = {"session_id": "s", "agent_id": "a", **DEV}
    noted = g.state_file(ids, "root")
    check(bash(root, "ls", **ids), "ALLOW")
    check(edit(root, str(worktree / "backend/tests/test_x.py"), "assert False", old="assert True", **ids), "DENY")
    assert not noted.exists()  # ni une commande ni une écriture refusée ne notent
    check(write(root, str(worktree / "backend/src/services/p.py"), "x = 1", **ids), "ALLOW")
    assert noted.read_text() == str(worktree)
    check(write(root, str(worktree / "backend/src/services/q.py"), "x = 1", **DEV), "ALLOW")  # session principale : rien


# ── CONFIG : la configuration du projet appartient à l'orchestrateur ─────────


@pytest.mark.parametrize("role", ["dev", "qa", "func", "eval"])
@pytest.mark.parametrize("name", ["agentik.toml", "architecture.json", "mise.toml", ".mise.toml"])
def test_no_subagent_writes_the_project_configuration(root, role, name):
    for ev in (write(root, name, "x = 1\n"), edit(root, name, "x = 2")):
        verdict = g.decide(ev, role)
        assert verdict and verdict[0] == "CONFIG" and "l'orchestrateur qui la modifie" in verdict[1]


def test_the_configured_architecture_file_is_protected_under_any_name(root, monkeypatch):
    (root / "regles").mkdir()
    (root / "regles/couches.json").write_text(json.dumps(ARCH))
    monkeypatch.setenv("AGENTIK_ARCHITECTURE", "regles/couches.json")
    assert g.decide(write(root, "regles/couches.json", "{}"), "dev")[0] == "CONFIG"
    assert g.decide(write(root, "architecture/architecture.json", "{}"), "dev")[0] == "CONFIG"


def test_a_subagent_named_by_its_type_is_refused_too_and_the_main_session_is_not(root):
    assert g.decide(write(root, "agentik.toml", "x = 1\n", agent_type="dev-react"))[0] == "CONFIG"
    assert g.decide(write(root, "agentik.toml", "max_blocks = 3\n")) is None  # l'orchestrateur
    assert g.decide(write(root, "backend/src/models/n.py", "N = 1\n"), "dev") is None  # le reste passe
