"""layers.py — moteur de couches : ce qu'un fichier importe, et si sa couche y a droit.

Règles : `architecture.json` du projet. Une section par côté (`backend`,
`frontend`), chacune avec :

  src                    dossier des sources, relatif à la racine ; une couche =
                         un dossier de premier niveau sous `src`
  allowed[a]             couches que `a` peut importer
  capabilities[c]        `layers` autorisées à utiliser la capacité ; reconnue par
                         `modules` importés (et `import_names`, backend)
  kinds[k]               `layers` autorisées à déclarer le genre

Issu de `architecture/architecture_rules.py` de HiLite pour le backend (ast). Le
frontend, vérifié jusqu'ici par ESLint lancé à froid (≈ 1,2 s par écriture), l'est
ici par LECTURE DES IMPORTS TypeScript, sans Node (quelques millisecondes).

Ce que la lecture des imports couvre côté frontend :
  - `allowed`               arêtes entre couches (imports relatifs)
  - `capabilities.modules`  modules réservés à certaines couches
Ce qu'elle NE couvre PAS, et qui reste à ESLint en fin de tour :
  - `capabilities.globals`  (`fetch`, `localStorage`…) : il faut la résolution de
    portée pour distinguer le global d'une variable locale ou d'une propriété
  - `kinds`                 (hook, composant, `<button>` brut…) : sélecteurs d'AST

Bibliothèque standard seule.
"""

import ast
import fnmatch
import json
import posixpath
import re
from collections import Counter
from pathlib import Path
from typing import NamedTuple

Violation = tuple[str, str]  # (famille, nom) : ("allowed", couche) | ("capabilities", nom) | ("kinds", nom)

# Genres reconnus côté backend. Couplage assumé : décorateur de route à la
# FastAPI/Flask (`@x.get(...)`), modèle = sous-classe de `BaseModel` (Pydantic).
ROUTE_VERBS = {
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "options",
    "head",
    "api_route",
    "websocket",
}
SIDES = {"backend": (".py",), "frontend": (".ts", ".tsx")}


def load(path: Path) -> dict:
    return json.loads(path.read_text())


def layers_on_disk(src: Path) -> set[str]:
    """Dossiers de premier niveau de `src` qui sont des couches (ni cache, ni métadonnées)."""
    return {
        p.name
        for p in src.iterdir()
        if p.is_dir()
        and not p.name.startswith(("__", "."))
        and not p.name.endswith((".egg-info", ".dist-info"))
    }


def target(arch: dict, path: str) -> tuple[str, str] | None:
    """(côté, couche) d'un fichier soumis à l'architecture (chemin relatif à la racine).

    None pour un autre langage, un point d'entrée à la racine de `src` ou
    l'outillage de test (`src/test/`, `*.test.*`, `*.spec.*`).
    """
    for side, exts in SIDES.items():
        sec = arch.get(side)
        if not sec or not path.startswith(sec["src"] + "/") or not path.endswith(exts):
            continue
        parts = Path(path).relative_to(sec["src"]).parts
        name = parts[-1]
        if len(parts) < 2 or parts[0] == "test" or ".test." in name or ".spec." in name:
            return None
        return side, parts[0]
    return None


# ────────────────────────────────────────────────────────────────────────────
# Backend : Python, par l'ast
# ────────────────────────────────────────────────────────────────────────────


def analyze_py(text: str) -> tuple[set[str], set[str]]:
    """(modules importés, en nom complet ; genres déclarés). Lève SyntaxError."""
    imports, kinds = set(), set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            imports |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imports.add(node.module)
            imports |= {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and d.func.attr in ROUTE_VERBS
                for d in node.decorator_list
            ):
                kinds.add("route")
        elif isinstance(node, ast.ClassDef):
            bases = {
                b.id if isinstance(b, ast.Name) else getattr(b, "attr", None)
                for b in node.bases
            }
            if "BaseModel" in bases:
                kinds.add("model")
    return imports, kinds


def py_violations(sec: dict, layers: set[str], layer: str, text: str) -> set[Violation]:
    """Violations d'UN fichier Python de `layer`. Lève SyntaxError."""
    imports, kinds = analyze_py(text)
    out = set()
    for dep in {m.split(".")[0] for m in imports}:
        if dep in layers and dep != layer and dep not in sec["allowed"].get(layer, []):
            out.add(("allowed", dep))
    for name, rule in sec.get("capabilities", {}).items():
        if layer in rule["layers"]:
            continue
        matched = any(
            m == mod or m.startswith(mod + ".")
            for m in imports
            for mod in rule.get("modules", [])
        )
        if not matched and rule.get("import_names"):
            matched = any(
                fnmatch.fnmatch(m.rsplit(".", 1)[-1], pat)
                for m in imports
                for pat in rule["import_names"]
            )
        if matched:
            out.add(("capabilities", name))
    for name, rule in sec.get("kinds", {}).items():
        if layer not in rule["layers"] and name in kinds:
            out.add(("kinds", name))
    return out


