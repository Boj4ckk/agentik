#!/usr/bin/env python3
"""run.py — lanceur de FIN DE TOUR : toutes les gates applicables et la tâche
facultative du projet, en parallèle, dans UN rapport.

  1. Les gates d'agentik applicables à la voie, chacune dans son processus :
       gate_gm (tests gelés, mode strict) · gate_noqa · gate_dup · gate_cx <voie>
       gate_css (frontend) · gate_risk <voie>
     Les tests ne tournent qu'UNE fois par côté : gate_risk lance la suite et
     tire du même rapport la suite verte, la couverture du diff et le CRAP.
     Avec `--author` (fin de tour de l'auteur de tests) le plan se réduit à
     gate_red (tests collectés et rouges) · gate_noqa, sans tâche du projet :
     la suite n'a pas à être verte avant l'implémentation.
     Dans le plan d'un AGENT (`--hook`) s'ajoute gate_lock : aucun verrou ni
     fichier de configuration modifié depuis le gel, même par une commande. À la
     main elle n'y est pas (l'orchestrateur a le droit de les modifier, et
     l'arbre qu'il mesure contient ses propres changements), sauf `--locks` ;
     `--no-locks` la retire d'un hook.
  2. Le point d'extension du projet : `mise run gates:backend` /
     `mise run gates:frontend` (lint, types, build, règles maison…).
       - tâche absente               → on continue ;
       - présente, en échec ou plantée → on bloque, avec sa sortie.
     Elle tourne TOUJOURS, en même temps que les gates d'agentik : attendre
     qu'elles soient vertes faisait corriger l'agent en deux temps, et laissait
     l'orchestrateur sans savoir si lint et types passaient. La durée totale
     reste celle du contrôle le plus long. (`--always-project` est accepté et
     sans effet : c'est le comportement.)

Tout tourne même après un KO : l'agent reçoit la liste complète.
Une gate qui n'a pas pu tourner (code 2), qui plante ou dépasse son délai compte
comme un échec.

Usage :
  python3 run.py [--base <commit>] [--freeze <commit>] [--lenient-tests]
                 [--author] [--cache] [--locks] backend|frontend|all
                                                                (depuis le projet)
  exit 0 = tout est vert, 1 = au moins une gate bloque
  (`--strict-tests` est accepté et sans effet : le mode strict est le défaut.)

  python3 run.py --describe [--author] backend|frontend|all
  imprime les contrôles d'un agent avec les seuils du projet (describe.py) :
  le bloc que l'orchestrateur colle dans le message de l'agent qu'il lance.

Mode hook (`--hook`) : lit l'événement JSON sur stdin (`hook_event_name`, `cwd`,
`session_id`, `agent_id`) et répond dans le protocole de l'événement
(https://code.claude.com/docs/en/hooks.md, vérifié le 2026-12-15). Le même plan
est branché sur DEUX hooks de chaque agent :

  `PreToolUse` filtré sur `SubagentHandback` — AVANT la remise du rapport. Un
    sous-agent en arrière-plan rend son rapport par cet appel d'outil puis
    s'arrête : un refus à l'arrêt arriverait après le rapport. Rouge : code 2 et
    message sur stderr, le rapport est retenu et l'agent lit le message. Vert :
    code 0, aucune sortie.
  `Stop` / `SubagentStop` — pour l'agent qui s'arrête sans avoir remis de
    rapport, ou qui tourne au premier plan. Rouge : `{"decision": "block",
    "reason": …}` sur stdout, code 0 — pas le code 2 : sur ces événements Claude
    Code prend un code 2 dont le message contient « No such file » pour un
    script manquant et ne bloque pas, or la sortie d'une gate peut contenir ces
    mots. Vert : aucune sortie.

  Racine : le dépôt où l'agent a écrit, noté par guard.py à chaque écriture
  acceptée. Un sous-agent garde le `cwd` de la session alors qu'il travaille
  dans le worktree de la tâche : mesurer `cwd` jugerait un arbre qui n'est pas
  le sien. Un sous-agent sans racine notée n'a donc rien écrit par ses outils
  d'écriture (il s'arrête tôt pour poser une question, signaler un blocage) :
  le hook ne mesure rien et laisse passer, sans compter de refus. Le repli sur
  `cwd` ne vaut que pour la session principale (événement sans `agent_id`), où
  `cwd` est bien le dossier de travail.
  Angle mort assumé : un sous-agent qui n'écrirait QUE par des commandes shell
  n'a pas de racine notée et n'est pas jugé ici. Le garde ne suit pas ce que
  fait une commande ; c'est l'orchestrateur qui relance `run.py` lui-même.

  Limite de boucle : UN compteur par agent (session + agent), commun aux deux
  hooks. Après AGENTIK_MAX_BLOCKS refus consécutifs (défaut 3), le hook laisse
  passer, que les gates soient rouges ou qu'elles n'aient pas pu tourner : un
  agent qui ne peut pas corriger (outil absent, test faux, décision manquante)
  tournerait sinon sans fin. Le verdict RESTE rouge pour qui relance `run.py` ;
  c'est à l'orchestrateur de chercher la cause avant de relancer autrement.
    - Aucun message ne peut accompagner un rapport qu'on laisse passer : le
      contexte ajouté par un hook `PreToolUse` arrive avec le résultat de
      l'outil, et l'agent est clos dès cet appel. C'est donc le DERNIER refus
      qui demande à l'agent d'écrire dans son rapport ce qui reste rouge.
    - Claude Code lui-même ne redemande son rapport à un sous-agent que trois
      fois ; si le hook refuse encore, l'agent finit SANS rapport. Devant
      `SubagentHandback` la limite est donc min(AGENTIK_MAX_BLOCKS, 3).
    - Une fois la limite levée, elle le reste tant que l'arbre ne change pas :
      l'arrêt qui suit la remise du rapport ne relance rien et ne refuse pas.
      Si l'agent reprend et modifie l'arbre, un nouveau cycle de refus commence.

  Mémoire du vert (cache.py) : si l'état mesuré (commits, contenu de tout ce
  qui diffère de la base, configuration) est celui d'une exécution VERTE récente
  du même agent, du même plan et de la même racine, le hook répond vert sans
  rien lancer. Un rouge ou une erreur ne sont jamais mémorisés. Hors mode hook
  la mémoire est ignorée (l'orchestrateur mesure pour de bon), sauf `--cache` ;
  `--no-cache` la coupe en mode hook.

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

import cache
import describe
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
    cfg: Config, lanes: list[str], base: str, freeze: str,
    lenient: bool = False, author: bool = False, locks: bool = False,
) -> list[tuple[str, list[str]]]:
    """(nom, arguments) des gates d'agentik à lancer pour ces voies."""
    protected = [("fichiers protégés", ["gate_lock.py", "--freeze", freeze])] if locks else []
    if author:
        return [
            ("tests rouges", ["gate_red.py", "--freeze", freeze]),
            ("désactivations", ["gate_noqa.py", "--base", base]),
            *protected,
        ]
    gm = ["gate_gm.py", "--freeze", freeze] + (["--lenient"] if lenient else [])
    jobs = [
        ("tests gelés", gm),
        ("désactivations", ["gate_noqa.py", "--base", base]),
        ("duplication", ["gate_dup.py", "--base", base]),
        *protected,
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
    lenient: bool = False, author: bool = False, locks: bool = False,
) -> tuple[list[Result], list[str]]:
    """Les gates d'agentik ET la tâche du projet de chaque voie, toutes en même
    temps : le rapport est complet en une passe, quel que soit ce qui bloque."""
    jobs = plan(cfg, lanes, base, freeze, lenient, author, locks)
    tasks = [] if author else lanes
    with ThreadPoolExecutor(max_workers=len(jobs) + len(tasks)) as pool:
        gates = [pool.submit(run_gate, cfg, *job) for job in jobs]
        projects = [pool.submit(project_task, cfg, lane) for lane in tasks]
    results = [f.result() for f in gates]
    notes = []
    if author:
        notes.append("plan de l'auteur de tests : ni gates de code ni tâche du projet")
    for lane, f in zip(tasks, projects):
        if (r := f.result()) is None:
            notes.append(f"tâche du projet `mise run gates:{lane}` absente — ignorée")
        else:
            results.append(r)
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


