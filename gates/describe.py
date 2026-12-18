"""describe.py — les contrôles d'un agent, en clair, avec les seuils du projet.

`run.py --describe backend|frontend|all` (implémenteur) et `run.py --describe
--author all` (auteur de tests) impriment un bloc court que l'orchestrateur
colle dans le message de l'agent qu'il lance : l'agent connaît les contrôles
avant de les heurter. Les seuils sont réglables par projet ; ils sont lus ici
par config.py et ne sont écrits dans aucun prompt.

Le texte doit suivre ce que font guard.py (avant une écriture), lint.py (après)
et le plan de run.py en mode hook (avant la remise du rapport, gate_lock.py
compris) : qui change l'un met à jour l'autre.
"""

import tomllib

from config import LOCK_FILES, Config
from lint import CHECKS, TYPE_CHECKERS

HANDBACK_MAX = 3  # retenues du rapport que Claude Code accorde à un hook (cf. run.py)
CONFIG_FILES = "`agentik.toml`, `architecture.json`, `mise.toml`"
DISABLING = "`# noqa`, `# type: ignore`, `eslint-disable`, `@ts-ignore`, `pragma: no cover`…"


def refusals(cfg: Config) -> int:
    """Refus consécutifs avant que le rapport d'un sous-agent passe."""
    return min(int(cfg.number("MAX_BLOCKS", 3)), HANDBACK_MAX)


def _n(value: float) -> str:
    return f"{value:g}"


def _exts(cfg: Config, lane: str) -> str:
    return "/".join(cfg.lanes[lane].exts)


def _project_task(cfg: Config, lane: str) -> bool:
    """Le projet déclare-t-il la tâche `gates:<voie>` ? Lu sans lancer mise ;
    dans le doute on l'annonce."""
    try:
        tasks = tomllib.loads((cfg.root / "mise.toml").read_text()).get("tasks") or {}
    except (OSError, ValueError):
        return True
    return f"gates:{lane}" in tasks


def _after_write(cfg: Config, lanes: list[str], types: bool) -> str:
    parts = []
    for lane in lanes:
        tools = [t for t in CHECKS[lane] if types or t not in TYPE_CHECKERS]
        parts.append(f"{' puis '.join(tools)} sur un fichier {_exts(cfg, lane)} du {lane}")
    return " ; ".join(parts)


def _end(cfg: Config, lane: str) -> list[str]:
    dup = cfg.seuil("duplication")
    lines = [
        f"  · {lane} : suite de tests verte ; lignes ajoutées couvertes à "
        f"{_n(cfg.seuil('couverture'))} % au moins, par fichier ;",
        f"    fonction nouvelle : complexité ≤ {_n(cfg.seuil('complexite'))} et risque "
        f"(complexité pondérée par le manque de tests, « CRAP ») ≤ {_n(cfg.seuil('crap'))} ;",
        "    fonction existante : pas plus complexe qu'avant, lignes ajoutées testées ;",
    ]
    if lane == "frontend" and cfg.get("CSS_TOKEN_FILES"):
        lines.append(
            "    CSS : toute `var(--x)` utilisée est définie ; aucune valeur en dur ajoutée "
            "(couleur, taille, rayon, espacement, z-index, transition) hors des fichiers de variables ;"
        )
    if _project_task(cfg, lane):
        lines.append(
            f"    et, dans la même passe, les contrôles du projet entier pour le {lane} (lint, types, build)."
        )
    else:
        lines[-1] = lines[-1][:-2] + "."
    lines.insert(
        0,
        "  · tests déjà commités intacts (pas une ligne changée, imports compris) ; "
        + ("aucun bloc dupliqué nouveau" if dup <= 0 else f"au plus {_n(dup)} bloc(s) dupliqué(s) nouveau(x)")
        + f" ; aucun commentaire de désactivation ajouté ({DISABLING}) ;",
    )
    return lines


def _protected(cfg: Config) -> str:
    """La ligne des fichiers protégés (gate_lock.py, dans le plan de tout agent qui écrit)."""
    locks = cfg.list("LOCK_FILES") or LOCK_FILES
    shown = ", ".join(f"`{name}`" for name in locks[:4]) + ("…" if len(locks) > 4 else "")
    return (
        f"- Avant la remise aussi : aucun fichier de verrou ({shown}) ni de configuration "
        f"({CONFIG_FILES}) modifié, même par une commande. `uv run`, `uv sync`, `npm install` "
        "réécrivent un verrou : utilise l'environnement déjà installé (`.venv/bin/…`, "
        "`uv run --no-sync`, `node_modules/.bin/…`). Fichier touché : restaure-le "
        "(`git checkout -- <fichier>`). Une dépendance doit vraiment changer : arrête-toi et demande-le."
    )


def _closing(cfg: Config) -> list[str]:
    n = refusals(cfg)
    return [
        _protected(cfg),
        "- Un contrôle rouge avant la remise : ton rapport est retenu et tu reçois la liste "
        "complète. Corrige la cause, puis rends ton rapport à nouveau.",
        f"- Au plus {n} refus de suite : ensuite ton rapport passe, et il doit dire quels "
        "contrôles restent rouges et pourquoi.",
        "- Ne contourne aucun contrôle (désactivation, écriture par la ligne de commande). "
        "Si la cause ne dépend pas de toi (outil absent, test que tu crois faux, décision "
        "manquante), arrête-toi et décris le blocage.",
    ]


def text(cfg: Config, lanes: list[str], author: bool = False) -> str:
    """Le bloc à coller dans le message d'un agent."""
    if author:
        patterns = " ; ".join(", ".join(cfg.lanes[lane].tests) for lane in lanes)
        lines = [
            "Contrôles automatiques sur ton travail (auteur de tests). Leur message dit quoi corriger.",
            f"- Avant chaque écriture ou commande, sont refusés : tout fichier qui n'est pas un "
            f"fichier de test ({patterns}), un secret en clair, une commande destructive, "
            f"`git commit` / `git push`, le lancement d'un service, toute écriture dans la "
            f"configuration du projet ({CONFIG_FILES}).",
            f"- Après chaque écriture : {_after_write(cfg, lanes, types=False)}, sans contrôle de types.",
            "- Avant la remise de ton rapport : chaque fichier de test ajouté est collecté par le "
            "lanceur et contient au moins un test en échec (entièrement vert s'il porte le mot "
            "`characterization`) ; chaque fichier de test modifié reste collecté sans erreur ; "
            f"aucun commentaire de désactivation ajouté ({DISABLING}).",
        ]
        return "\n".join(lines + _closing(cfg))
    lines = [
        f"Contrôles automatiques sur ton travail ({' et '.join(lanes)}). Leur message dit quoi corriger.",
        "- Avant chaque écriture ou commande, sont refusés : un secret en clair, une commande "
        "destructive, `git commit` / `git push`, le lancement d'un service, la modification "
        "d'un test déjà commité, un import que l'architecture du projet n'autorise pas à cette "
        f"couche, toute écriture dans la configuration du projet ({CONFIG_FILES}).",
        f"- Après chaque écriture : {_after_write(cfg, lanes, types=True)}. Corrige avant d'écrire autre chose.",
        "- Avant la remise de ton rapport, tout doit être vert :",
    ]
    shared, per_lane = [], []
    for lane in lanes:
        first, *rest = _end(cfg, lane)
        shared, per_lane = [first], per_lane + rest
    return "\n".join(lines + shared + per_lane + _closing(cfg))
