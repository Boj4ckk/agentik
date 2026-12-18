#!/usr/bin/env python3
"""gate_lock.py — FICHIERS PROTÉGÉS : un agent a-t-il modifié, depuis le gel, un
fichier de verrou ou la configuration du projet ?

Le garde (guard.py) refuse déjà d'ÉCRIRE la configuration par les outils
d'écriture. Il ne voit pas l'effet de bord d'une commande : `uv run` réécrit un
`uv.lock` périmé, `npm install` un `package-lock.json`, un `sed -i` passe sous
lui. Le fichier se retrouve modifié sans que personne l'ait demandé, et part
dans le commit de l'orchestrateur.

  - périmètre : tout fichier ajouté, modifié ou supprimé depuis le commit du gel
                (`--freeze`, sinon AGENTIK_FREEZE, sinon HEAD), fichiers non
                suivis compris ; les fichiers ignorés par git ne sont pas vus.
  - verrous   : `lock_files` d'agentik.toml (AGENTIK_LOCK_FILES), qui REMPLACE la
                liste par défaut (LOCK_FILES ci-dessous). Une entrée sans `/` est
                un nom de fichier, où qu'il soit ; avec `/`, un motif glob relatif
                à la racine.
  - config    : `agentik.toml`, `mise.toml`, `.mise.toml`, `architecture.json` et
                le fichier nommé par `architecture` — les mêmes que le garde.

Seul l'orchestrateur (ou un humain) change une dépendance ou la configuration.
Cette gate est donc dans le plan des AGENTS (`run.py --hook`), pas dans celui de
`run.py` lancé à la main, sauf `--locks` : l'arbre que l'orchestrateur mesure
contient aussi ses propres modifications, légitimes.

Usage :
  python3 gate_lock.py [--freeze <commit>]                  (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import argparse
import sys

from common import git, main_guarded, resolve_freeze
from config import LOCK_FILES, PROTECTED_FILES, Config, GateError, glob_re, load


def changed(cfg: Config, freeze: str) -> dict[str, str]:
    """{chemin relatif à la racine: « modifié » | « créé » | « supprimé »} depuis le gel."""
    words = {"A": "créé", "D": "supprimé"}
    out = {}
    for line in filter(None, git(cfg, "diff", "--name-status", "--no-renames", freeze).splitlines()):
        code, _, path = line.partition("\t")
        out[path] = words.get(code[:1], "modifié")
    untracked = git(cfg, "ls-files", "--others", "--exclude-standard", "-z")
    out.update({f: "créé" for f in filter(None, untracked.split("\0"))})
    return out


def kind(cfg: Config, path: str) -> str | None:
    """« verrou de dépendances », « configuration du projet », ou None."""
    name = path.rsplit("/", 1)[-1]
    for entry in cfg.list("LOCK_FILES") or LOCK_FILES:
        if (glob_re(entry).match(path) if "/" in entry else name == entry):
            return "verrou de dépendances"
    if name in PROTECTED_FILES:
        return "configuration du projet"
    try:
        architecture = cfg.architecture_path().resolve()
    except GateError:
        return None
    return "configuration du projet" if (cfg.root / path).resolve() == architecture else None


def undo(path: str, state: str, freeze: str) -> str:
    return f"rm {path}" if state == "créé" else f"git checkout {freeze[:8]} -- {path}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    p.add_argument("--freeze", help="commit du gel (défaut : AGENTIK_FREEZE, sinon HEAD)")
    args = p.parse_args(argv)
    cfg = load()
    freeze = resolve_freeze(cfg, args.freeze)
    found = [(path, state, k) for path, state in sorted(changed(cfg, freeze).items()) if (k := kind(cfg, path))]
    if not found:
        print(f"OK   aucun verrou ni fichier de configuration modifié depuis le gel {freeze[:8]}")
        return 0
    print(
        f"KO   {len(found)} fichier(s) protégé(s) modifié(s) depuis le gel {freeze[:8]} — "
        "seul l'orchestrateur change une dépendance ou la configuration :"
    )
    for path, state, k in found:
        print(f"     {path} ({k}, {state})")
    print("     Ce que tu fais :")
    print("     - restaure-le : " + " ; ".join(f"`{undo(path, state, freeze)}`" for path, state, _ in found))
    print(
        "     - un verrou change quand une commande resynchronise l'environnement (`uv run`, "
        "`uv sync`, `uv add`, `npm install`…) : sers-toi de l'environnement déjà installé "
        "(`.venv/bin/<outil>`, `uv run --no-sync`, `node_modules/.bin/<outil>`)"
    )
    print(
        "     - si une dépendance ou la configuration doit vraiment changer, ne le fais pas "
        "toi-même : arrête-toi et demande-le à l'orchestrateur dans ton rapport."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main_guarded(main))
