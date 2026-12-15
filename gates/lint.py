#!/usr/bin/env python3
"""lint.py — contrôle APRÈS écriture : hook `PostToolUse` de Claude Code, sur le
SEUL fichier que l'agent vient d'écrire.

  - fichier Python du backend     : ruff, puis basedpyright ;
  - fichier TypeScript du frontend : eslint. Pas `tsc` : il vérifie tout le
    projet et prend trop longtemps pour chaque écriture ; il tourne en fin de
    tour, dans la tâche `gates:frontend` du projet.
  - tout autre fichier (hors des voies, autre extension, supprimé) : rien.

Les commandes viennent de la configuration (AGENTIK_RUFF_CMD,
AGENTIK_BASEDPYRIGHT_CMD, AGENTIK_ESLINT_CMD, défauts dans config.TOOLS) et se
lancent depuis le dossier de la voie : ce sont les outils et les règles du
projet. `--no-types` saute basedpyright (auteur de tests : un test rouge nomme
des symboles qui n'existent pas encore).

Protocole (https://code.claude.com/docs/en/hooks.md, vérifié le 2026-12-15) :
  entrée  : JSON sur stdin — `cwd`, `tool_name`, `tool_input.file_path` (absolu) ;
  sortie  : rien si tout est propre. Sinon `{"decision": "block", "reason": …}`
            sur stdout, code 0 : Claude Code joint la raison au résultat de
            l'outil. `PostToolUse` ne peut RIEN empêcher, l'écriture a déjà eu
            lieu : « block » ici veut dire « l'agent lit le message et corrige ».
  Un outil absent ou une configuration illisible sont signalés de la même façon :
  un contrôle qui n'a pas tourné n'est pas un contrôle passé.

La racine du projet est celle du dépôt git qui contient le fichier (voir guard.py).

Essai à la main :
  echo '{"cwd":"'$PWD'","tool_name":"Write","tool_input":{"file_path":"'$PWD'/backend/src/x.py"}}' \\
    | python3 lint.py ; echo $?
"""

import json
import sys
from pathlib import Path

from common import run
from config import Config, GateError, git_root, load, nearest_dir

TIMEOUT = 120  # s par outil
TAIL = 3000  # caractères de sortie rendus à l'agent, par outil
CHECKS = {"backend": ("ruff", "basedpyright"), "frontend": ("eslint",)}
TYPE_CHECKERS = ("basedpyright",)


def lane_of(cfg: Config, file: Path) -> str | None:
    """La voie dont `file` est un fichier de code, sinon None."""
    for name, lane in cfg.lanes.items():
        if file.suffix in lane.exts and file.is_relative_to(cfg.root / lane.dir):
            return name
    return None


def check(ev: dict, types: bool = True) -> str:
    """Les messages des outils en échec sur le fichier écrit ; vide si tout passe."""
    path = (ev.get("tool_input") or {}).get("file_path")
    if ev.get("tool_name") not in ("Write", "Edit") or not path:
        return ""
    file = Path(path)
    file = (file if file.is_absolute() else Path(ev.get("cwd") or ".") / file).resolve()
    if not file.is_file():
        return ""
    cfg = load(git_root(nearest_dir(file)) or ev.get("cwd"))
    lane = lane_of(cfg, file)
    if not lane:
        return ""
    out = []
    for tool in CHECKS[lane]:
        if tool in TYPE_CHECKERS and not types:
            continue
        try:
            r = run(cfg.tool(tool, lane, file=str(file)), cfg.lane_dir(lane), TIMEOUT)
        except GateError as e:
            out.append(f"[{tool}] n'a pas pu tourner : {e}")
            continue
        if r.returncode != 0:
            out.append(f"[{tool}] {file.relative_to(cfg.root)}\n{(r.stdout + r.stderr).strip()[-TAIL:]}")
    return "\n\n".join(out)


def main(argv: list[str]) -> int:
    if argv[1:] not in ([], ["--no-types"]):
        print("usage : lint.py [--no-types] < événement PostToolUse (JSON)", file=sys.stderr)
        return 2
    try:
        ev = json.loads(sys.stdin.read())
        if not isinstance(ev, dict):
            raise ValueError("un objet JSON est attendu")
        text = check(ev, types="--no-types" not in argv)
    except Exception as e:  # noqa: BLE001 — un plantage serait muet pour l'agent
        text = f"le contrôle après écriture n'a pas pu tourner : {type(e).__name__}: {e}"
    if text:
        print(json.dumps({
            "decision": "block",
            "reason": f"Contrôle après écriture — corrige la cause avant de continuer :\n{text}",
        }))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
