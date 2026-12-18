"""Contrôle de gate_mutation.py : périmètre (mutants des lignes ajoutées), tests
lancés (ceux du changement, `--tests`, repli `mutation.tests`) et rapport, pour
Stryker (frontend) comme pour mutmut (backend). Les deux outils sont simulés.

Les cas des plages Stryker sont portés de HiLite
`.opencode/pipeline/tests/test_gate_mutation.py`.

Lancer : uvx pytest gates/tests/test_gate_mutation.py -q
"""

import json

import common as cx
import gate_mutation as gmut
import pytest


def fn(path, start, end):
    return cx.Function(path, "f", 1, start, end)


def test_merged_ranges():
    funcs = [
        fn("src/a.ts", 10, 40),  # fonction touchée…
        fn("src/a.ts", 20, 25),  # …et sa closure, touchée aussi : fusionnées
        fn("src/a.ts", 50, 60),  # disjointe : plage à part
        fn("src/b.tsx", 1, 5),
    ]
    assert gmut.merged_ranges(funcs) == [
        "src/a.ts:10-40",
        "src/a.ts:50-60",
        "src/b.tsx:1-5",
    ]


# ═══════════════════════════════════════════════════════════════════════════════
# Voie frontend au DELTA : Stryker ne mute plus les fonctions ENTIÈRES mais les
# LIGNES AJOUTÉES. ClipPage fait 2 433 lignes — la muter en entier produit des
# milliers de mutants pour une ligne écrite, et facture la dette au changement.
# `merged_ranges` reste en place (cf. test ci-dessus) : `added_ranges` s'y ajoute.
# ═══════════════════════════════════════════════════════════════════════════════


def test_added_ranges_merges_contiguous_added_lines():
    """Contiguës → une plage ; un trou → deux plages. Hors fonction touchée → rien."""
    funcs = [fn("src/a.ts", 10, 40), fn("src/b.tsx", 1, 5)]
    added = {
        "src/a.ts": {12, 13, 14, 20, 41},  # 41 : hors de la fonction touchée
        "src/b.tsx": {2},
        "src/c.ts": {3},  # fichier sans aucune fonction touchée
    }
    assert gmut.added_ranges(funcs, added) == [
        "src/a.ts:12-14",
        "src/a.ts:20-20",  # ligne seule : plage d'une ligne, pas un `:20` nu
        "src/b.tsx:2-2",
    ]


def test_added_ranges_does_not_duplicate_overlapping_functions():
    """Une closure touchée DANS une fonction touchée : les deux couvrent les mêmes
    lignes ajoutées, Stryker ne doit les recevoir qu'une fois."""
    funcs = [fn("src/a.ts", 10, 40), fn("src/a.ts", 20, 25)]
    assert gmut.added_ranges(funcs, {"src/a.ts": {21, 22, 23}}) == ["src/a.ts:21-23"]
    # deux endroits distincts du même couple fonction/closure → deux plages
    assert gmut.added_ranges(funcs, {"src/a.ts": {11, 22}}) == [
        "src/a.ts:11-11",
        "src/a.ts:22-22",
    ]


def test_added_ranges_of_a_deletions_only_diff_is_empty():
    """Un diff qui ne fait que SUPPRIMER : `added_lines` garde le fichier avec un
    ensemble VIDE. Il n'y a rien à muter — et surtout pas la fonction entière."""
    assert gmut.added_ranges([fn("src/a.ts", 10, 40)], {"src/a.ts": set()}) == []


def front_env(monkeypatch, added, funcs):
    """Pilote `mutate_front` sans ESLint ni git : seuls le périmètre muté et le
    verdict sont testés. `touched` n'est PAS patchée — c'est elle qui décide si
    une fonction est concernée, on la laisse faire son travail."""
    monkeypatch.setattr(gmut, "src_files", lambda *a, **k: ["src/a.ts"])
    monkeypatch.setattr(gmut, "added_lines", lambda *a, **k: dict(added))
    monkeypatch.setattr(gmut, "functions", lambda *a, **k: list(funcs))
    monkeypatch.setattr(gmut, "changed_tests", lambda *a, **k: [("front/src/utils/a.test.ts", True)])


def stryker_stub(monkeypatch, captured, mutants):
    """Faux `stryker run` : mémorise le périmètre demandé, écrit le rapport JSON."""

    def fake_run(cmd, *a, **kw):
        conf = json.loads(gmut.Path(cmd[-1]).read_text())
        captured["mutate"], captured["testFiles"] = conf["mutate"], conf["testFiles"]
        gmut.Path(conf["jsonReporter"]["fileName"]).write_text(
            json.dumps({"files": {"src/a.ts": {"mutants": mutants}}})
        )

        class Result:
            returncode = 0
            stdout = stderr = ""

        return Result()

    monkeypatch.setattr(gmut, "run", fake_run)


