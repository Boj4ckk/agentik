"""Contrôle de common.py (ex-complexity.py) : ce que radon remonte, à quelle
fonction une ligne modifiée est imputée, la carte des lignes et le risque au delta.

Porté de HiLite `.opencode/pipeline/tests/test_complexity.py`. Adaptations : la
configuration est passée explicitement (plus de ROOT calculé depuis le script),
le test frontend écrit sa sonde dans une copie jetable, et le test du mode PEER
est remplacé par ceux du périmètre « diff depuis la base ».

Lancer : uvx pytest gates/tests -q
"""

import common as cx
import config
import pytest
from conftest import sh

SOURCE = """\
class Service:
    def method(self, x):
        if x:
            return 1
        return 0


def outer(x):
    def inner(y):
        if y:
            return 1
        elif y is None:
            return 2
        return 3

    if x:
        return inner(x)
    return 0
"""


def test_functions_and_touched(cfg, tmp_path):
    f = tmp_path / "probe.py"
    f.write_text(SOURCE)
    funcs = {fn.name: fn for fn in cx.functions(cfg, [str(f)])}

    # méthodes et closures remontées, blocs de classe ignorés
    assert set(funcs) == {"Service.method", "outer", "outer.inner"}
    # radon compte la closure à part de sa parente
    assert (funcs["outer"].complexity, funcs["outer.inner"].complexity) == (2, 3)

    def hit(*lines):
        return {
            fn.name for fn in cx.touched(list(funcs.values()), {str(f): set(lines)})
        }

    assert hit(11) == {"outer.inner"}  # ligne dans la closure → la plus interne
    assert hit(17) == {"outer"}  # corps de outer, hors closure
    assert hit(4, 17) == {"Service.method", "outer"}
    assert hit(7) == set()  # ligne vide entre deux fonctions


FRONT_SOURCE = """\
export function outer(x: number) {
  const inner = (y: number) => {
    if (y > 1) return 1
    else if (y < 0) return 2
    return 3
  }
  return x ? inner(x) : 0
}

export class Service {
  method(x: boolean) {
    return x ? 1 : 0
  }
}
"""


@pytest.fixture
def front_probe(project):
    """Fichier dans le src du frontend : ESLint 9 ignore ce qui est hors de son cwd."""
    f = project.lane_dir("frontend") / "src" / "__probe_complexity.ts"
    f.write_text(FRONT_SOURCE)
    yield "src/__probe_complexity.ts"
    f.unlink()


def test_front_functions_and_touched(project, front_probe):
    funcs = {fn.start: fn for fn in cx.functions(project, [front_probe], "frontend")}

    # bornes lues sur le nœud signalé par la règle `complexity` d'ESLint
    assert {s: (f.end, f.complexity) for s, f in funcs.items()} == {
        1: (8, 2),  # outer : le ternaire
        2: (6, 3),  # inner, compté à part de outer
        11: (13, 2),  # méthode
    }

    def hit(*lines):
        return {
            fn.start
            for fn in cx.touched(list(funcs.values()), {front_probe: set(lines)})
        }

    assert hit(4) == {2}  # dans la closure → la plus interne
    assert hit(7) == {1}  # corps de outer, hors closure
    assert hit(9) == set()  # entre deux fonctions


def test_crap_score():
    assert cx.crap_score(12, 0.0) == 156  # 12² + 12
    assert cx.crap_score(25, 1.0) == 25  # entièrement couverte : crap = complexité
    assert cx.crap_score(25, 0.8) < 30 < cx.crap_score(26, 0.8)


def test_function_coverage_counts_executable_lines_only():
    f = cx.Function("src/x.py", "f", 2, start=1, end=10)
    # lignes 2-7 : docstring, commentaire, vides — absentes de la couverture
    hits = {1: 1, 8: 1, 9: 0, 10: 1}
    assert cx.function_coverage(f, hits) == 0.75  # 3 exécutables couvertes sur 4
    assert cx.function_coverage(f, None) == 0.0  # fichier qu'aucun test n'importe
    assert (
        cx.function_coverage(f, {42: 1}) is None
    )  # aucune ligne exécutable dans la fonction


