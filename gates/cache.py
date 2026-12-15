"""cache.py — empreinte de l'état mesuré par run.py, et mémoire du dernier VERT.

Deux hooks lancent le même plan coup sur coup (avant la remise du rapport, puis
à l'arrêt) : sans mémoire, les gates tourneraient deux fois sur un arbre que
personne n'a touché entre les deux.

L'EMPREINTE résume tout ce dont le verdict dépend et qui se lit vite :

  - la racine, le plan (voies, options), le commit de base, le commit du gel,
    HEAD ;
  - la sortie de `git status` (fichiers suivis modifiés, index compris, et
    fichiers non suivis non ignorés) et le CONTENU de chacun de ces fichiers :
    avec HEAD, c'est tout ce qui diffère de la base ;
  - la configuration effective (`agentik.toml` recouvert par les `AGENTIK_*`
    de l'environnement) et le contenu d'`agentik.toml` lui-même ;
  - le code des gates elles-mêmes.

Jamais de faux vert : dans le doute, pas d'empreinte (`None`), donc on relance.
C'est le cas si git échoue, si un chemin listé est un dossier (sous-module,
dépôt imbriqué), si un renommage apparaît malgré `--no-renames`, ou si le
contenu à lire dépasse MAX_BYTES.

Ce que l'empreinte ne voit PAS : les fichiers ignorés par git (dépendances
installées, `.env`) et ce qui vit hors du dépôt (outils du poste, services).
D'où MAX_AGE : un vert n'est réutilisé que peu de temps. Seul un verdict VERT
est mémorisé ; un rouge ou une erreur relance toujours les gates.

Clé de la mémoire : session + agent (config.state_file), puis racine + plan.
L'agent peut écrire dans ce dossier par une commande : c'est un garde-fou, pas
un bac à sable, et l'orchestrateur relance `run.py` sans cette mémoire.
"""

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from config import FILE, Config, state_file

HERE = Path(__file__).resolve().parent
MAX_BYTES = 32 * 1024 * 1024  # contenu lu au plus ; au-delà, pas d'empreinte
MAX_AGE = 900  # s : durée de vie d'un vert mémorisé


def _git(root: Path, *args: str) -> bytes | None:
    try:
        r = subprocess.run(
            ["git", "--no-optional-locks", *args], cwd=root, capture_output=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def _status_paths(status: bytes) -> list[bytes] | None:
    """Chemins d'un `git status --porcelain=v2 -z` ; None si une entrée est inconnue."""
    paths = []
    for entry in filter(None, status.split(b"\0")):
        kind = entry[:2]
        if kind == b"1 ":
            parts = entry.split(b" ", 8)
        elif kind == b"u ":
            parts = entry.split(b" ", 10)
        elif kind == b"? ":
            parts = [entry[2:]]
        else:  # `2 ` (renommage : deux chemins), `! ` ou format inattendu
            return None
        if len(parts) not in (1, 9, 11) or not parts[-1]:
            return None
        paths.append(parts[-1])
    return paths


def _own_code(h) -> None:
    for f in sorted(p for p in HERE.iterdir() if p.suffix in (".py", ".mjs")):
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")


def fingerprint(cfg: Config, plan: str, base: str, freeze: str) -> str | None:
    """Empreinte de l'état que le plan `plan` mesurerait ; None = indéterminable."""
    head = _git(cfg.root, "rev-parse", "HEAD")
    status = _git(
        cfg.root, "status", "--porcelain=v2", "-z", "--untracked-files=all", "--no-renames"
    )
    paths = _status_paths(status) if head is not None and status is not None else None
    if paths is None:
        return None
    h = hashlib.sha256()
    for part in ("v1", str(cfg.root), plan, base, freeze, head.decode().strip()):
        h.update(part.encode() + b"\0")
    h.update(json.dumps(sorted(cfg.raw.items())).encode() + b"\0")
    h.update(status + b"\0")
    budget = MAX_BYTES
    try:
        _own_code(h)
        conf = cfg.root / FILE
        h.update(b"config:" + (conf.read_bytes() if conf.is_file() else b"absent") + b"\0")
        for raw in paths:
            path = cfg.root / os.fsdecode(raw)
            if path.is_symlink():
                data = b"lien:" + os.fsencode(os.readlink(path))
            elif path.is_dir():
                return None
            elif path.is_file():
                budget -= path.stat().st_size
                if budget < 0:
                    return None
                data = b"fichier:" + path.read_bytes()
            else:
                data = b"absent"
            h.update(raw + b"\0" + str(len(data)).encode() + b"\0" + data)
    except OSError:
        return None
    return h.hexdigest()


def _key(cfg: Config, plan: str) -> str:
    return f"{cfg.root}|{plan}"


def _read(ev: dict) -> dict:
    try:
        data = json.loads(state_file(ev, "cache").read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def green_since(ev: dict, cfg: Config, plan: str, fp: str | None) -> float | None:
    """Heure de l'exécution VERTE mémorisée pour cette empreinte, None sinon."""
    entry = _read(ev).get(_key(cfg, plan))
    if not fp or not isinstance(entry, dict) or entry.get("fp") != fp:
        return None
    at = entry.get("at")
    if not isinstance(at, (int, float)) or not 0 <= time.time() - at <= MAX_AGE:
        return None
    return at


def store_green(ev: dict, cfg: Config, plan: str, fp: str | None) -> None:
    """Mémorise un verdict VERT. À n'appeler que si l'empreinte, recalculée après
    l'exécution, est la même qu'avant : sinon l'arbre a bougé pendant la mesure."""
    if not fp:
        return
    data = _read(ev)
    data[_key(cfg, plan)] = {"fp": fp, "at": time.time()}
    state_file(ev, "cache").write_text(json.dumps(data))

