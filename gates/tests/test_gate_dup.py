"""Contrôle de gate_dup.py : le cliquet ne facture au cas QUE les clones neufs.

Porté de HiLite `.opencode/pipeline/tests/test_gate_dup.py`. Deux attentes ont
changé, volontairement : le chemin affiché est complet (jscpd nomme les fichiers
relativement à leur racine de scan, l'original omettait `src/`), et un jscpd
absent est une ERREUR, plus un passage avec avertissement.

Lancer : uvx pytest gates/tests/test_gate_dup.py -q
"""

import gate_dup
import pytest
from config import GateError


ROOTS = {"python": "backend/src", "typescript": "front/src", "tsx": "front/src"}


def test_describe_prefixes_the_scan_root(cfg):
    """jscpd nomme les fichiers depuis leur racine de scan : c'est le format qui dit la voie."""
    assert gate_dup.scan_roots(cfg) == ROOTS
    d = {
        "format": "python",
        "kind": "exact",
        "lines": 8,
        "firstFile": {"name": "api/a.py", "start": 71},
        "secondFile": {"name": "api/b.py", "start": 125},
    }
    assert (
        gate_dup.describe(d, ROOTS)
        == "    backend/src/api/a.py:71 ≡ backend/src/api/b.py:125 (8 lignes)"
    )
    assert gate_dup.describe({**d, "format": "tsx"}, ROOTS).startswith("    front/src/")


def test_only_new_clones_are_billed(monkeypatch, cfg):
    """La dette préexistante (isNew false) ne bloque pas ; un clone neuf, si."""
    report = {
        "duplicates": [
            {
                "isNew": False,
                "format": "python",
                "kind": "exact",
                "lines": 9,
                "firstFile": {"name": "a.py", "start": 1},
                "secondFile": {"name": "b.py", "start": 1},
            },
            {
                "isNew": True,
                "format": "python",
                "kind": "exact",
                "lines": 12,
                "firstFile": {"name": "c.py", "start": 3},
                "secondFile": {"name": "d.py", "start": 40},
            },
        ]
    }

    seen = {}

    def fake_run(cmd, *a, **kw):
        seen["cmd"] = cmd
        idx = cmd.index("--output")
        (gate_dup.Path(cmd[idx + 1]) / "jscpd-report.json").write_text(
            gate_dup.json.dumps(report)
        )

        class R:
            stdout = stderr = ""
            returncode = 0

        return R()

    monkeypatch.setattr(gate_dup, "run", fake_run)
    clones = gate_dup.new_clones(cfg, "HEAD")
    assert [c["firstFile"]["name"] for c in clones] == ["c.py"]
    # périmètre et exclusions viennent de la configuration, pas de constantes
    cmd = seen["cmd"]
    assert {"backend/src", "front/src"} <= set(cmd)
    assert "**/backend/tests/**" in cmd[cmd.index("--ignore") + 1]
    assert cmd[cmd.index("--baseline-from-ref") + 1] == "HEAD"


def test_missing_binary_is_an_error(monkeypatch, cfg, capsys):
    """L'original : outil absent = WARN et exit 0. Ici : la gate échoue, code 2."""
    monkeypatch.setenv("AGENTIK_JSCPD_CMD", "jscpd-qui-n-existe-pas")
    import config

    with pytest.raises(GateError, match="introuvable"):
        gate_dup.new_clones(config.load(), "HEAD")
    monkeypatch.setattr(gate_dup, "load", config.load)
    assert gate_dup.main_guarded(lambda: gate_dup.main(["--base", "HEAD"])) == 2
    assert "n'a pas pu tourner" in capsys.readouterr().out


def test_no_report_is_an_error(monkeypatch, cfg):
    class R:
        stdout, stderr, returncode = "", "boom", 1

    monkeypatch.setattr(gate_dup, "run", lambda *a, **k: R())
    with pytest.raises(GateError, match="aucun rapport"):
        gate_dup.new_clones(cfg, "HEAD")