def noted_root(ev: dict) -> str | None:
    """Le dépôt où cet agent a écrit, noté par guard.py ; None s'il n'a rien écrit."""
    noted = state_file(ev, "root")
    if noted.is_file() and Path(noted.read_text().strip()).is_dir():
        return noted.read_text().strip()
    return None


def _blocks(ev: dict) -> dict:
    """État du compteur de refus : {"n": refus consécutifs, "released": limite
    levée, "fp": empreinte de l'arbre au moment où elle l'a été}."""
    try:
        data = json.loads(state_file(ev, "blocks").read_text())
    except (OSError, ValueError):
        return {"n": 0}
    if isinstance(data, int):  # ancien format : le nombre seul
        return {"n": data}
    return data if isinstance(data, dict) and isinstance(data.get("n"), int) else {"n": 0}


def still_released(ev: dict, fp: str | None) -> bool:
    """La limite a été levée pour cet agent et l'arbre n'a pas changé depuis :
    quel que soit le verdict le hook laisserait passer, inutile de mesurer."""
    st = _blocks(ev)
    return bool(fp and st.get("released") and st.get("fp") == fp)


def hook_decision(ev: dict, blocked: bool, fp: str | None, limit: int) -> tuple[str, int]:
    """("pass" | "refuse" | "release", numéro du refus). Compteur commun aux deux
    hooks d'un agent : même fichier d'état, quel que soit l'événement."""
    counter = state_file(ev, "blocks")
    if not blocked:
        counter.unlink(missing_ok=True)
        return "pass", 0
    st = _blocks(ev)
    if st.get("released"):
        if st.get("fp") == fp:  # rien n'a changé depuis la levée (ou indéterminable)
            return "release", st["n"]
        st = {"n": 0}  # l'agent a repris et modifié l'arbre : nouveau cycle
    n = st["n"] + 1
    if n > limit:
        counter.write_text(json.dumps({"n": n, "released": True, "fp": fp}))
        return "release", n
    counter.write_text(json.dumps({"n": n}))
    return "refuse", n