def test_perimeter_is_diff_since_base_plus_untracked(cfg, repo):
    """Périmètre = fichiers src du diff depuis la base + fichiers non suivis ;
    tests, ressources et fichiers hors src exclus."""
    (repo / "front/src/utils/a.ts").write_text("export const a = 1\nexport const b = 2\n")
    (repo / "front/src/utils/a.test.ts").write_text("it('a', () => { expect(1).toBe(1) })\n")
    (repo / "front/src/utils/new.tsx").write_text("export const n = 1\nexport const m = 2\n")
    (repo / "front/src/fr.json").write_text("{}\n")
    (repo / "front/vite.config.ts").write_text("export default {}\n")

    added = cx.added_lines(cfg, "HEAD", "frontend")
    assert added["src/utils/a.ts"] == {2}
    assert added["src/utils/new.tsx"] == {1, 2}  # non suivi : compté en entier
    assert cx.src_files(cfg, "HEAD", "frontend") == ["src/utils/a.ts", "src/utils/new.tsx"]


def test_deleted_file_is_not_in_the_perimeter(cfg, repo):
    (repo / "backend/src/services/x.py").unlink()
    assert cx.src_files(cfg, "HEAD", "backend") == []


def test_missing_base_commit_is_an_error_not_a_pass(cfg):
    """L'original retombait sur HEAD avec un WARN : diff vide, gate verte."""
    with pytest.raises(config.GateError, match="introuvable"):
        cx.resolve_base(cfg, "deadbeefdeadbeef")


