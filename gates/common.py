"""common.py — bibliothèque partagée des gates : le diff, les fonctions TOUCHÉES,
leur complexité, et le risque au DELTA.

Issu de `complexity.py` du pipeline HiLite. Ce qui a changé : plus de
`state.json`, de `plan.md` ni de « cas ». Le commit de base est un argument, le
périmètre est le diff depuis ce commit plus les fichiers non suivis, et la racine
du projet vient de `config.load()` — jamais de l'emplacement de ce fichier.

Moteurs de complexité : radon (backend) ; la règle `complexity` d'ESLint, via
complexity_front.mjs (frontend). Aucune complexité n'est calculée ici.

« Touchée » = contient une ligne ajoutée depuis la base (git diff -U0), ou
appartient à un fichier non suivi. Une ligne est imputée à sa fonction la plus
INTERNE : radon comme ESLint comptent une fonction imbriquée à part de sa parente.

MESURE AU DELTA (« Clean as You Code ») :

  - fonction NOUVELLE   → tenue au seuil, et jugée au CRAP ;
  - fonction EXISTANTE  → ne doit pas devenir plus complexe qu'à la base, et
                          seules ses LIGNES AJOUTÉES sont exigées couvertes.

Sans ça, un composant React de 2 400 lignes et 49 de complexité coûte 49 dès
qu'on y touche une ligne : tout refactor du legacy devient plus cher que son
contournement, et la gate pousse à dupliquer plutôt qu'à factoriser.

Contrairement à l'original, rien ici n'est permissif : un outil absent, une
sortie illisible ou un commit introuvable lèvent `GateError`.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, NamedTuple

from config import PREFIX, Config, GateError, load

HERE = Path(__file__).resolve().parent  # pour trouver complexity_front.mjs, rien d'autre


class Function(NamedTuple):
    path: str  # relatif au dossier de la voie, ex. src/services/x.py
    name: str
    complexity: int
    start: int
    end: int


# ────────────────────────────────────────────────────────────────────────────
# Exécution : sous-processus et ligne de commande
# ────────────────────────────────────────────────────────────────────────────


def run(
    cmd: list[str], cwd: Path, timeout: int = 300, input: str | None = None, env=None
) -> subprocess.CompletedProcess:
    """`subprocess.run` qui transforme « outil absent » et « délai dépassé » en GateError."""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=timeout,
            input=input,
            env=env,
        )
    except FileNotFoundError:
        raise GateError(f"outil introuvable : {cmd[0]}") from None
    except subprocess.TimeoutExpired:
        raise GateError(
            f"délai dépassé ({timeout} s) : {' '.join(cmd[:4])}…"
        ) from None
    except OSError as e:
        raise GateError(f"{cmd[0]} : {e}") from None


def git(cfg: Config, *args: str, check: bool = True, timeout: int = 120) -> str:
    """Sortie d'une commande git lancée à la racine du projet."""
    r = run(["git", "-c", "core.quotePath=false", *args], cfg.root, timeout)
    if check and r.returncode != 0:
        raise GateError(f"git {' '.join(args[:3])} a échoué : {r.stderr.strip()[-300:]}")
    return r.stdout