CLIP = cx.Function("src/a.ts", "ClipPage", 49, 10, 2440)
KILLED = {
    "status": "Killed",
    "mutatorName": "ConditionalExpression",
    "location": {"start": {"line": 12}},
}


def test_front_mutates_added_lines_not_whole_functions(monkeypatch, cfg):
    """Deux lignes écrites dans un composant de 2 400 lignes : Stryker reçoit ces
    deux lignes, pas les 2 400."""
    captured = {}
    front_env(monkeypatch, {"src/a.ts": {12, 13}}, [CLIP])
    stryker_stub(monkeypatch, captured, [KILLED])

    assert gmut.mutate_front(cfg, "BASE0000", 50.0) == 0
    assert captured["mutate"] == ["src/a.ts:12-13"]


def test_front_zero_mutant_on_added_lines_is_not_a_failure(monkeypatch, capsys, cfg):
    """Les lignes ajoutées ne portent aucun mutant (annotation de type, `console`,
    accolade fermante…) : il n'y a rien que les tests auraient pu détecter.

    C'était un `KO aucun mutant généré` quand on mutait des fonctions entières —
    un périmètre vide y signalait un bug. Au delta, c'est le cas courant.
    """
    front_env(monkeypatch, {"src/a.ts": {12, 13}}, [CLIP])
    stryker_stub(monkeypatch, {}, [])

    assert gmut.mutate_front(cfg, "BASE0000", 50.0) == 0
    out = capsys.readouterr().out
    assert "KO" not in out
    assert "rien à muter" in out or "aucun mutant" in out.lower()


def test_front_deletions_only_diff_never_launches_stryker(monkeypatch, capsys, cfg):
    """Diff en suppressions pures : `added_lines` rend un ensemble vide, aucune
    fonction n'est touchée. Exit 0, et pas une seconde de Stryker dépensée."""
    front_env(monkeypatch, {"src/a.ts": set()}, [CLIP])
    monkeypatch.setattr(
        gmut, "run", lambda *a, **k: pytest.fail("stryker lancé alors qu'il n'y a rien à muter")
    )

    assert gmut.mutate_front(cfg, "BASE0000", 50.0) == 0
    out = capsys.readouterr().out
    assert "KO" not in out and "rien à muter" in out


SURVIVED = {**KILLED, "status": "Survived", "replacement": "true"}


def test_front_score_under_threshold_is_ko_and_lists_survivors(monkeypatch, capsys, cfg):
    front_env(monkeypatch, {"src/a.ts": {12, 13}}, [CLIP])
    stryker_stub(monkeypatch, {}, [KILLED, SURVIVED, SURVIVED])
    assert gmut.mutate_front(cfg, "BASE0000", 50.0) == 1
    out = capsys.readouterr().out
    assert "33.3% < seuil 50%" in out and "1/3 mutants des lignes ajoutées détectés" in out
    assert "src/a.ts:12 ConditionalExpression → 'true' (survivant)" in out


def test_front_survivors_are_listed_even_when_the_score_passes(monkeypatch, capsys, cfg):
    """La liste est ce que l'orchestrateur rend à l'auteur de tests : elle ne
    dépend pas du seuil."""
    front_env(monkeypatch, {"src/a.ts": {12, 13}}, [CLIP])
    stryker_stub(monkeypatch, {}, [KILLED, KILLED, {**SURVIVED, "status": "NoCoverage"}])
    assert gmut.mutate_front(cfg, "BASE0000", 50.0) == 0
    out = capsys.readouterr().out
    assert "66.7% ≥ seuil 50%" in out and "src/a.ts:12 ConditionalExpression → 'true' (non couvert)" in out


def test_front_runs_the_tests_of_the_change_plus_the_ones_given(monkeypatch, cfg, repo):
    captured = {}
    front_env(monkeypatch, {"src/a.ts": {12}}, [CLIP])
    stryker_stub(monkeypatch, captured, [KILLED])
    (repo / "front/src/utils/b.test.ts").write_text("it('b', () => {})\n")
    assert gmut.mutate_front(cfg, "BASE0000", 50.0, ["front/src/utils/b.test.ts"]) == 0
    assert captured["testFiles"] == ["src/utils/a.test.ts", "src/utils/b.test.ts"]