def test_base_defaults_to_merge_base_with_main(cfg, repo, monkeypatch):
    first = sh(repo, "git", "rev-parse", "HEAD").strip()
    sh(repo, "git", "checkout", "-q", "-b", "tache")
    (repo / "backend/src/services/x.py").write_text("def f(x):\n    return x + 1\n")
    sh(repo, "git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "impl")
    assert cx.resolve_base(cfg, None) == first
    assert cx.resolve_base(cfg, "HEAD") != first  # l'argument l'emporte

    monkeypatch.delenv("AGENTIK_MAIN_BRANCH")
    with pytest.raises(config.GateError, match="commit de base absent"):
        cx.resolve_base(config.load(), None)


def test_unconfigured_lane_is_an_error(monkeypatch, repo):
    monkeypatch.delenv("AGENTIK_BACKEND_DIR")
    with pytest.raises(config.GateError, match="AGENTIK_BACKEND_DIR"):
        config.load().lane("backend")


def test_missing_tool_is_an_error_not_an_empty_measure(cfg, repo, monkeypatch):
    """L'original rendait [] quand radon manquait : aucune fonction, donc gate verte."""
    monkeypatch.setenv("AGENTIK_RADON_CMD", "radon-qui-n-existe-pas")
    with pytest.raises(config.GateError, match="introuvable"):
        cx.functions(config.load(), ["src/services/x.py"])


def test_unparsable_file_is_an_error(cfg, repo):
    (repo / "backend/src/services/x.py").write_text("def (:\n")
    with pytest.raises(config.GateError, match="ne peut pas analyser"):
        cx.functions(cfg, ["src/services/x.py"])


def test_with_baseline_on_a_real_repo(cfg, repo):
    """Bout en bout, radon et git réels : une fonction existante alourdie, une neuve."""
    (repo / "backend/src/services/x.py").write_text(
        "def f(x):\n    if x:\n        return 1\n    return x\n\n\ndef g(y):\n    return y\n"
    )
    pairs = {f.name: (f.complexity, b) for f, b in cx.with_baseline(
        cfg, cx.src_files(cfg, "HEAD"), "backend", "HEAD")}
    assert pairs == {"f": (2, 1), "g": (1, None)}


def test_glob_patterns():
    m = lambda pat, p: bool(config.glob_re(pat).match(p))  # noqa: E731
    assert m("backend/tests/**", "backend/tests/unit/test_x.py")
    assert m("front/src/**/*.test.*", "front/src/a.test.ts")  # zéro dossier
    assert m("front/src/**/*.test.*", "front/src/a/b/c.test.tsx")
    assert not m("front/src/*.test.*", "front/src/a/b.test.ts")  # * ne franchit pas /
    assert not m("backend/tests/**", "backend/src/tests.py")


# ═══════════════════════════════════════════════════════════════════════════════
# Delta (« Clean as You Code ») : une fonction EXISTANTE touchée n'est plus
# facturée pour sa dette, seulement pour ce que le changement lui ajoute.
# Trois fonctions PURES portent la logique — testées ici sans git ni radon.
# ═══════════════════════════════════════════════════════════════════════════════

LANES = ("backend", "frontend-react")  # dossiers de voie retirés des chemins

# `git diff -U0` d'une insertion pure : 2 lignes apparaissent après l'ancienne
# ligne 10, donc aux lignes courantes 11 et 12 (`-10,0` = l'ancien côté est vide).
DIFF_INSERT = """\
diff --git a/backend/src/services/x.py b/backend/src/services/x.py
index 1111111..2222222 100644
--- a/backend/src/services/x.py
+++ b/backend/src/services/x.py
@@ -10,0 +11,2 @@ def existing(self):
+    log.info("trace")
+    log.info("encore")
"""

# Suppression pure : les anciennes lignes 10-11 disparaissent, rien n'est ajouté
# (`+9,0` = le nouveau côté est vide, 9 est la dernière ligne conservée avant).
DIFF_DELETE = """\
--- a/backend/src/services/x.py
+++ b/backend/src/services/x.py
@@ -10,2 +9,0 @@ def existing(self):
-    log.info("trace")
-    log.info("encore")
"""

# Remplacement : 3 anciennes lignes → 2 nouvelles. Les 2 nouvelles sont AJOUTÉES
# (git ne sait pas dire « la ligne 10 est l'ancienne 10 modifiée »).
DIFF_REPLACE = """\
--- a/backend/src/services/x.py
+++ b/backend/src/services/x.py
@@ -10,3 +10,2 @@ def existing(self):
-    a = 1
-    b = 2
-    c = 3
+    a, b = 1, 2
+    c = 3
"""

# Trois fichiers, deux voies, et un fichier SUPPRIMÉ. Noter `@@ -20 +23 @@` :
# git omet `,1` quand le compte vaut 1 — la forme la plus fréquente.
DIFF_MULTI = """\
diff --git a/frontend-react/src/pages/ClipPage.tsx b/frontend-react/src/pages/ClipPage.tsx
--- a/frontend-react/src/pages/ClipPage.tsx
+++ b/frontend-react/src/pages/ClipPage.tsx
@@ -5,0 +6,3 @@ export default function ClipPage() {
+  const a = 1
+  const b = 2
+  const c = 3
@@ -20 +23 @@ export default function ClipPage() {
-  const ancien = 1
+  const renomme = 1
diff --git a/backend/src/services/x.py b/backend/src/services/x.py
--- a/backend/src/services/x.py
+++ b/backend/src/services/x.py
@@ -2 +2 @@ def f():
-    return 1
+    return 2
diff --git a/frontend-react/src/legacy.ts b/frontend-react/src/legacy.ts
deleted file mode 100644
--- a/frontend-react/src/legacy.ts
+++ /dev/null
@@ -1,3 +0,0 @@
-const a = 1
-const b = 2
-const c = 3
"""


def test_parse_line_map_pure_insertion():
    """Insertion : les lignes d'AVANT gardent leur numéro, les insérées sont absentes.

    La carte va au moins jusqu'au dernier hunk ; `git diff` ne dit pas où finit le
    fichier, donc ce qu'elle contient AU-DELÀ n'est pas imposé — mais doit porter
    le bon décalage (−2 lignes) si elle le contient.
    """
    m = cx.parse_line_map(DIFF_INSERT, LANES)["src/services/x.py"]

    assert (m[1], m[10]) == (1, 10)  # en amont de l'insertion : identité
    # AJOUTÉES : elles n'existent pas dans la base
    assert not {11, 12} & set(m)
    assert all(m[n] == n - 2 for n in m if n > 12)


def test_parse_line_map_pure_deletion():
    """Suppression : aucune ligne ajoutée, donc aucun trou dans la carte."""
    m = cx.parse_line_map(DIFF_DELETE, LANES)["src/services/x.py"]

    assert all(m[n] == n for n in range(1, 10))  # en amont : identité
    assert set(range(1, 10)) <= set(m)  # rien n'est « ajouté », rien ne manque
    assert all(m[n] == n + 2 for n in m if n > 9)  # en aval : +2 dans la base


def test_parse_line_map_replacement_marks_new_lines_as_added():
    """Remplacement : les lignes réécrites comptent comme AJOUTÉES.

    C'est le mécanisme qui fait qu'une fonction dont l'EN-TÊTE change est traitée
    comme nouvelle : sa ligne de départ n'est plus dans la carte.
    """
    m = cx.parse_line_map(DIFF_REPLACE, LANES)["src/services/x.py"]

    assert m[9] == 9
    assert not {10, 11} & set(m)  # les 2 lignes réécrites
    assert all(m[n] == n + 1 for n in m if n > 11)  # 3 retirées − 2 ajoutées


def test_parse_line_map_multi_file_strips_lane_prefix_and_skips_deletions():
    lm = cx.parse_line_map(DIFF_MULTI, LANES)

    # clés comme `added_lines()` : relatives au dossier de la voie, les deux voies
    # dans un même diff, et le fichier supprimé (`+++ /dev/null`) ABSENT — son
    # hunk ne doit surtout pas être imputé au fichier précédent du diff.
    assert set(lm) == {"src/pages/ClipPage.tsx", "src/services/x.py"}

    clip = lm["src/pages/ClipPage.tsx"]
    assert clip[5] == 5  # avant le 1er hunk
    assert not {6, 7, 8} & set(clip)  # les 3 lignes insérées
    # ENTRE les deux hunks : décalage +3 côté courant, la carte le rend
    assert (clip[9], clip[22]) == (6, 19)
    assert 23 not in clip  # la ligne réécrite du 2e hunk
    assert all(clip[n] == n - 3 for n in clip if n > 23)

    back = lm["src/services/x.py"]
    assert back[1] == 1
    assert 2 not in back  # la ligne réécrite
    assert all(back[n] == n for n in back if n > 2)  # 1 pour 1 : aucun décalage


def test_match_baseline_pairs_an_unchanged_function():
    """Fonction non déplacée : la carte est l'identité, l'appariement est direct."""
    identite = {n: n for n in range(1, 20)}  # une ligne insérée en 20
    lmaps = {"src/a.py": identite | {n: n - 1 for n in range(21, 60)}}
    f = cx.Function("src/a.py", "handler", 9, 10, 31)
    base = [cx.Function("src/a.py", "handler", 8, 10, 30)]

    assert cx.match_baseline([f], base, lmaps) == [(f, 8)]


def test_match_baseline_pairs_a_function_shifted_by_an_upstream_insertion():
    """3 lignes insérées en amont (6-8) : la fonction commence 3 lignes plus bas
    qu'au commit de base. Sans la carte, on la croirait nouvelle — et on
    facturerait sa dette au changement."""
    lmaps = {"src/a.py": {n: n for n in range(1, 6)} | {n: n - 3 for n in range(9, 60)}}
    f = cx.Function("src/a.py", "handler", 9, 13, 36)  # 13 → 10 dans la base
    base = [cx.Function("src/a.py", "handler", 8, 10, 30)]

    assert cx.match_baseline([f], base, lmaps) == [(f, 8)]


def test_match_baseline_treats_a_rewritten_header_as_new():
    """En-tête modifié → la ligne de départ est une ligne AJOUTÉE, donc absente de
    la carte : fonction NOUVELLE, tenue au seuil. Choix assumé — un en-tête
    réécrit (signature, décorateur, nom) est un engagement neuf."""
    lmaps = {"src/a.py": {n: n for n in range(1, 10)}}  # 10-11 réécrites
    f = cx.Function("src/a.py", "handler", 12, 10, 40)
    base = [cx.Function("src/a.py", "handler", 8, 10, 30)]

    assert cx.match_baseline([f], base, lmaps) == [(f, None)]


def test_match_baseline_disambiguates_by_line_not_by_name():
    """Le cas piégeux : ESLint nomme la moitié des fonctions frontend
    `Arrow function`. Le nom seul n'apparie RIEN ; la ligne de départ, oui.
    L'ordre d'entrée est conservé (gate_cx s'appuie sur le tri de `touched()`)."""
    path = "src/pages/ClipPage.tsx"
    # 4 lignes insérées en 40-43 : ce qui suit glisse de 4
    lmaps = {path: {n: n for n in range(1, 40)} | {n: n - 4 for n in range(44, 300)}}
    first = cx.Function(path, "Arrow function", 4, 12, 20)  # 12 → 12
    second = cx.Function(path, "Arrow function", 14, 84, 120)  # 84 → 80
    base = [
        cx.Function(path, "Arrow function", 12, 80, 110),  # la 2e, listée en 1er
        cx.Function(path, "Arrow function", 3, 12, 18),
    ]

    assert cx.match_baseline([first, second], base, lmaps) == [(first, 3), (second, 12)]


def test_match_baseline_treats_an_unknown_file_as_new():
    """Fichier absent de la carte = fichier nouveau (non suivi par git) : tout ce
    qu'il contient est neuf, même un nom déjà vu ailleurs."""
    f = cx.Function("src/new_module.py", "handler", 12, 1, 40)
    base = [cx.Function("src/a.py", "handler", 4, 1, 40)]

    assert cx.match_baseline([f], base, lmaps={}) == [(f, None)]


def test_match_baseline_requires_both_line_and_name():
    """Ligne appariée mais nom différent : la fonction de base n'est pas la même
    (renommage, ou une autre fonction a pris la place) → nouvelle."""
    lmaps = {"src/a.py": {10: 10}}
    f = cx.Function("src/a.py", "renomme", 12, 10, 40)
    base = [cx.Function("src/a.py", "handler", 4, 10, 30)]

    assert cx.match_baseline([f], base, lmaps) == [(f, None)]


def test_added_line_coverage_counts_added_executable_lines_only():
    """Remplace le CRAP d'une fonction existante non aggravée : on ne mesure que
    ce que le changement a écrit."""
    f = cx.Function("src/x.py", "handler", 9, start=10, end=30)
    added = {12, 13, 14, 15, 99}  # 15 non exécutable, 99 hors de la fonction
    hits = {10: 1, 11: 1, 12: 1, 13: 0, 14: 2, 20: 1, 99: 1}

    assert cx.added_line_coverage(f, added, hits) == pytest.approx(2 / 3)


def test_added_line_coverage_edge_cases():
    """Même sémantique que `function_coverage` : pas de hits = 0 %, rien à
    mesurer = None (l'appelant saute la fonction au lieu de la noter 0)."""
    f = cx.Function("src/x.py", "handler", 9, start=10, end=30)

    assert cx.added_line_coverage(f, {12}, None) == 0.0  # fichier non importé
    assert cx.added_line_coverage(f, {12}, {20: 1}) is None  # 12 non exécutable
    assert cx.added_line_coverage(f, set(), {12: 1}) is None  # aucune ligne ajoutée


def test_added_line_coverage_ignores_untouched_lines_even_when_covered():
    """Le cœur du delta : la couverture héritée du reste de la fonction ne rachète
    PAS la ligne ajoutée non couverte — sinon toucher ClipPage serait gratuit."""
    f = cx.Function("src/pages/ClipPage.tsx", "ClipPage", 49, start=1, end=100)
    hits = {n: 1 for n in range(1, 101)} | {42: 0}

    assert cx.function_coverage(f, hits) == pytest.approx(0.99)  # presque tout couvert…
    assert cx.added_line_coverage(f, {42}, hits) == 0.0  # …mais la ligne écrite, non


def test_delta_risk_new_function_is_judged_on_crap():
    """Fonction NOUVELLE : le CRAP classique. Du code neuf n'a pas de dette à
    invoquer — il doit être simple, ou testé."""
    f = cx.Function("src/x.py", "parse", 12, start=1, end=40)
    hits = {n: 0 for n in range(1, 41)}  # rien de couvert → crap 156

    raison = cx.delta_risk(
        f, None, added=set(range(1, 41)), hits=hits, seuil_crap=30, seuil_cov=70
    )
    assert raison and "crap" in raison and "nouvelle" in raison
    # la même fonction entièrement couverte : crap = complexité = 12 ≤ 30
    couvert = {n: 1 for n in range(1, 41)}
    assert cx.delta_risk(f, None, set(range(1, 41)), couvert, 30, 70) is None


def test_delta_risk_existing_function_is_judged_on_added_lines_only():
    """Fonction EXISTANTE : son CRAP est dominé par une complexité qu'elle avait
    DÉJÀ. ClipPage à 49 garde un crap de 49 même testée à 100 %, donc le seuil de
    30 y est inatteignable : juger sur ce motif interdirait d'y toucher. On exige
    ce qui dépend du changement — que les lignes écrites soient testées."""
    clip = cx.Function("src/pages/ClipPage.tsx", "ClipPage", 49, start=1, end=2400)
    tout_couvert = {n: 1 for n in range(1, 2401)}

    # dette gelée + lignes ajoutées testées → acceptable, alors que crap = 49 > 30
    assert cx.crap_score(49, 1.0) > 30
    assert cx.delta_risk(clip, 49, {100, 101}, tout_couvert, 30, 70) is None

    # une seule des deux lignes écrites testée → 50 % < 70 %
    partiel = tout_couvert | {101: 0}
    raison = cx.delta_risk(clip, 49, {100, 101}, partiel, 30, 70)
    assert raison and "50%" in raison and "existante" in raison


def test_delta_risk_is_silent_when_there_is_nothing_to_measure():
    """Aucune ligne ajoutée exécutable : on saute la fonction au lieu de la noter 0
    (une suppression pure, ou des lignes non exécutables — accolades, types)."""
    f = cx.Function("src/x.py", "handler", 9, start=10, end=30)

    assert (
        cx.delta_risk(f, 9, added=set(), hits={12: 1}, seuil_crap=30, seuil_cov=70)
        is None
    )
    assert cx.delta_risk(f, 9, {99}, {99: 0}, 30, 70) is None  # hors de la fonction