def resolve_rev(cfg: Config, rev: str, what: str) -> str:
    """SHA complet de `rev`, ou GateError si le commit n'existe pas dans ce dépôt."""
    r = run(
        ["git", "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cfg.root, 30
    )
    if r.returncode != 0 or not r.stdout.strip():
        raise GateError(
            f"{what} introuvable : « {rev} » n'est pas un commit de {cfg.root} "
            "(dépôt absent, clone superficiel, ou référence fausse)"
        )
    return r.stdout.strip()


def resolve_base(cfg: Config, arg: str | None) -> str:
    """Commit de base : argument, sinon AGENTIK_BASE, sinon merge-base(HEAD, branche
    principale). Aucun repli silencieux sur HEAD : un diff vide rendrait toutes les
    gates vertes sans rien mesurer."""
    rev = arg or cfg.get("BASE")
    if rev:
        return resolve_rev(cfg, rev, "commit de base")
    main = cfg.main_branch
    if not main:
        raise GateError(
            f"commit de base absent : passe --base <commit>, ou définis {PREFIX}BASE "
            f"ou {PREFIX}MAIN_BRANCH"
        )
    resolve_rev(cfg, main, f"branche principale ({PREFIX}MAIN_BRANCH)")
    r = run(["git", "merge-base", "HEAD", main], cfg.root, 30)
    if r.returncode != 0 or not r.stdout.strip():
        raise GateError(f"aucun ancêtre commun entre HEAD et {main}")
    return r.stdout.strip()


def resolve_freeze(cfg: Config, arg: str | None) -> str:
    """Commit du gel des tests : argument, sinon AGENTIK_FREEZE, sinon HEAD (les
    agents ne commitent pas : ce qui est dans HEAD existait à leur démarrage)."""
    return resolve_rev(cfg, arg or cfg.get("FREEZE") or "HEAD", "commit du gel")


def parser(doc: str, lane: bool = False) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(doc or "").strip().splitlines()[0],
        epilog="codes de sortie : 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner",
    )
    p.add_argument(
        "--base",
        help=f"commit de base (défaut : {PREFIX}BASE, sinon merge-base avec la branche principale)",
    )
    if lane:
        p.add_argument("lane", choices=("backend", "frontend"))
    return p


def main_guarded(body: Callable[[], int]) -> int:
    """Lance une gate. GateError → message clair et code 2, jamais un succès."""
    try:
        return body()
    except GateError as e:
        print(f"ERREUR la gate n'a pas pu tourner : {e}")
        return 2


def tempdir(cfg: Config, prefix: str = "agentik-") -> tempfile.TemporaryDirectory:
    """Dossier temporaire HORS du projet, propre à cette exécution : deux agents
    dans le même dépôt n'écrasent pas leurs rapports."""
    return tempfile.TemporaryDirectory(prefix=prefix, dir=cfg.tmp_parent())


# ────────────────────────────────────────────────────────────────────────────
# Diff : lignes ajoutées, périmètre, carte des lignes
# ────────────────────────────────────────────────────────────────────────────

DIFF_OPTS = ("--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/")


def diff_text(cfg: Config, base: str, lane: str = "backend") -> str:
    """Le `git diff -U0` des sources de la voie, contre `base`."""
    return git(
        cfg, "diff", "-U0", *DIFF_OPTS, base, "--", cfg.lane(lane).src_root
    )


def added_lines(cfg: Config, base: str, lane: str = "backend") -> dict[str, set[int]]:
    """Lignes ajoutées depuis `base`, par fichier relatif au dossier de la voie.

    `git diff` ignore les fichiers non suivis : un fichier créé et pas encore
    ajouté à l'index compte donc en entier (sinon tout code nouveau dans un
    nouveau fichier échapperait à la mesure).
    """
    ln = cfg.lane(lane)
    prefix = ln.dir + "/"
    out: dict[str, set[int]] = {}
    current = None
    for line in diff_text(cfg, base, lane).splitlines():
        if line.startswith("+++ "):
            # `+++ /dev/null` (fichier supprimé) : rien à imputer, et surtout pas
            # au fichier précédent du diff.
            current = (
                line[6:].strip().removeprefix(prefix)
                if line.startswith("+++ b/")
                else None
            )
        elif line.startswith("@@") and current:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m:
                start, n = int(m.group(1)), int(m.group(2) or 1)
                out.setdefault(current, set()).update(range(start, start + n))
    untracked = git(
        cfg, "ls-files", "--others", "--exclude-standard", "-z", "--", ln.src_root
    ).split("\0")
    for f in untracked:
        if f.endswith(ln.exts):
            n = len((cfg.root / f).read_text(errors="ignore").splitlines())
            out[f.removeprefix(prefix)] = set(range(1, n + 1))
    return out