# ────────────────────────────────────────────────────────────────────────────
# Frontend : TypeScript, par lecture des imports
# ────────────────────────────────────────────────────────────────────────────


class TsImport(NamedTuple):
    kind: str  # static | side | equals | dynamic | type
    spec: str  # le module, tel qu'écrit
    start: int  # première ligne de l'instruction
    end: int  # dernière ligne


_FILL = "\x01"  # remplace le contenu des chaînes dans le texte masqué


def mask_ts(text: str) -> str:
    """Le source, même longueur : commentaires → espaces, contenu des chaînes →
    `\\x01`, gabarits (`…`) → espaces. Les retours à la ligne sont conservés.

    Ce n'est pas un parseur : une expression régulière ou un texte JSX contenant
    une apostrophe ouvre une fausse chaîne. Elle est refermée à la fin de la
    ligne (une chaîne JS ne franchit pas un retour à la ligne), ce qui borne
    l'erreur ; les imports, en tête de fichier, sont en amont.
    """
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        two = text[i : i + 2]
        if two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out[i:j] = " " * (j - i)
            i = j
        elif two == "/*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out[i:j] = [ch if ch == "\n" else " " for ch in text[i:j]]
            i = j
        elif c in "'\"":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            out[i + 1 : j] = _FILL * (min(j, n) - i - 1)
            i = j + 1
        elif c == "`":
            j, depth = i + 1, 0
            while j < n and (text[j] != "`" or depth):
                if text[j] == "\\":
                    j += 1
                elif text.startswith("${", j):
                    depth += 1
                elif text[j] == "}" and depth:
                    depth -= 1
                j += 1
            out[i + 1 : j] = [ch if ch == "\n" else " " for ch in text[i + 1 : j]]
            i = j + 1
        else:
            i += 1
    return "".join(out[:n])


_S = rf"""['"]{_FILL}*['"]"""  # une chaîne dans le texte masqué
_ID = r"[\w$]+"
_AT = r"(?:^|(?<=;))[ \t]*"  # début d'instruction
_TS_PATTERNS = [
    (
        "static",  # import X, { a } from 'm' · import * as N from 'm' · import type …
        re.compile(
            rf"(?m){_AT}(import(?![\w$])\s*(?:type\s+)?(?:{_ID}\s*(?:,\s*)?)?"
            rf"(?:\*\s*as\s+{_ID}\s*|\{{[^{{}}]*\}}\s*)?from\s*)({_S})"
        ),
    ),
    (
        "static",  # export { a } from 'm' · export * from 'm' · export * as N from 'm'
        re.compile(
            rf"(?m){_AT}(export\s*(?:type\s+)?(?:\*(?:\s*as\s+{_ID})?|\{{[^{{}}]*\}})\s*from\s*)({_S})"
        ),
    ),
    ("side", re.compile(rf"(?m){_AT}(import\s*)({_S})")),  # import 'm'
    (
        "equals",  # import x = require('m')
        re.compile(
            rf"(?m){_AT}((?:export\s+)?import\s+{_ID}\s*=\s*require\s*\(\s*)({_S})\s*\)"
        ),
    ),
    ("dynamic", re.compile(rf"(?<![\w$.])(import\s*\(\s*)({_S})\s*\)")),  # import('m')
]


# Ce qui précède un `import('m')` en position de TYPE (TSImportType, pas un appel).
# Heuristique : `cond ? a : import('m')` est pris à tort pour un type ; ESLint, en
# fin de tour, le voit.
_TYPE_POSITION = re.compile(r"(?:\b(?:typeof|as|satisfies|extends|keyof)|[<|&:])\s*\Z")


def ts_imports(text: str) -> list[TsImport]:
    """Les imports et ré-exports d'un fichier TS/TSX, dans l'ordre du fichier."""
    masked = mask_ts(text)
    found = []
    for kind, pattern in _TS_PATTERNS:
        for m in pattern.finditer(masked):
            a, b = m.span(2)
            # `typeof import('m')`, `Promise<import('m').T>`, `x as import('m').T` : un type
            is_type = kind == "dynamic" and _TYPE_POSITION.search(masked, 0, m.start(1))
            found.append(
                (
                    m.start(1),
                    TsImport(
                        "type" if is_type else kind,
                        text[a + 1 : b - 1],
                        masked.count("\n", 0, m.start(1)) + 1,
                        masked.count("\n", 0, m.end()) + 1,
                    ),
                )
            )
    return [imp for _, imp in sorted(found, key=lambda x: x[0])]


