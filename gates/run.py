#!/usr/bin/env python3
"""run.py — lanceur de FIN DE TOUR : toutes les gates applicables, en parallèle,
puis la tâche facultative du projet.

  1. Les gates d'agentik applicables à la voie tournent EN PARALLÈLE, chacune
     dans son processus :
       gate_gm (tests gelés, mode strict) · gate_noqa · gate_dup · gate_cx <voie>
       gate_css (frontend) · gate_risk <voie>
     Les tests ne tournent qu'UNE fois par côté : gate_risk lance la suite et
     tire du même rapport la suite verte, la couverture du diff et le CRAP.
     Avec `--author` (fin de tour de l'auteur de tests) le plan se réduit à
     gate_red (tests collectés et rouges) · gate_noqa, sans tâche du projet :
     la suite n'a pas à être verte avant l'implémentation.
  2. Puis le point d'extension du projet : `mise run gates:backend` /
     `mise run gates:frontend` (lint, types, build, règles maison…).
       - tâche absente               → on continue ;
       - présente, en échec ou plantée → on bloque, avec sa sortie.
     Elle ne tourne que si les gates d'agentik sont vertes (du moins cher au
     plus cher) ; `--always-project` la lance quand même.

Toutes les gates tournent même après un KO : l'agent reçoit la liste complète.
Une gate qui n'a pas pu tourner (code 2), qui plante ou dépasse son délai compte
comme un échec.

Usage :
  python3 run.py [--base <commit>] [--freeze <commit>] [--lenient-tests]
                 [--always-project] [--author] backend|frontend|all
                                                                (depuis le projet)
  exit 0 = tout est vert, 1 = au moins une gate bloque
  (`--strict-tests` est accepté et sans effet : le mode strict est le défaut.)

Mode hook (`--hook`) : pour un hook `Stop` / `SubagentStop` de Claude Code. Lit
l'événement JSON sur stdin (`cwd`, `session_id`, `agent_id`) et, pour bloquer,
écrit `{"decision": "block", "reason": …}` sur stdout en sortant en 0 — pas le
code 2 : sur ces événements Claude Code prend un code 2 dont le message contient
« No such file » pour un script manquant et ne bloque pas, or la sortie d'une
gate peut contenir ces mots.

  Racine : le dépôt où l'agent a écrit (noté par guard.py), sinon celui de
  `cwd`. Un sous-agent garde le `cwd` de la session alors qu'il travaille dans
  le worktree de la tâche : mesurer `cwd` rendrait un verdict vert sur un arbre
  que personne n'a touché.

  Limite de boucle : après AGENTIK_MAX_BLOCKS refus consécutifs (défaut 3) du
  même agent, le hook le laisse s'arrêter, que les gates soient rouges ou
  qu'elles n'aient pas pu tourner : un agent qui ne peut pas corriger (outil
  absent, test faux, décision manquante) tournerait sinon sans fin. Le verdict
  RESTE rouge pour qui relance `run.py` ; c'est à l'orchestrateur de chercher
  la cause avant de relancer autrement.

  Délai : Claude Code coupe un hook de commande après 600 s par défaut, SANS
  rendre de décision. La déclaration du hook doit donc porter un `timeout`
  supérieur à la durée des gates.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from common import resolve_base, resolve_freeze
from config import Config, GateError, load, state_file

HERE = Path(__file__).resolve().parent
GATE_TIMEOUT = 2400  # s ; au-delà une gate est tenue pour plantée


class Result(NamedTuple):
    name: str
    code: int  # 0 OK · 1 KO · 2 n'a pas pu tourner · autre = plantage
    output: str
    seconds: float

    @property
    def status(self) -> str:
        return {0: "OK", 1: "KO", 2: "ERREUR"}.get(self.code, "PLANTAGE")


def plan(
    cfg: Config, lanes: list[str], base: str, freeze: str, lenient: bool = False, author: bool = False
) -> list[tuple[str, list[str]]]:
    """(nom, arguments) des gates d'agentik à lancer pour ces voies."""
    if author:
        return [
            ("tests rouges", ["gate_red.py", "--freeze", freeze]),
            ("désactivations", ["gate_noqa.py", "--base", base]),
        ]
    gm = ["gate_gm.py", "--freeze", freeze] + (["--lenient"] if lenient else [])
    jobs = [
        ("tests gelés", gm),
        ("désactivations", ["gate_noqa.py", "--base", base]),
        ("duplication", ["gate_dup.py", "--base", base]),
    ]
    for lane in lanes:
        jobs.append((f"complexité {lane}", ["gate_cx.py", "--base", base, lane]))
        if lane == "frontend" and cfg.get("CSS_TOKEN_FILES"):
            jobs.append(("css", ["gate_css.py", "--base", base]))
        jobs.append((f"tests+couverture+risque {lane}", ["gate_risk.py", "--base", base, lane]))
    return jobs