def src_files(cfg: Config, base: str, lane: str = "backend") -> list[str]:
    """Fichiers source du périmètre : ceux du diff, relatifs au dossier de la voie.

    Les tests sont exclus : ils mesurent, ils ne sont pas mesurés. Un fichier
    supprimé n'en fait pas partie (rien à mesurer).
    """
    ln = cfg.lane(lane)
    return sorted(
        f
        for f in added_lines(cfg, base, lane)
        if f.startswith(ln.src + "/")
        and f.endswith(ln.exts)
        and not ln.is_test(f"{ln.dir}/{f}")
        and (cfg.root / ln.dir / f).is_file()
    )


def parse_added(diff: str) -> list[tuple[str, int, str]]:
    """(fichier relatif à la racine, n° de ligne, texte) des lignes ajoutées d'un diff -U0."""
    out: list[tuple[str, int, str]] = []
    path, n = None, 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:].rstrip("\t") if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            n = int(m.group(1)) if m else 0
        elif line.startswith("+") and not line.startswith("+++"):
            if path:
                out.append((path, n, line[1:]))
            n += 1
    return out


def added_text(cfg: Config, base: str, paths: list[str]) -> list[tuple[str, int, str]]:
    """Lignes ajoutées depuis `base` sous `paths` (relatifs à la racine), fichiers
    non suivis compris (comptés en entier)."""
    out = parse_added(git(cfg, "diff", "-U0", *DIFF_OPTS, base, "--", *paths))
    untracked = git(
        cfg, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths
    ).split("\0")
    for f in filter(None, untracked):
        try:
            lines = (cfg.root / f).read_text().splitlines()
        except (OSError, UnicodeDecodeError):
            continue  # binaire ou illisible : pas du texte à juger
        out += [(f, n, text) for n, text in enumerate(lines, 1)]
    return out


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _lane_path(target: str, prefixes: tuple[str, ...]) -> str | None:
    """Chemin d'un `+++ b/…` normalisé comme `added_lines`, ou None pour /dev/null."""
    if target == "/dev/null":
        return None
    path = target.removeprefix("b/")
    for dir_ in prefixes:
        path = path.removeprefix(dir_ + "/")
    return path


def parse_line_map(
    diff: str, prefixes: tuple[str, ...] = ()
) -> dict[str, dict[int, int]]:
    """Depuis un `git diff -U0` : par fichier, {ligne actuelle: ligne à la base}.

    Les lignes AJOUTÉES sont ABSENTES de la carte — elles n'existent pas dans la
    base, et c'est ce trou qui fait qu'une fonction dont l'EN-TÊTE a changé est
    traitée comme nouvelle.

    La carte est dense de la ligne 1 jusqu'à la fin du dernier hunk. Au-delà, un
    diff ne dit pas où finit le fichier, donc on ne prolonge pas. C'est suffisant :
    une fonction TOUCHÉE contient une ligne ajoutée, donc située dans un hunk, donc
    sa ligne de départ est en amont du dernier hunk.

    `prefixes` = dossiers de voie à retirer des chemins, pour des clés normalisées
    comme `added_lines`.
    """
    out: dict[str, dict[int, int]] = {}
    path: str | None = None
    cur = base = 1
    for line in diff.splitlines():
        if line.startswith("+++ "):
            # Fichier supprimé : aucune version courante à cartographier. Remettre
            # `path` à None évite d'imputer ses hunks au fichier précédent du diff.
            path = _lane_path(line[4:].strip(), prefixes)
            if path:
                out.setdefault(path, {})
                cur = base = 1
            continue
        m = _HUNK_RE.match(line) if path else None
        if not m:
            continue
        base_n = int(m.group(2) or 1)
        cur_start, cur_n = int(m.group(3)), int(m.group(4) or 1)
        # Un compte nul place le hunk APRÈS la ligne citée (`+9,0` = rien d'ajouté,
        # point d'insertion après la ligne 9) : le contexte va donc jusqu'à elle.
        stop = cur_start if cur_n else cur_start + 1
        while cur < stop:
            out[path][cur] = base
            cur += 1
            base += 1
        cur += cur_n  # lignes ajoutées : sautées, donc absentes de la carte
        base += base_n  # lignes retirées : consommées côté base
    return out


# ────────────────────────────────────────────────────────────────────────────
# Fonctions et complexité
# ────────────────────────────────────────────────────────────────────────────