ADVICE = (
    "Corrige la cause de chaque gate en échec. Si la cause ne dépend pas de toi (outil "
    "absent, configuration, test gelé faux, décision manquante), ne tente pas de "
    "contournement : décris le blocage dans ton rapport."
)


def hook_reply(ev: dict, blocked: bool, text: str, limit: int = 3, fp: str | None = None) -> tuple[int, str, str]:
    """(code de sortie, stdout, stderr) dans le protocole de l'événement reçu."""
    pre = ev.get("hook_event_name") == "PreToolUse"
    if pre:
        limit = min(limit, describe.HANDBACK_MAX)
    verdict, n = hook_decision(ev, blocked, fp, limit)
    if verdict == "pass":
        return 0, "", ""
    if verdict == "release":
        # visible de l'utilisateur seulement : rien ne peut plus atteindre l'agent
        what = "son rapport est transmis" if pre else "l'agent est laissé libre de s'arrêter"
        return 0, json.dumps({"systemMessage": f"gates toujours rouges après {limit} refus : {what}.\n{text}"}), ""
    if pre:
        last = (
            " C'est la dernière retenue : ton prochain rapport sera transmis tel quel. Si tu "
            "ne peux pas corriger, écris-y quelles gates restent rouges et pourquoi."
            if n == limit
            else ""
        )
        return 2, "", (
            f"Rapport retenu : les gates de fin de tour ne sont pas vertes.\n{text}\n\n"
            f"Refus {n}/{limit}. {ADVICE} Puis rends ton rapport à nouveau.{last}\n"
        )
    last = (
        " C'est le dernier refus : si tu ne peux pas corriger, arrête-toi et écris "
        "dans ton rapport quelles gates restent rouges et pourquoi."
        if n == limit
        else ""
    )
    return 0, json.dumps({"decision": "block", "reason": f"{text}\n\nRefus {n}/{limit}. {ADVICE}{last}"}), ""


