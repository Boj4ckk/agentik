"""Contrôle de gate_css.py : le mode diff refuse les littéraux ajoutés, jamais l'existant.

Porté de HiLite `.opencode/pipeline/tests/test_gate_css.py` : les cas du mode diff
et des variables fantômes sont les mêmes. Les tests de I2 (graisses) et I3
(rotation) ont suivi leur code dans le reliquat propre à HiLite. Les fichiers
exemptés et les préfixes ne sont plus des constantes : ils viennent de la
configuration.

Lancer : uvx pytest gates/tests/test_gate_css.py -q
"""

from pathlib import Path

import common
import gate_css
import pytest

F = "front/src/styles/pages/x.css"
EXEMPT = ("front/src/index.css", "front/src/styles/tokens/ds.css")
R = gate_css.Rules(Path("/nope"), "front/src", EXEMPT, {"space": "--space-", "z": "--z-", "radius": "--radius-"})


def diff(path: str, *lines: str) -> list[tuple[str, int, str]]:
    body = "\n".join(f"+{ln}" for ln in lines)
    return common.parse_added(
        f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
        f"@@ -0,0 +10,{len(lines)} @@\n{body}\n"
    )


def test_literal_radius_is_refused_with_file_and_line():
    errs = gate_css.diff_violations(diff(F, "  border-radius: 7px;"), R)
    assert len(errs) == 1
    assert f"{F}:10" in errs[0] and "var(--radius-*)" in errs[0]


def test_token_radius_is_accepted():
    assert gate_css.diff_violations(diff(F, "  border-radius: var(--ds-control-radius);"), R) == []


def test_exempt_files_are_never_flagged():
    for path in EXEMPT:
        assert gate_css.diff_violations(diff(path, "  border-radius: 7px;"), R) == []
    assert gate_css.diff_violations(diff("front/src/index.css", "  color: #fff;"), R) == []


def test_other_literal_families_are_refused():
    for line in (
        "font-size: 12.5px;",
        "color: #3b82f6;",
        "border-color: rgba(59,130,246,.5);",
        "padding: 5px 9px;",
        "gap: 4px;",
        "z-index: 1200;",
        "transition: opacity 0.15s ease;",
    ):
        assert len(gate_css.diff_violations(diff(F, line), R)) == 1, line


def test_allowed_values_pass():
    for line in (
        "border-radius: 0;",
        "border-radius: 50%;",
        "border-radius: calc(var(--radius-md) - 2px);",
        "font-size: inherit;",
        "color: currentColor;",
        "background: transparent;",
        "padding: var(--space-2) var(--space-3);",
        "margin: 0 auto;",
        "z-index: var(--z-modal);",
        "transition: opacity var(--transition-fast);",
    ):
        assert gate_css.diff_violations(diff(F, line), R) == [], line


def test_non_css_and_removed_lines_are_ignored():
    assert gate_css.diff_violations(diff("front/src/a.tsx", "border-radius: 7px;"), R) == []
    removed = common.parse_added(f"--- a/{F}\n+++ b/{F}\n@@ -1 +1,0 @@\n-  border-radius: 7px;\n")
    assert gate_css.diff_violations(removed, R) == []


def test_naming_prefixes_come_from_the_project():
    """`--space-` et `--z-` étaient en dur : avec un préfixe déclaré seule cette
    famille passe ; sans préfixe déclaré, toute variable passe (pas un littéral)."""
    other = "padding: var(--gap-2);"
    assert len(gate_css.diff_violations(diff(F, other), R)) == 1
    bare = R._replace(prefixes={})
    assert gate_css.diff_violations(diff(F, other), bare) == []
    assert gate_css.diff_violations(diff(F, "z-index: var(--layer-top);"), bare) == []
    assert len(gate_css.diff_violations(diff(F, "padding: 5px;"), bare)) == 1
    assert len(gate_css.diff_violations(diff(F, "z-index: 12;"), bare)) == 1


def test_ghost_vars_on_synthetic_tree(tmp_path):
    src = tmp_path / "front" / "src"
    src.mkdir(parents=True)
    (src / "a.css").write_text(
        ":root { --defined: 1; }\n"
        ".a { color: var(--ghost); border: var(--defined); margin: var(--gh2, 1px);"
        " width: var(--inline); }\n"
        "/* .b { color: var(--commented); } */\n"
    )
    (src / "c.tsx").write_text("const s = { '--inline': 1 }\n")
    r = R._replace(root=tmp_path)
    assert gate_css.ghost_vars(r) == {"--ghost": ["front/src/a.css:2"]}
    out = "\n".join(gate_css.check_ghosts(r))
    assert "--ghost" in out and "--inline" not in out and "--gh2" not in out


@pytest.fixture
def css_repo(repo, monkeypatch):
    (repo / "front/src/tokens.css").write_text(":root { --space-1: 4px; --radius-1: 2px; }\n")
    (repo / "front/src/a.css").write_text(".a { padding: 3px; }\n")  # dette commitée
    from conftest import sh

    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "css")
    monkeypatch.setenv("AGENTIK_CSS_TOKEN_FILES", "front/src/tokens.css")
    monkeypatch.setenv("AGENTIK_CSS_PREFIXES", "space=--space-,radius=--radius-")
    return repo


def test_end_to_end_existing_debt_passes_added_literal_fails(css_repo, capsys):
    assert gate_css.main(["--base", "HEAD"]) == 0
    (css_repo / "front/src/a.css").write_text(".a { padding: 3px; }\n.b {\n  padding: 5px;\n}\n")
    (css_repo / "front/src/new.css").write_text(".n {\n  border-radius: 9px;\n  color: var(--nope);\n}\n")
    assert gate_css.main(["--base", "HEAD"]) == 1
    out = capsys.readouterr().out
    assert "front/src/a.css:3" in out and "var(--space-*)" in out
    assert "front/src/new.css:2" in out  # fichier non suivi : compté en entier
    assert "--nope" in out  # variable fantôme
    assert "a.css:1" not in out  # la dette commitée n'est pas facturée


def test_token_files_are_required_and_must_exist(css_repo, monkeypatch):
    monkeypatch.setenv("AGENTIK_CSS_TOKEN_FILES", "front/src/absent.css")
    with pytest.raises(gate_css.GateError, match="fichiers absents"):
        gate_css.main(["--base", "HEAD"])
    monkeypatch.delenv("AGENTIK_CSS_TOKEN_FILES")
    with pytest.raises(gate_css.GateError, match="AGENTIK_CSS_TOKEN_FILES"):
        gate_css.main(["--base", "HEAD"])


def test_usage_error_exits_2():
    with pytest.raises(SystemExit) as e:
        gate_css.main(["--bogus"])
    assert e.value.code == 2