def ts_violations(sec: dict, path: str, text: str) -> Counter:
    """Violations d'UN fichier TS/TSX, par OCCURRENCE : Counter[(famille, nom)].

    `path` est relatif à la racine. Mêmes règles que le plugin ESLint d'origine :
      - arête : un import RELATIF vers une autre couche déclarée doit figurer dans
        `allowed[couche]` (imports, ré-exports et `import()`) ;
      - capacité : le module importé, tel qu'écrit, se termine par l'un des
        `modules` de la capacité (imports et ré-exports statiques).
    """
    out: Counter = Counter()
    rel = posixpath.relpath(path, sec["src"])
    layer, _, rest = rel.partition("/")
    allowed = sec["allowed"].get(layer)
    if not rest or allowed is None:
        return out  # point d'entrée ou couche non déclarée (signalée à part)
    denied = [
        (name, re.compile(r"(^|/)(" + "|".join(map(re.escape, rule["modules"])) + r")$"))
        for name, rule in sec.get("capabilities", {}).items()
        if rule.get("modules") and layer not in rule["layers"]
    ]
    here = posixpath.dirname(rel)
    for imp in ts_imports(text):
        if imp.kind in ("equals", "type"):
            continue  # ni `arch/layers` ni `no-restricted-imports` ne les regardent
        if imp.spec.startswith("."):
            dep, _, inner = posixpath.normpath(posixpath.join(here, imp.spec)).partition("/")
            if inner and dep != layer and dep in sec["allowed"] and dep not in allowed:
                out[("allowed", dep)] += 1
        if imp.kind == "static":
            for name, pattern in denied:
                if pattern.search(imp.spec):
                    out[("capabilities", name)] += 1
    return out


# ────────────────────────────────────────────────────────────────────────────
# Verdict avant écriture
# ────────────────────────────────────────────────────────────────────────────


def explain(sec: dict, layer: str, violation: Violation) -> str:
    """Message montré à l'agent : la règle, et où c'est permis."""
    family, name = violation
    if family == "allowed":
        return (
            f"{layer}/ ne peut pas importer {name}/ — {layer}/ peut importer : "
            f"{', '.join(sec['allowed'][layer]) or 'aucune couche'}"
        )
    rule = sec[family][name]
    what = "capacité" if family == "capabilities" else "genre"
    where = (
        f"autorisé dans : {', '.join(rule['layers'])}"
        if rule["layers"]
        else rule.get("$fix", "interdit partout")
    )
    return f"{what} {name} interdit dans {layer}/ — {where}"


def undeclared_layer(arch: dict, path: str) -> str | None:
    """Raison du refus si `path` crée une couche absente de `allowed`."""
    t = target(arch, path)
    if t and t[1] not in arch[t[0]]["allowed"]:
        side, layer = t
        return (
            f"couche {layer}/ non déclarée dans architecture.json — range le fichier "
            f"dans : {', '.join(arch[side]['allowed'])}"
        )
    return None


def gained(arch: dict, root: Path, path: str, before: str, after: str) -> str | None:
    """Raison du refus si le fichier GAGNE une violation en passant de `before` à
    `after`. Un fichier déjà en dette reste éditable tant qu'il n'ajoute rien.

    Backend : par ENSEMBLE (la dette se compte en fichiers). Frontend : par
    OCCURRENCE et par famille, comme le gel d'ESLint (`eslint-suppressions.json`
    compte les occurrences par règle) : un second import interdit dans un fichier
    qui en avait déjà un est refusé.
    """
    t = target(arch, path)
    if not t:
        return None
    side, layer = t
    sec = arch[side]
    if side == "backend":
        layers = layers_on_disk(root / sec["src"])
        try:
            new = py_violations(sec, layers, layer, after) - py_violations(
                sec, layers, layer, before
            )
        except SyntaxError:
            return None  # fichier non analysable (édition en cours) : la fin de tour tranche
        return explain(sec, layer, min(new)) if new else None
    was, now = ts_violations(sec, path, before), ts_violations(sec, path, after)
    for family in ("allowed", "capabilities"):
        n_was = sum(n for (f, _), n in was.items() if f == family)
        n_now = sum(n for (f, _), n in now.items() if f == family)
        if n_now > n_was:
            new = now - was
            culprit = min(v for v in (new or now) if v[0] == family)
            return (
                f"{explain(sec, layer, culprit)} "
                f"[{n_now} dans le fichier, {n_was} avant l'écriture]"
            )
    return None