def test_front_without_any_test_cannot_run_and_says_what_to_pass(monkeypatch, cfg):
    front_env(monkeypatch, {"src/a.ts": {12}}, [CLIP])
    monkeypatch.setattr(gmut, "changed_tests", lambda *a, **k: [])
    monkeypatch.setattr(gmut, "run", lambda *a, **k: pytest.fail("stryker lancé sans test"))
    with pytest.raises(gmut.GateError, match="aucun test à lancer.*--tests"):
        gmut.mutate_front(cfg, "BASE0000", 50.0)


def test_front_tests_that_do_not_reach_the_mutated_code_is_a_verdict(monkeypatch, capsys, cfg):
    front_env(monkeypatch, {"src/a.ts": {12}}, [CLIP])

    class Stopped:
        returncode, stdout, stderr = 1, "ERROR Stryker No tests were executed. Stryker will exit", ""

    monkeypatch.setattr(gmut, "run", lambda *a, **k: Stopped())
    assert gmut.mutate_front(cfg, "BASE0000", 50.0) == 1
    assert "aucun des tests lancés n'exécute le code muté" in capsys.readouterr().out


def test_front_stryker_failure_is_an_error_not_a_verdict(monkeypatch, cfg):
    front_env(monkeypatch, {"src/a.ts": {12}}, [CLIP])

    class Failed:
        returncode, stdout, stderr = 1, "", "boom"

    monkeypatch.setattr(gmut, "run", lambda *a, **k: Failed())
    with pytest.raises(gmut.GateError, match="stryker run a échoué"):
        gmut.mutate_front(cfg, "BASE0000", 50.0)


# ═══════════════════════════════════════════════════════════════════════════════
# Voie backend : même règle. mutmut génère sur le fichier entier ; seuls les
# mutants portés par une ligne AJOUTÉE sont exécutés et jugés.
# ═══════════════════════════════════════════════════════════════════════════════

X = "services.x.x_f__mutmut_"
# x.py après le changement : lignes 2 et 3 ajoutées, `return x` (ligne 4) existait.
SOURCE = "def f(x):\n    if x > 3:\n        return 0\n    return x\n"
SPANS = {X + "1": [4, 4], X + "2": [2, 2], X + "3": [3, 3], X + "4": [4, 4]}
SHOW = "# nom: survived\n--- src/services/x.py\n+++ src/services/x.py\n@@ -1,3 +1,3 @@\n-    if x > 3:\n+    if x >= 3:\n"


@pytest.fixture
def back(repo):
    """Backend avec un fichier source modifié (lignes 2 et 3 ajoutées) et un
    fichier de test ajouté."""
    (repo / "backend/pyproject.toml").write_text("[project]\nname = 'x'\n")
    (repo / "backend/src/services/x.py").write_text(SOURCE)
    (repo / "backend/tests/test_new.py").write_text("def test_f():\n    assert True\n")
    return repo


def mutmut_stub(monkeypatch, seen, codes, scope=True, stop=None):
    """Faux mutmut : le repérage (mutmut_scope.py), `run` qui écrit le `.meta` avec
    les `codes` de sortie des mutants, `show` qui rend un diff."""

    def fake_run(cmd, cwd, *a, **kw):
        cwd = gmut.Path(cwd)

        class Result:
            returncode = 0
            stdout = stderr = ""

        if cmd[-2].endswith("mutmut_scope.py"):
            seen["scoped"] = cmd[-1]
            if not scope:
                Result.returncode = 1
            Result.stdout = "bruit\n" + json.dumps({"src/services/x.py": SPANS})
            return Result()
        sub = len(cmd) - cmd[::-1].index("mutmut")  # ce qui suit `mutmut` : la sous-commande
        if cmd[sub] == "run":
            seen["names"] = cmd[sub + 1 :]
            seen["cwd"], seen["conf"] = cwd, (cwd / "pyproject.toml").read_text()
            meta = cwd / "mutants/src/services/x.py.meta"
            meta.parent.mkdir(parents=True)
            meta.write_text(json.dumps({
                "exit_code_by_key": {X + n: codes.get(n) for n in "1234"},
                "source_span_by_key": {k: [a, 4, b, 9] for k, (a, b) in SPANS.items()},
            }))
            if stop:
                Result.returncode, Result.stdout = 1, stop
        elif cmd[sub] == "show":
            seen.setdefault("shown", []).append(cmd[-1])
            Result.stdout = SHOW
        return Result()

    monkeypatch.setattr(gmut, "run", fake_run)


