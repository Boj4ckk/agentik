"""Contrôle de gate_mutation.py : plages de mutation envoyées à Stryker.

Porté de HiLite `.opencode/pipeline/tests/test_gate_mutation.py` : mêmes cas. La
voie d'injection suit la nouvelle signature (configuration, commit de base).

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


def stryker_stub(monkeypatch, captured, mutants):
    """Faux `stryker run` : mémorise le périmètre demandé, écrit le rapport JSON."""

    def fake_run(cmd, *a, **kw):
        conf = json.loads(gmut.Path(cmd[-1]).read_text())
        captured["mutate"] = conf["mutate"]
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
    assert "33.3% < seuil 50%" in out and "src/a.ts:12 ConditionalExpression" in out


def test_front_stryker_failure_is_an_error_not_a_verdict(monkeypatch, cfg):
    front_env(monkeypatch, {"src/a.ts": {12}}, [CLIP])

    class Failed:
        returncode, stdout, stderr = 1, "", "boom"

    monkeypatch.setattr(gmut, "run", lambda *a, **k: Failed())
    with pytest.raises(gmut.GateError, match="stryker run a échoué"):
        gmut.mutate_front(cfg, "BASE0000", 50.0)


def test_back_nothing_touched_is_ok_without_launching_mutmut(cfg, repo, monkeypatch, capsys):
    monkeypatch.setattr(gmut, "run", lambda *a, **k: pytest.fail("mutmut lancé sans rien à muter"))
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert "rien à muter" in capsys.readouterr().out


def test_back_runs_in_a_copy_and_never_touches_the_project(cfg, repo, monkeypatch, capsys):
    """mutmut reçoit une COPIE du backend avec la section [tool.mutmut] ; le
    pyproject.toml du projet reste intact et aucun `mutants/` n'y apparaît."""
    (repo / "backend/pyproject.toml").write_text("[project]\nname = 'x'\n")
    (repo / "backend/src/services/x.py").write_text("def f(x):\n    return x + 1\n")
    seen = {}

    def fake_run(cmd, cwd, *a, **kw):
        cwd = gmut.Path(cwd)
        if cmd[-1] == "run":
            seen["cwd"], seen["conf"] = cwd, (cwd / "pyproject.toml").read_text()
        else:
            (cwd / "mutants").mkdir()
            (cwd / "mutants/mutmut-cicd-stats.json").write_text(
                json.dumps({"total": 4, "killed": 3, "survived": 1, "no_tests": 0})
            )

        class Result:
            returncode = 0
            stdout = stderr = ""

        return Result()

    monkeypatch.setattr(gmut, "run", fake_run)
    assert gmut.main(["--base", "HEAD", "backend"]) == 0
    assert "75.0% ≥ seuil 50%" in capsys.readouterr().out
    assert 'only_mutate = ["src/services/x.py"]' in seen["conf"]
    assert repo not in seen["cwd"].parents
    assert (repo / "backend/pyproject.toml").read_text() == "[project]\nname = 'x'\n"
    assert not (repo / "backend/mutants").exists()


def test_back_mutmut_failure_or_timeout_is_an_error(cfg, repo, monkeypatch):
    (repo / "backend/pyproject.toml").write_text("[project]\nname = 'x'\n")
    (repo / "backend/src/services/x.py").write_text("def f(x):\n    return x + 1\n")
    monkeypatch.setenv("AGENTIK_MUTMUT_CMD", "mutmut-qui-n-existe-pas")
    with pytest.raises(gmut.GateError, match="introuvable"):
        gmut.main(["--base", "HEAD", "backend"])