def _front_functions(
    cfg: Config, files: list[str], ref: str | None = None
) -> list[Function]:
    node = shutil.which("node")
    if not node:
        raise GateError("outil introuvable : node")
    front = cfg.lane_dir("frontend")
    args = ["--ref", ref, *files] if ref else files
    r = run([node, str(HERE / "complexity_front.mjs"), *args], front, 600)
    if r.returncode != 0:
        raise GateError(
            "mesure de complexité frontend en échec (ESLint du projet) : "
            + (r.stderr.strip()[-400:] or f"code {r.returncode}")
        )
    try:
        return [Function(**row) for row in json.loads(r.stdout)]
    except (json.JSONDecodeError, TypeError) as e:
        raise GateError(f"sortie de complexity_front.mjs illisible : {e}") from None


def _radon(
    cfg: Config, files: list[str], cwd: Path, strict: bool = True
) -> list[Function]:
    """`radon cc -j`. Les blocs de classe sont ignorés : radon y agrège la
    complexité des méthodes, qu'il liste déjà une par une.

    `cwd` sert à mesurer une autre version des mêmes fichiers (cf. `base_functions`).
    `strict` : un fichier que radon ne sait pas analyser lève GateError. À la base
    (strict=False) il ne contribue rien : ses fonctions seront vues comme nouvelles,
    donc tenues au seuil — le sens sévère.
    """
    r = run([*cfg.tool("radon"), "cc", *files, "-j"], cwd, 300)
    if r.returncode != 0:
        raise GateError(f"radon a échoué : {(r.stderr or r.stdout).strip()[-400:]}")
    try:
        blocks = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise GateError(f"sortie de radon illisible : {r.stdout[:200]!r}") from None
    out: list[Function] = []

    def walk(path: str, block: dict, prefix: str = "") -> None:
        name = prefix + (
            f"{block['classname']}.{block['name']}"
            if block.get("classname")
            else block["name"]
        )
        out.append(
            Function(
                path,
                name,
                int(block["complexity"]),
                int(block["lineno"]),
                int(block["endline"]),
            )
        )
        for inner in block.get("closures", []):
            walk(path, inner, prefix=name + ".")

    for path, blks in blocks.items():
        if isinstance(blks, dict):  # radon signale une erreur de parse par un dict
            if strict:
                raise GateError(
                    f"radon ne peut pas analyser {path} : {blks.get('error', blks)}"
                )
            continue
        for b in blks:
            if b.get("type") in ("function", "method"):
                walk(path, b)
    return out


def functions(cfg: Config, files: list[str], lane: str = "backend") -> list[Function]:
    """Fonctions, méthodes et closures des fichiers (relatifs au dossier de la voie)."""
    if not files:
        return []
    if lane == "frontend":
        return _front_functions(cfg, files)
    return _radon(cfg, files, cfg.lane_dir(lane))


def base_functions(
    cfg: Config, files: list[str], lane: str, base: str
) -> list[Function]:
    """Les fonctions des mêmes fichiers, tels qu'ils étaient au commit `base`.

    Un fichier absent de `base` (créé depuis) n'y contribue rien : toutes ses
    fonctions seront donc vues comme nouvelles.
    """
    if not files:
        return []
    if lane == "frontend":
        return _front_functions(cfg, files, ref=base)
    # Backend : radon lit des fichiers sur disque. On recrée l'arborescence de la
    # base dans un dossier temporaire, les chemins rapportés restent les mêmes.
    prefix = cfg.lane(lane).dir + "/"
    with tempdir(cfg) as tmp:
        kept = []
        for f in files:
            show = run(["git", "show", f"{base}:{prefix}{f}"], cfg.root, 60)
            if show.returncode != 0:
                continue
            dest = Path(tmp) / f
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(show.stdout)
            kept.append(f)
        return _radon(cfg, kept, Path(tmp), strict=False) if kept else []