def test_back_nothing_touched_is_ok_without_launching_mutmut(cfg, repo, monkeypatch, capsys):
    monkeypatch.setattr(gmut, "run", lambda *a, **k: pytest.fail("mutmut lancé sans rien à muter"))
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert "rien à muter" in capsys.readouterr().out


def test_back_only_the_mutants_on_added_lines_are_run_and_judged(cfg, back, monkeypatch, capsys):
    """4 mutants dans le fichier, 2 sur les lignes ajoutées : mutmut n'exécute que
    ces deux-là, et le score ne compte qu'eux (la dette du reste n'est pas jugée)."""
    seen = {}
    mutmut_stub(monkeypatch, seen, {"1": 0, "2": 0, "3": 1, "4": 0})
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    out = capsys.readouterr().out
    assert seen["names"] == [X + "2", X + "3"] and seen["scoped"] == "src/services/x.py"
    assert "50.0% ≥ seuil 50%" in out and "1/2 mutants des lignes ajoutées détectés, 1 survivant(s)" in out
    # le survivant du périmètre : fichier, ligne, mutation — et pas ceux de la ligne 4
    assert "src/services/x.py:2 `if x > 3:` → `if x >= 3:` (survivant)" in out
    assert seen["shown"] == [X + "2"] and "x.py:4 " not in out


def test_back_score_under_threshold_is_ko(cfg, back, monkeypatch, capsys):
    mutmut_stub(monkeypatch, {}, {"2": 0, "3": 33})
    assert gmut.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "KO   mutation 0.0% < seuil 50%" in out and "1 survivant(s), 1 non couvert(s)" in out
    assert "src/services/x.py:3 " in out and "(non couvert)" in out


def test_back_a_pytest_internal_error_is_not_counted_as_a_kill(cfg, back, monkeypatch, capsys):
    """Code 3 de mutmut : pytest a planté, aucun test n'a vu la mutation."""
    mutmut_stub(monkeypatch, {}, {"2": 3, "3": 0})
    assert gmut.main(["--base", "HEAD", "backend"]) == 1
    assert "0/1 mutants" in (out := capsys.readouterr().out) and "1 écarté(s)" in out


def test_back_no_mutant_on_the_added_lines_is_green_and_runs_nothing(cfg, back, monkeypatch, capsys):
    """Le changement n'ajoute qu'une ligne sans mutant (constante, commentaire) :
    vert, sans exécuter un seul mutant ni exiger de test."""
    (back / "backend/src/services/x.py").write_text("NOTE = 1\ndef f(x):\n    return x\n")  # ligne 1 seule
    (back / "backend/tests/test_new.py").unlink()
    seen = {}
    mutmut_stub(monkeypatch, seen, {})
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert "aucun mutant sur les lignes ajoutées" in capsys.readouterr().out and "names" not in seen


def test_back_runs_the_tests_of_the_change_by_default(cfg, back, monkeypatch):
    """Fichiers de test ajoutés ou modifiés depuis la base ; `mutation.tests` n'est
    qu'un repli et ne s'y ajoute pas ; un conftest ne se lance pas."""
    (back / "backend/tests/conftest.py").write_text("X = 1\n")
    (back / "backend/tests/test_x.py").write_text("def test_f():\n    assert 1\n")  # modifié
    monkeypatch.setenv("AGENTIK_MUTATION_TESTS", "tests/unit")
    seen = {}
    mutmut_stub(monkeypatch, seen, {"2": 1, "3": 1})
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert 'pytest_add_cli_args_test_selection = ["tests/test_new.py", "tests/test_x.py"]' in seen["conf"]


def test_back_tests_option_adds_to_the_tests_of_the_change(cfg, back, monkeypatch):
    (back / "backend/tests/unit").mkdir()
    seen = {}
    mutmut_stub(monkeypatch, seen, {"2": 1, "3": 1})
    argv = ["--base", "HEAD", "--tests", "backend/tests/unit", "--tests", "backend/tests/test_x.py::test_f", "backend"]
    assert gmut.main(argv) == 0
    assert (
        'pytest_add_cli_args_test_selection = ["tests/test_new.py", "tests/unit", "tests/test_x.py::test_f"]'
        in seen["conf"]
    )


def test_back_tests_option_must_name_an_existing_path_of_the_lane(cfg, back, monkeypatch):
    mutmut_stub(monkeypatch, {}, {})
    for wrong in ("backend/tests/absent.py", "front/src/utils/a.test.ts"):
        with pytest.raises(gmut.GateError, match="--tests .* introuvable dans backend/"):
            gmut.main(["--base", "HEAD", "--tests", wrong, "backend"])