def run_gate(cfg: Config, name: str, args: list[str]) -> Result:
    start = time.monotonic()
    try:
        r = subprocess.run(
            [sys.executable, str(HERE / args[0]), *args[1:]],
            capture_output=True,
            text=True,
            cwd=cfg.root,
            timeout=GATE_TIMEOUT,
            env={**os.environ, "AGENTIK_ROOT": str(cfg.root)},
        )
        code, out = r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        code, out = 3, f"délai dépassé ({GATE_TIMEOUT} s)"
    return Result(name, code, out, time.monotonic() - start)


def project_task(cfg: Config, lane: str) -> Result | None:
    """`mise run gates:<voie>`. None si la tâche n'existe pas (ou si mise est absent)."""
    task = f"gates:{lane}"
    mise = shutil.which("mise")
    if not mise or not any((cfg.root / f).exists() for f in ("mise.toml", ".mise.toml", "mise", ".mise", ".config/mise")):
        return None
    start = time.monotonic()
    try:
        ls = subprocess.run(
            [mise, "tasks", "ls", "--json"], capture_output=True, text=True, cwd=cfg.root, timeout=120
        )
        if ls.returncode != 0:
            return Result(task, 3, "impossible de lister les tâches mise :\n" + (ls.stderr or ls.stdout).strip()[-800:], time.monotonic() - start)
        names = {t.get("name") for t in json.loads(ls.stdout)}
        if task not in names:
            return None
        r = subprocess.run(
            [mise, "run", task], capture_output=True, text=True, cwd=cfg.root, timeout=GATE_TIMEOUT
        )
        # tout code non nul bloque : en échec (1) comme plantée (autre)
        code = 0 if r.returncode == 0 else (1 if r.returncode == 1 else 3)
        return Result(f"mise run {task}", code, (r.stdout + r.stderr).strip()[-3000:], time.monotonic() - start)
    except subprocess.TimeoutExpired:
        return Result(f"mise run {task}", 3, f"délai dépassé ({GATE_TIMEOUT} s)", time.monotonic() - start)
    except (OSError, ValueError) as e:
        return Result(f"mise run {task}", 3, f"{type(e).__name__}: {e}", time.monotonic() - start)


def run_all(
    cfg: Config, lanes: list[str], base: str, freeze: str,
    lenient: bool = False, always_project: bool = False, author: bool = False,
) -> tuple[list[Result], list[str]]:
    jobs = plan(cfg, lanes, base, freeze, lenient, author)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        results = list(pool.map(lambda job: run_gate(cfg, *job), jobs))
    notes = []
    if author:
        notes.append("plan de l'auteur de tests : ni gates de code ni tâche du projet")
    elif always_project or all(r.code == 0 for r in results):
        for lane in lanes:
            r = project_task(cfg, lane)
            if r is None:
                notes.append(f"tâche du projet `mise run gates:{lane}` absente — ignorée")
            else:
                results.append(r)
    else:
        notes.append("tâche du projet non lancée : des gates d'agentik bloquent déjà")
    return results, notes