def touched(funcs: list[Function], added: dict[str, set[int]]) -> list[Function]:
    """Fonctions qui contiennent au moins une ligne ajoutée (imputée à la plus interne)."""
    hit: set[Function] = set()
    for path, lines in added.items():
        candidates = [f for f in funcs if f.path == path]
        for n in lines:
            around = [f for f in candidates if f.start <= n <= f.end]
            if around:
                hit.add(min(around, key=lambda f: f.end - f.start))
    return sorted(hit, key=lambda f: (-f.complexity, f.path, f.start))


def match_baseline(
    funcs: list[Function],
    base_funcs: list[Function],
    lmaps: dict[str, dict[int, int]],
) -> list[tuple[Function, int | None]]:
    """Chaque fonction touchée, appariée à sa complexité au commit de base.

    `None` = fonction NOUVELLE : aucune correspondance dans la base, donc tenue au
    seuil. C'est le cas d'un fichier neuf, d'un en-tête réécrit (sa ligne de départ
    est une ligne ajoutée) et d'un renommage.

    L'appariement passe par la LIGNE de départ projetée, pas par le nom : ESLint
    appelle la moitié des fonctions frontend `Arrow function`, le nom seul
    n'apparierait rien. Le nom sert de garde contre une autre fonction qui aurait
    pris exactement la place de l'ancienne.

    L'ordre d'entrée est conservé — `gate_cx` s'appuie sur le tri de `touched()`.
    """
    by_key = {(g.path, g.start, g.name): g.complexity for g in base_funcs}
    out: list[tuple[Function, int | None]] = []
    for f in funcs:
        base_start = lmaps.get(f.path, {}).get(f.start)
        out.append(
            (f, by_key.get((f.path, base_start, f.name)) if base_start else None)
        )
    return out


def with_baseline(
    cfg: Config, files: list[str], lane: str, base: str
) -> list[tuple[Function, int | None]]:
    """Les fonctions touchées du périmètre, chacune avec sa complexité à la base.

    Compose la mesure des deux versions et la projection des lignes. C'est l'unique
    point d'entrée des gates : `None` en seconde position = fonction nouvelle.
    """
    added = {f: lg for f, lg in added_lines(cfg, base, lane).items() if f in files}
    funcs = touched(functions(cfg, files, lane), added)
    if not funcs:
        return []
    return match_baseline(
        funcs,
        base_functions(cfg, files, lane, base),
        parse_line_map(diff_text(cfg, base, lane), (cfg.lane(lane).dir,)),
    )


# ────────────────────────────────────────────────────────────────────────────
# Couverture et risque au delta
# ────────────────────────────────────────────────────────────────────────────


def crap_score(complexity: int, coverage: float) -> float:
    """CRAP = complexité² × (1 − couverture)³ + complexité ; couverture dans [0, 1]."""
    return complexity**2 * (1 - coverage) ** 3 + complexity


def function_coverage(f: Function, hits: dict[int, int] | None) -> float | None:
    """Part des lignes EXÉCUTABLES de la fonction couvertes par les tests, dans [0, 1].

    `hits` = {ligne exécutable: nombre d'exécutions} du fichier : lcov côté front,
    coverage.py côté back. Les lignes vides, commentaires et docstrings n'y
    figurent pas, donc ne comptent pas. Fichier absent = aucun test ne l'importe :
    0 %. None si la fonction n'a aucune ligne exécutable (rien à mesurer).
    """
    if hits is None:
        return 0.0
    exe = [n for n in range(f.start, f.end + 1) if n in hits]
    return sum(1 for n in exe if hits[n] > 0) / len(exe) if exe else None


def added_line_coverage(
    f: Function, added: set[int], hits: dict[int, int] | None
) -> float | None:
    """Part des lignes AJOUTÉES et exécutables de `f` qui sont couvertes, dans [0, 1].

    Remplace le CRAP sur une fonction EXISTANTE non aggravée : on ne mesure que ce
    que le changement a écrit. La couverture héritée du reste de la fonction ne
    rachète pas une ligne neuve non testée.

    Même sémantique que `function_coverage` : `hits=None` (aucun test n'importe le
    fichier) → 0.0 ; aucune ligne ajoutée exécutable → None (rien à mesurer).
    """
    if hits is None:
        return 0.0
    exe = [n for n in added if f.start <= n <= f.end and n in hits]
    return sum(1 for n in exe if hits[n] > 0) / len(exe) if exe else None


