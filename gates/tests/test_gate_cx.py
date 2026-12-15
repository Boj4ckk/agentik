"""Contrôle de gate_cx.py : le CLIQUET de complexité (CX backend, CXF frontend).

Le seuil ne s'applique plus à toute fonction touchée mais au DELTA :

  - fonction NOUVELLE        → doit respecter le seuil (10)
  - fonction EXISTANTE       → ne doit pas devenir plus complexe qu'au commit de
                               base ; sa dette antérieure n'est pas facturée au
                               changement (toucher une ligne de ClipPage, 49 de
                               complexité, ne coûte plus 49)

Ces tests pilotent la RÈGLE DE DÉCISION et son exit code. Ni radon, ni ESLint,
ni git : le seul point d'injection est `with_baseline`, la fonction impure de
complexity.py qui rend, pour chaque fonction touchée, sa complexité au commit de
base (`None` = nouvelle) — voir `match_baseline`.

Porté de HiLite `.opencode/pipeline/tests/test_gate_cx.py` : mêmes cas, mêmes
attentes. Seule la voie d'injection change (plus de « cas » : la gate reçoit la
voie et le commit de base).

Lancer : uvx pytest gates/tests/test_gate_cx.py -q
"""

import common as cx
import gate_cx as gcx
import pytest


def fn(complexity, *, path="src/a.py", name="handler", start=100, end=200):
    return cx.Function(path, name, complexity, start, end)


@pytest.fixture
def gate(monkeypatch, cfg):
    """Lance `gate_cx.main()` sur une liste (fonction, complexité de base) figée.

    Contrat attendu de la voie d'injection :
        with_baseline(cfg, files, lane, base) -> list[tuple[Function, int | None]]
    L'ordre de la liste est celui de `touched()` (complexité décroissante).

    Les autres patches ne sont là que pour couper les I/O résiduelles : un test
    de règle de décision ne doit jamais lancer radon, ESLint ou git.
    """

    def run(pairs, lane="backend"):
        monkeypatch.setattr(gcx, "load", lambda *a, **k: cfg)
        monkeypatch.setattr(gcx, "resolve_base", lambda *a, **k: "BASE0000")
        monkeypatch.setattr(gcx, "src_files", lambda *a, **k: ["src/a.py"])
        monkeypatch.setattr(gcx, "with_baseline", lambda *a, **k: list(pairs))
        return gcx.main(["--base", "BASE", lane])

    return run


def test_new_function_over_threshold_is_ko(gate, capsys):
    """Le seuil mord toujours sur du code NEUF : c'est là que le nettoyage est gratuit."""
    assert gate([(fn(11, name="parse_payload"), None)]) == 1

    out = capsys.readouterr().out
    assert "KO" in out
    assert "src/a.py:100" in out and "parse_payload" in out  # où corriger
    assert "nouvelle" in out.lower()  # la cause est nommée…
    assert "aggrav" not in out.lower()  # …et n'est pas l'autre


def test_new_function_at_threshold_is_ok(gate, capsys):
    """Bord du seuil : 10 passe, 11 non (radon note B jusqu'à 10)."""
    assert gate([(fn(10, name="parse_payload"), None)]) == 0

    out = capsys.readouterr().out
    assert "OK" in out and "KO" not in out


def test_frozen_debt_of_an_existing_function_is_not_billed(gate, capsys):
    """LE cas qui motive tout : ClipPage, 49 de complexité, inchangée à 49.

    Toucher une ligne de ce composant ne doit plus coûter 49 — sinon tout
    refactor de legacy est impossible et on contourne au lieu de nettoyer.
    """
    clip = fn(49, path="src/pages/ClipPage.tsx", name="ClipPage", start=57, end=2490)
    assert gate([(clip, 49)], lane="frontend") == 0

    out = capsys.readouterr().out
    assert "OK" in out and "KO" not in out


def test_improved_existing_function_is_ok(gate, capsys):
    """49 → 30 : toujours très au-dessus du seuil, mais le changement AMÉLIORE.

    Le seuil ne s'applique pas aux fonctions existantes, sinon un refactor qui
    divise la complexité par deux serait refusé comme le statu quo.
    """
    assert gate([(fn(30, name="ClipPage"), 49)], lane="frontend") == 0

    out = capsys.readouterr().out
    assert "OK" in out and "KO" not in out


def test_worsened_existing_function_is_ko(gate, capsys):
    """49 → 50 : une seule branche de plus sur la dette, et la gate bloque."""
    assert gate([(fn(50, name="ClipPage"), 49)], lane="frontend") == 1

    out = capsys.readouterr().out
    assert "KO" in out
    assert "aggrav" in out.lower()  # la cause est nommée…
    assert "nouvelle" not in out.lower()  # …et n'est pas l'autre
    assert "49" in out and "50" in out  # avant → après, sinon le message n'aide pas


def test_existing_function_crossing_the_threshold_is_ko(gate, capsys):
    """8 → 11 : elle respectait le seuil, le changement le lui fait franchir."""
    assert gate([(fn(11, name="handler"), 8)]) == 1

    out = capsys.readouterr().out
    assert "KO" in out and "aggrav" in out.lower()


def test_two_causes_two_messages(gate, capsys):
    """Deux diagnostics différents = deux actions différentes : découper la
    nouvelle fonction, ou revenir en arrière sur l'existante. Un message
    fourre-tout obligerait à deviner laquelle."""
    pairs = [
        (fn(50, path="src/pages/ClipPage.tsx", name="ClipPage"), 49),
        (fn(11, path="src/hooks/useClip.ts", name="parse_payload"), None),
    ]
    assert gate(pairs, lane="frontend") == 1

    out = capsys.readouterr().out
    assert "nouvelle" in out.lower() and "aggrav" in out.lower()
    assert "ClipPage" in out and "parse_payload" in out
    # deux messages, pas un seul qui mélange les deux causes
    assert not any(
        "nouvelle" in line.lower() and "aggrav" in line.lower()
        for line in out.splitlines()
    )


def test_untouched_lane_is_ok(gate, capsys):
    """Aucune fonction touchée : la gate reste muette et passante."""
    assert gate([]) == 0

    out = capsys.readouterr().out
    assert "OK" in out and "aucune fonction" in out


def test_threshold_comes_from_the_configuration(gate, monkeypatch, cfg):
    """Le seuil n'est plus lu dans tests.md : AGENTIK_SEUIL_COMPLEXITE, défaut 10."""
    monkeypatch.setitem(cfg.raw, "SEUIL_COMPLEXITE", "12")
    assert gate([(fn(12, name="parse_payload"), None)]) == 0
    assert gate([(fn(13, name="parse_payload"), None)]) == 1


def test_lane_is_required(capsys):
    with pytest.raises(SystemExit) as e:
        gcx.main(["--base", "HEAD"])
    assert e.value.code == 2


def test_end_to_end_on_a_real_repo(cfg, repo, capsys):
    """git et radon réels : une fonction neuve à 11 est refusée, l'existante passe."""
    branches = "".join(f"    if x == {i}:\n        return {i}\n" for i in range(10))
    (repo / "backend/src/services/x.py").write_text(
        "def f(x):\n    return x + 1\n\n\ndef g(x):\n" + branches + "    return x\n"
    )
    assert gcx.main(["--base", "HEAD", "backend"]) == 1
    out = capsys.readouterr().out
    assert "g → complexité 11 (nouvelle)" in out and "aggrav" not in out