def report(results: list[Result], notes: list[str], wall: float, base: str, freeze: str) -> str:
    lines = [f"gates de fin de tour — base {base[:8]}, gel {freeze[:8]}"]
    for r in results:
        lines.append(f"[{r.status:<8}] {r.name} ({r.seconds:.1f} s)")
        body = r.output if r.code else r.output.splitlines()[0] if r.output else ""
        lines += ["    " + ln for ln in body.splitlines()]
    lines += [f"note : {n}" for n in notes]
    bad = [r for r in results if r.code]
    total = sum(r.seconds for r in results)
    lines.append(
        f"{'BLOQUÉ' if bad else 'VERT'} : {len(results) - len(bad)}/{len(results)} gate(s) verte(s)"
        f" en {wall:.1f} s (somme des durées : {total:.1f} s)"
    )
    return "\n".join(lines)


def hook_root(ev: dict) -> str | None:
    """Où mesurer : le dépôt où cet agent a écrit (noté par guard.py), sinon `cwd`."""
    noted = state_file(ev, "root")
    if noted.is_file() and Path(noted.read_text().strip()).is_dir():
        return noted.read_text().strip()
    return ev.get("cwd")


def hook_output(ev: dict, blocked: bool, text: str, limit: int = 3) -> str:
    """Sortie du hook Stop/SubagentStop : JSON `decision: block`, ou rien."""
    counter = state_file(ev, "blocks")
    if not blocked:
        counter.unlink(missing_ok=True)
        return ""
    try:
        n = int(counter.read_text()) + 1
    except (OSError, ValueError):
        n = 1
    if n > limit:
        counter.unlink(missing_ok=True)
        return json.dumps({"systemMessage": f"gates toujours rouges après {limit} refus : l'agent est laissé libre de s'arrêter.\n{text}"})
    counter.write_text(str(n))
    last = (
        " C'est le dernier refus : si tu ne peux pas corriger, arrête-toi et écris "
        "dans ton rapport quelles gates restent rouges et pourquoi."
        if n == limit
        else ""
    )
    return json.dumps({
        "decision": "block",
        "reason": f"{text}\n\nRefus {n}/{limit}. Corrige la cause de chaque gate en échec. "
        "Si la cause ne dépend pas de toi (outil absent, configuration, test gelé faux, "
        "décision manquante), ne tente pas de contournement : décris le blocage dans "
        f"ton rapport.{last}",
    })


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--base")
    p.add_argument("--freeze")
    p.add_argument("--lenient-tests", action="store_true", help="gate_gm --lenient (imports déplacés tolérés)")
    p.add_argument("--strict-tests", action="store_true", help="sans effet : c'est le défaut")
    p.add_argument("--author", action="store_true", help="plan de l'auteur de tests : gate_red + gate_noqa")
    p.add_argument("--always-project", action="store_true")
    p.add_argument("--hook", action="store_true", help="entrée/sortie d'un hook Stop de Claude Code")
    p.add_argument("lane", choices=("backend", "frontend", "all"))
    args = p.parse_args(argv)

    ev, limit = {}, 3
    try:
        if args.hook:
            ev = json.loads(sys.stdin.read() or "{}")
            if not isinstance(ev, dict):
                raise ValueError("événement de hook illisible : un objet JSON est attendu")
        cfg = load(hook_root(ev) if args.hook else None)
        limit = int(cfg.number("MAX_BLOCKS", 3))
        lanes = sorted(cfg.lanes) if args.lane == "all" else [args.lane]
        for lane in lanes:
            cfg.lane(lane)
        if not lanes:
            raise GateError("aucune voie configurée (AGENTIK_BACKEND_DIR / AGENTIK_FRONTEND_DIR)")
        base, freeze = resolve_base(cfg, args.base), resolve_freeze(cfg, args.freeze)
        start = time.monotonic()
        results, notes = run_all(cfg, lanes, base, freeze, args.lenient_tests, args.always_project, args.author)
        text = f"arbre mesuré : {cfg.root}\n" + report(results, notes, time.monotonic() - start, base, freeze)
        blocked = any(r.code for r in results)
    except (GateError, ValueError) as e:
        text, blocked = f"BLOQUÉ : le lanceur n'a pas pu tourner : {e}", True
    if args.hook:
        out = hook_output(ev if isinstance(ev, dict) else {}, blocked, text, limit)
        if out:
            print(out)
        return 0
    print(text)
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
