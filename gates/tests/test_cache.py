"""Contrôle de cache.py : l'empreinte change avec tout ce dont le verdict dépend,
et se refuse (None) dès qu'elle ne peut pas être sûre.

Lancer : uvx pytest gates/tests/test_cache.py -q
"""

import time

import cache
import config
import pytest
from conftest import sh


@pytest.fixture
def state(repo, monkeypatch):
    monkeypatch.setenv("AGENTIK_TMPDIR", str(repo.parent))
    return repo


def fp(plan="backend"):
    return cache.fingerprint(config.load(), plan, "HEAD", "HEAD")


def test_same_state_same_fingerprint(state):
    assert fp() and fp() == fp()


def test_fingerprint_follows_content_index_plan_and_configuration(state, monkeypatch):
    seen = {fp()}
    (state / "backend/src/services/x.py").write_text("def f(x):\n    return x + 1\n")
    seen.add(fp())
    sh(state, "git", "add", "-A")  # même contenu, index différent
    seen.add(fp())
    (state / "nouveau.txt").write_text("a")
    seen.add(fp())
    (state / "nouveau.txt").write_text("b")  # même sortie de `git status`
    seen.add(fp())
    (state / "backend/tests/test_x.py").unlink()
    seen.add(fp())
    seen.add(fp("frontend"))
    monkeypatch.setenv("AGENTIK_SEUIL_CRAP", "12")
    seen.add(fp("frontend"))
    assert None not in seen and len(seen) == 8


def test_ignored_files_are_not_read(state):
    (state / ".gitignore").write_text("deps/\n")
    before = fp()
    (state / "deps").mkdir()
    (state / "deps/gros.bin").write_text("x" * 1000)
    assert fp() == before


def test_in_doubt_there_is_no_fingerprint(state, tmp_path, monkeypatch):
    (tmp_path / "ailleurs").mkdir()
    monkeypatch.setenv("AGENTIK_ROOT", str(tmp_path / "ailleurs"))
    assert fp() is None  # hors de tout dépôt git
    monkeypatch.setenv("AGENTIK_ROOT", str(state))
    (state / "gros.bin").write_text("x" * 100)
    monkeypatch.setattr(cache, "MAX_BYTES", 50)
    assert fp() is None  # trop à lire
    monkeypatch.setattr(cache, "MAX_BYTES", 10**6)
    assert fp()
    (state / "imbrique").mkdir()
    sh(state / "imbrique", "git", "init", "-q")
    (state / "imbrique/f.txt").write_text("x")
    sh(state / "imbrique", "git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    sh(state / "imbrique", "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i")
    assert fp() is None  # dépôt imbriqué : un dossier dont on ne lit pas le contenu


def test_only_a_recent_green_with_the_same_fingerprint_is_reused(state, monkeypatch):
    cfg, ev = config.load(), {"session_id": "s", "agent_id": "a"}
    assert cache.green_since(ev, cfg, "backend", fp()) is None
    cache.store_green(ev, cfg, "backend", fp())
    assert cache.green_since(ev, cfg, "backend", fp())
    assert cache.green_since(ev, cfg, "frontend", fp()) is None
    assert cache.green_since({"session_id": "s", "agent_id": "b"}, cfg, "backend", fp()) is None
    assert cache.green_since(ev, cfg, "backend", None) is None
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + cache.MAX_AGE + 1)
    assert cache.green_since(ev, cfg, "backend", fp()) is None  # trop ancien


def test_nothing_is_stored_without_a_fingerprint(state):
    cfg, ev = config.load(), {"session_id": "s", "agent_id": "a"}
    cache.store_green(ev, cfg, "backend", None)
    assert not config.state_file(ev, "cache").exists()


def test_a_corrupt_memory_is_a_miss(state):
    cfg, ev = config.load(), {"session_id": "s", "agent_id": "a"}
    config.state_file(ev, "cache").write_text("{pas du json")
    assert cache.green_since(ev, cfg, "backend", fp()) is None
