#!/usr/bin/env python3
"""gate_css.py — gate de VALEURS CSS : les variables utilisées existent-elles, et
le CSS écrit passe-t-il par l'échelle de variables du projet ?

Un linter JS ne parse pas le CSS : cette gate vérifie des faits mécaniques, sans
savoir ce qu'est un bouton. Partie générique de `gate_css.py` de HiLite (ses
invariants I2 « graisses » et I3 « rotation unique » sont propres à ce projet et
n'ont pas été repris ici).

Deux contrôles :

  - VARIABLES FANTÔMES (tout l'arbre des sources frontend) : `var(--x)` sans
    repli dont `--x` n'est défini nulle part (ni dans un .css, ni posé en ligne
    depuis un .ts/.tsx). Le navigateur ignore la déclaration en silence : bordure
    absente, anneau de focus invisible.
  - LITTÉRAUX AJOUTÉS (diff depuis la base, fichiers non suivis compris) : sur
    les lignes AJOUTÉES des .css, refuse les littéraux de design (rayon, taille,
    couleur, espacement, z-index, durée de transition). Cliquet : la dette
    existante n'est pas facturée, seul le nouveau l'est.

Configuration du projet :
  AGENTIK_CSS_TOKEN_FILES  fichiers qui DÉFINISSENT les variables : exemptés du
                           contrôle des littéraux (obligatoire, chacun doit exister)
  AGENTIK_CSS_PREFIXES     `famille=préfixe,…` ; pour `space` et `z`, seule une
                           variable de ce préfixe est admise ; sans préfixe déclaré,
                           toute variable l'est. Les autres familles (radius, size,
                           color, transition) ne servent qu'au message.

Usage :
  python3 gate_css.py [--base <commit>]                     (depuis le projet)
  exit 0 = OK, 1 = KO, 2 = la gate n'a pas pu tourner
"""

import re
import sys
from pathlib import Path
from typing import NamedTuple

from common import added_text, main_guarded, parser, resolve_base
from config import Config, GateError, load, where

VAR_USE_RE = re.compile(r"var\(\s*(--[\w-]+)\s*([,)])")
CSS_DEF_RE = re.compile(r"(--[\w-]+)\s*:")
# Dans le TSX/TS : tout `--nom` qui n'est pas l'argument d'un var(...) est une
# pose en ligne (`'--x': v`, `setProperty('--x', v)`, `style={{'--x': ..}}`).
TS_DEF_RE = re.compile(r"(?<!var\()(?<!var\( )(--[a-zA-Z][\w-]*)")
COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


class Rules(NamedTuple):
    root: Path
    src: str  # dossier des sources frontend, relatif à la racine
    exempt: tuple[str, ...]  # fichiers de variables, relatifs à la racine
    prefixes: dict[str, str]  # famille → préfixe, ex. {"space": "--space-"}


def rules(cfg: Config) -> Rules:
    lane = cfg.lane("frontend")
    exempt = cfg.list("CSS_TOKEN_FILES")
    if not exempt:
        raise GateError(
            f"configuration manquante : {where('CSS_TOKEN_FILES')} (fichiers CSS qui "
            "définissent les variables du projet)"
        )
    missing = [f for f in exempt if not (cfg.root / f).is_file()]
    if missing:
        raise GateError(f"{where('CSS_TOKEN_FILES')} cite des fichiers absents : {', '.join(missing)}")
    prefixes = {}
    for pair in cfg.list("CSS_PREFIXES"):
        family, sep, prefix = pair.partition("=")
        if not sep or not prefix.startswith("--"):
            raise GateError(f"{where('CSS_PREFIXES')} : « {pair} » n'est pas `famille=--préfixe`")
        prefixes[family.strip()] = prefix.strip()
    return Rules(cfg.root, lane.src_root, exempt, prefixes)


def blank_comments(text: str) -> str:
    """Efface les commentaires CSS en gardant les retours à la ligne."""
    return COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


def src_files(r: Rules, *suffixes: str) -> list[Path]:
    return sorted(
        p
        for p in (r.root / r.src).rglob("*")
        if p.suffix in suffixes and "node_modules" not in p.parts
    )


# ──────────────────────────────────────────────────────── variables fantômes


def defined_vars(r: Rules) -> set[str]:
    out: set[str] = set()
    for p in src_files(r, ".css"):
        out.update(CSS_DEF_RE.findall(blank_comments(p.read_text(errors="replace"))))
    for p in src_files(r, ".ts", ".tsx"):
        out.update(TS_DEF_RE.findall(p.read_text(errors="replace")))
    return out


def ghost_vars(r: Rules) -> dict[str, list[str]]:
    """{variable fantôme: [fichier:ligne, ...]} pour les var() sans repli."""
    defined = defined_vars(r)
    ghosts: dict[str, list[str]] = {}
    for p in src_files(r, ".css"):
        text = blank_comments(p.read_text(errors="replace"))
        for n, line in enumerate(text.splitlines(), 1):
            for name, tail in VAR_USE_RE.findall(line):
                if tail == ")" and name not in defined:
                    ghosts.setdefault(name, []).append(f"{p.relative_to(r.root).as_posix()}:{n}")
    return ghosts