def delta_risk(
    f: Function,
    base_complexity: int | None,
    added: set[int],
    hits: dict[int, int] | None,
    seuil_crap: float,
    seuil_cov: float,
) -> str | None:
    """Le risque porté par UNE fonction touchée : la raison du refus, ou None.

    Deux régimes, parce qu'une seule mesure ne peut pas servir les deux cas :

    - fonction NOUVELLE → CRAP classique. Le code neuf doit être simple ou testé,
      et il n'a aucune dette à invoquer.
    - fonction EXISTANTE → la couverture de ses LIGNES AJOUTÉES. Son CRAP est
      dominé par une complexité qu'elle avait déjà : une fonction à 49 reste à 49
      de CRAP même testée à 100 %, donc le seuil de 30 y est inatteignable et
      refuser sur ce motif revient à interdire d'y toucher. On exige donc ce qui
      dépend réellement du changement : que les lignes écrites soient testées.

    `gate_cx` a déjà refusé une fonction existante devenue plus complexe ; ici on
    ne juge que la qualité de ce qui a été écrit.
    """
    if base_complexity is None:
        cov = function_coverage(f, hits)
        if cov is None:
            return None
        score = crap_score(f.complexity, cov)
        return (
            None
            if score <= seuil_crap
            else f"crap {score:.0f} > {seuil_crap:.0f} "
            f"(nouvelle, complexité {f.complexity}, couverture {cov:.0%})"
        )
    cov_added = added_line_coverage(f, added, hits)
    if cov_added is None:
        return None
    return (
        None
        if cov_added * 100 >= seuil_cov
        else f"lignes ajoutées couvertes à {cov_added:.0%} < {seuil_cov:.0f}% "
        f"(existante, complexité {f.complexity} gelée)"
    )


def read_coverage_json(path: Path, lane_dir: Path, root: Path) -> dict[str, dict[int, int]]:
    """Rapport `coverage json` (coverage.py) → {fichier relatif à la voie: {ligne: hits}}.

    Lignes exécutables = exécutées ∪ manquantes, même forme que le lcov du front.
    Les chemins du rapport sont relatifs au dossier d'où les tests ont tourné (la
    voie), parfois à la racine, parfois absolus : les trois sont ramenés à la voie.
    """
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise GateError(f"rapport de couverture illisible ({path}) : {e}") from None
    prefixes = (str(lane_dir.resolve()) + "/", lane_dir.resolve().relative_to(root.resolve()).as_posix() + "/")
    out = {}
    for p, meta in data.get("files", {}).items():
        for prefix in prefixes:
            p = p.removeprefix(prefix)
        out[p] = {
            **{n: 0 for n in meta.get("missing_lines", [])},
            **{n: 1 for n in meta.get("executed_lines", [])},
        }
    return out


def read_lcov(path: Path, front: Path) -> dict[str, dict[int, int]]:
    """Rapport lcov (vitest, jest, c8…) → {fichier relatif à la voie: {ligne: hits}}."""
    try:
        text = path.read_text()
    except OSError as e:
        raise GateError(f"rapport de couverture illisible ({path}) : {e}") from None
    out: dict[str, dict[int, int]] = {}
    sf = None
    root = str(front.resolve()) + "/"
    for line in text.splitlines():
        if line.startswith("SF:"):
            sf = str((front / line[3:].strip()).resolve()).removeprefix(root)
            out[sf] = {}
        elif line.startswith("DA:") and sf:
            n, hits = line[3:].split(",")[:2]
            out[sf][int(n)] = int(hits)
        elif line.startswith("end_of_record"):
            sf = None
    return out


if __name__ == "__main__":  # diagnostic : affiche la configuration résolue
    cfg = load()
    print(f"racine : {cfg.root}")
    for lane in cfg.lanes.values():
        print(f"{lane.name} : {lane.src_root} tests={','.join(lane.tests)}")
    sys.exit(0)