def measure(args: argparse.Namespace, ev: dict, cfg: Config) -> tuple[bool, str, str | None]:
    """(bloqué, texte, empreinte de l'arbre)."""
    lanes = sorted(cfg.lanes) if args.lane == "all" else [args.lane]
    for lane in lanes:
        cfg.lane(lane)
    if not lanes:
        raise GateError("aucune voie configurée (`[backend] dir` / `[frontend] dir` dans agentik.toml)")
    if args.describe:
        return False, describe.text(cfg, lanes, args.author), None
    base, freeze = resolve_base(cfg, args.base), resolve_freeze(cfg, args.freeze)
    locks = args.hook if args.locks is None else args.locks
    plan_key = f"{','.join(lanes)}|author={args.author}|lenient={args.lenient_tests}|locks={locks}"
    use_cache = args.hook if args.cache is None else args.cache
    fp = cache.fingerprint(cfg, plan_key, base, freeze)
    head = f"arbre mesuré : {cfg.root}\n"
    if use_cache and (at := cache.green_since(ev, cfg, plan_key, fp)):
        when = time.strftime("%H:%M:%S", time.localtime(at))
        return False, f"{head}VERT : état identique à l'exécution verte de {when}, gates non relancées", fp
    if args.hook and still_released(ev, fp):
        return True, f"{head}gates non relancées : arbre inchangé depuis la levée de la limite de refus", fp
    start = time.monotonic()
    results, notes = run_all(cfg, lanes, base, freeze, args.lenient_tests, args.author, locks)
    text = head + report(results, notes, time.monotonic() - start, base, freeze)
    blocked = any(r.code for r in results)
    after = cache.fingerprint(cfg, plan_key, base, freeze)
    if use_cache and not blocked and fp == after:
        cache.store_green(ev, cfg, plan_key, fp)
    return blocked, text, after


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--base")
    p.add_argument("--freeze")
    p.add_argument("--lenient-tests", action="store_true", help="gate_gm --lenient (imports déplacés tolérés)")
    p.add_argument("--strict-tests", action="store_true", help="sans effet : c'est le défaut")
    p.add_argument("--author", action="store_true", help="plan de l'auteur de tests : gate_red + gate_noqa")
    p.add_argument("--always-project", action="store_true",
                   help="sans effet : la tâche du projet tourne toujours")
    p.add_argument("--hook", action="store_true", help="entrée/sortie d'un hook de Claude Code (PreToolUse ou Stop)")
    p.add_argument("--cache", action=argparse.BooleanOptionalAction, default=None,
                   help="réutiliser un verdict VERT si rien n'a changé (défaut : en mode hook seulement)")
    p.add_argument("--locks", action=argparse.BooleanOptionalAction, default=None,
                   help="refuser un verrou ou un fichier de configuration modifié depuis le gel "
                   "(défaut : en mode hook seulement)")
    p.add_argument("--describe", action="store_true",
                   help="imprimer les contrôles d'un agent avec les seuils du projet, sans rien lancer")
    p.add_argument("lane", choices=("backend", "frontend", "all"))
    args = p.parse_args(argv)
    if args.describe and args.hook:
        p.error("--describe et --hook s'excluent")

    ev, limit, fp, root = {}, 3, None, None
    # en mode hook, un plantage laisserait passer sans rien mesurer ni compter
    errors = Exception if args.hook else (GateError, ValueError)
    try:
        if args.hook:
            ev = json.loads(sys.stdin.read() or "{}")
            if not isinstance(ev, dict):
                ev = {}
                raise ValueError("événement de hook illisible : un objet JSON est attendu")
            root = noted_root(ev)
            if root is None and ev.get("agent_id"):
                return 0  # sous-agent qui n'a rien écrit : rien à juger, aucun refus compté
        cfg = load((root or ev.get("cwd")) if args.hook else None)
        limit = int(cfg.number("MAX_BLOCKS", 3))
        blocked, text, fp = measure(args, ev, cfg)
    except errors as e:
        what = str(e) if isinstance(e, (GateError, ValueError)) else f"{type(e).__name__}: {e}"
        text, blocked = f"BLOQUÉ : le lanceur n'a pas pu tourner : {what}", True
    if args.hook:
        code, out, err = hook_reply(ev, blocked, text, limit, fp)
        if out:
            print(out)
        if err:
            sys.stderr.write(err)
        return code
    print(text)
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