def check_ghosts(r: Rules) -> list[str]:
    ghosts = ghost_vars(r)
    if not ghosts:
        return []
    errors = ["VARIABLES FANTÔMES — var() sans repli, nom défini nulle part :"]
    for name in sorted(ghosts):
        sites = ghosts[name]
        errors.append(f"  {name} ({len(sites)} site(s))")
        errors.extend(f"    {s}" for s in sites)
    errors.append(
        "  Correction : définir la variable dans un fichier de variables, "
        "utiliser une variable existante, ou ajouter un repli var(--x, valeur)."
    )
    return errors


# ──────────────────────────────────────────────────────── littéraux ajoutés

ANY_VAR = r"var\(--[\w-]+(?:\s*,[^;]*)?\)"
COLOR_OK = re.compile(rf"^(?:{ANY_VAR}|transparent|currentColor|inherit)$", re.IGNORECASE)
RADIUS_OK = re.compile(rf"^(?:{ANY_VAR}|0|50%|inherit|calc\(\s*var\(--[\w-]+.*\))$", re.IGNORECASE)
SIZE_OK = re.compile(rf"^(?:{ANY_VAR}|inherit)$", re.IGNORECASE)
DECL_RE = re.compile(r"^\s*([a-z-]+)\s*:\s*(.*?)\s*(?:!important)?\s*;?\s*$", re.IGNORECASE)


def _var_of(prefix: str | None) -> str:
    """Regex d'un `var()` de la famille : du préfixe déclaré, sinon n'importe lequel."""
    return rf"var\({re.escape(prefix)}[\w-]+(?:\s*,[^;]*)?\)" if prefix else ANY_VAR


def tokens(value: str) -> list[str]:
    """Découpe une valeur en jetons de plus haut niveau (parenthèses respectées)."""
    out, depth, cur = [], 0, ""
    for ch in value:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch.isspace() and depth == 0:
            if cur:
                out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur:
        out.append(cur)
    return out


def all_ok(value: str, ok: re.Pattern) -> bool:
    return all(ok.match(t) for t in tokens(value))


def violation(prop: str, value: str, prefixes: dict[str, str]) -> str | None:
    """Raison du refus, ou None si la déclaration est conforme."""

    def hint(family: str) -> str:
        return f"var({prefixes[family]}*)" if family in prefixes else "une variable du projet"

    prop = prop.lower()
    if prop == "border-radius" or re.fullmatch(r"border-[a-z]+-[a-z]+-radius", prop):
        return None if all_ok(value, RADIUS_OK) else f"rayon littéral -> {hint('radius')}"
    if prop == "font-size":
        return None if all_ok(value, SIZE_OK) else f"taille littérale -> {hint('size')}"
    if prop == "color" or prop.startswith("background") or prop == "border-color":
        if prop == "background" or prop.startswith("background-"):
            # shorthand/gradients/url/position : on ne juge que les couleurs
            # littérales (#hex, rgb[a], hsl[a]).
            return (
                f"couleur littérale -> {hint('color')}"
                if re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(", re.sub(r"var\([^)]*\)", "", value))
                else None
            )
        return None if all_ok(value, COLOR_OK) else f"couleur littérale -> {hint('color')}"
    if re.fullmatch(r"(?:padding|margin)(?:-[a-z]+)*|gap|row-gap|column-gap", prop):
        ok = re.compile(rf"^(?:{_var_of(prefixes.get('space'))}|0|auto)$", re.IGNORECASE)
        return None if all_ok(value, ok) else f"espacement littéral -> {hint('space')}"
    if prop == "z-index":
        ok = re.compile(rf"^{_var_of(prefixes.get('z'))}$", re.IGNORECASE)
        return None if ok.match(value) else f"z-index littéral -> {hint('z')}"
    if prop in ("transition", "transition-duration"):
        stripped = re.sub(r"var\([^)]*\)", "", value)
        if re.search(r"(?<![\w.-])\d*\.?\d+m?s\b", stripped):
            return f"durée littérale -> {hint('transition')}"
    return None


def diff_violations(added: list[tuple[str, int, str]], r: Rules) -> list[str]:
    """Lignes ajoutées `(fichier, n°, texte)` qui posent un littéral de design."""
    errors: list[str] = []
    for path, n, text in added:
        if not path.endswith(".css") or not path.startswith(r.src + "/"):
            continue
        if path in r.exempt:
            continue
        m = DECL_RE.match(text)
        if not m:
            continue
        why = violation(m.group(1), m.group(2), r.prefixes)
        if why:
            errors.append(f"  {path}:{n}  `{text.strip()}`  ({why})")
    return errors


def check_diff(cfg: Config, r: Rules, base: str) -> list[str]:
    bad = diff_violations(added_text(cfg, base, [r.src]), r)
    if not bad:
        return []
    return [
        "LITTÉRAUX — valeurs de design en dur sur des lignes CSS ajoutées :",
        *bad,
        f"  Correction : remplacer par une variable ({', '.join(r.exempt)}).",
    ]


def main(argv: list[str] | None = None) -> int:
    args = parser(__doc__).parse_args(argv)
    cfg = load()
    r = rules(cfg)
    base = resolve_base(cfg, args.base)
    errors = check_ghosts(r) + check_diff(cfg, r, base)
    if errors:
        print("KO   gate_css\n" + "\n".join(errors))
        return 1
    print(f"OK   gate_css : aucune variable fantôme, aucun littéral ajouté depuis {base[:8]}")
    return 0


if __name__ == "__main__":
    sys.exit(main_guarded(main))