def test_back_mutation_tests_is_the_fallback_when_the_change_has_no_test(cfg, back, monkeypatch):
    (back / "backend/tests/test_new.py").unlink()
    monkeypatch.setenv("AGENTIK_MUTATION_TESTS", "tests/unit tests/api")
    seen = {}
    mutmut_stub(monkeypatch, seen, {"2": 1, "3": 1})
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert 'pytest_add_cli_args_test_selection = ["tests/unit", "tests/api"]' in seen["conf"]


def test_back_without_any_test_cannot_run_and_says_what_to_pass(cfg, back, monkeypatch, capsys):
    """Ni test du changement, ni `--tests`, ni repli : la gate ne choisit pas un
    périmètre à la place de l'orchestrateur. Code 2, aucun mutant exécuté."""
    (back / "backend/tests/test_new.py").unlink()
    seen = {}
    mutmut_stub(monkeypatch, seen, {})
    assert gmut.main_guarded(lambda: gmut.main(["--base", "HEAD", "backend"])) == 2
    out = capsys.readouterr().out
    assert "aucun test à lancer contre les mutants" in out and "--tests <chemin>" in out
    assert "mutation.tests" in out and "names" not in seen


def test_back_tests_that_reach_no_mutated_function_is_a_verdict(cfg, back, monkeypatch, capsys):
    """mutmut s'arrête quand les tests lancés n'exécutent aucune fonction mutée :
    les mutants du périmètre sont « non couverts », ce n'est pas une panne."""
    stop = "Stopping early, because we could not find any test case for any mutant."
    mutmut_stub(monkeypatch, {}, {}, stop=stop)
    assert gmut.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "0/2 mutants des lignes ajoutées détectés, 0 survivant(s), 2 non couvert(s)" in out


def test_back_falls_back_to_filtering_when_the_scope_cannot_be_read(cfg, back, monkeypatch, capsys):
    """Repérage en échec (API de mutmut changée) ou commande qui ne finit pas par
    `-m mutmut` : tous les mutants des fichiers sont exécutés, le verdict reste
    celui des lignes ajoutées."""
    for scope, cmd in ((False, None), (True, "mutmut")):
        if cmd:
            monkeypatch.setenv("AGENTIK_MUTMUT_CMD", cmd)
        seen = {}
        mutmut_stub(monkeypatch, seen, {"1": 0, "2": 1, "3": 1, "4": 0}, scope=scope)
        assert gmut.main(["--base", "HEAD", "backend"]) == 0
        out = capsys.readouterr().out
        assert seen["names"] == [] and "repérage des lignes indisponible" in out
        assert "2/2 mutants des lignes ajoutées détectés" in out


def test_back_coverage_is_switched_off_for_the_mutants_when_the_project_enables_it(cfg, back, monkeypatch):
    seen = {}
    mutmut_stub(monkeypatch, seen, {"2": 1, "3": 1})
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert "pytest_add_cli_args =" not in seen["conf"]
    (back / "backend/pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '--cov=src'\n")
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert 'pytest_add_cli_args = ["--no-cov"]' in seen["conf"]


def test_back_runs_in_a_copy_and_never_touches_the_project(cfg, back, monkeypatch, capsys):
    """mutmut reçoit une COPIE du backend avec la section [tool.mutmut] ; le
    pyproject.toml du projet reste intact et aucun `mutants/` n'y apparaît."""
    seen = {}
    mutmut_stub(monkeypatch, seen, {"2": 1, "3": 1})
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert "100.0% ≥ seuil 50%" in capsys.readouterr().out
    assert 'only_mutate = ["src/services/x.py"]' in seen["conf"]
    assert back not in seen["cwd"].parents
    assert (back / "backend/pyproject.toml").read_text() == "[project]\nname = 'x'\n"
    assert not (back / "backend/mutants").exists()


def test_back_mutmut_failure_or_timeout_is_an_error(cfg, back, monkeypatch):
    monkeypatch.setenv("AGENTIK_MUTMUT_CMD", "mutmut-qui-n-existe-pas")
    with pytest.raises(gmut.GateError, match="introuvable"):
        gmut.main(["--base", "HEAD", "backend"])
    mutmut_stub(monkeypatch, {}, {}, stop="Failed to run clean test")
    monkeypatch.delenv("AGENTIK_MUTMUT_CMD")
    with pytest.raises(gmut.GateError, match="mutmut run a échoué"):
        gmut.main(["--base", "HEAD", "backend"])
