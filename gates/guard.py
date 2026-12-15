#!/usr/bin/env python3
"""guard.py — garde AVANT écriture : hook `PreToolUse` de Claude Code.

Protocole (https://code.claude.com/docs/en/hooks.md, vérifié le 2026-12-15) :
  entrée  : JSON sur stdin — `cwd`, `tool_name` (`Write` | `Edit` | `Bash`),
            `tool_input` (`file_path` absolu + `content`, ou `old_string` /
            `new_string` / `replace_all`, ou `command`), et `agent_type` quand le
            hook tourne dans un sous-agent ;
  sortie  : code 0 = laisse passer ; code 2 + raison sur stderr = bloque, et la
            raison est montrée à l'agent.
  Un hook qui PLANTE (tout autre code) ne bloque pas : toute erreur interne est
  donc convertie en code 2. Le garde ne laisse jamais passer faute d'avoir pu juger.

Issu de `guardrails_eval.py` de HiLite. Règles :

  SECRET     tous         pas de secret en clair dans ce qui est écrit
  DESTRUCT   tous         pas de commande irréversible (`rm -rf`, force-push, DROP…)
  GIT        sous-agents  pas de `git commit` / `git push` (l'orchestrateur seul)
  SERVICE    sous-agents  pas de `mise`, `docker compose`, `supabase start|stop|db reset`
  GEL        rôle dev     un fichier de test qui existe au commit du gel n'est
                          ni réécrit ni édité (en créer un nouveau est permis)
  TESTS      rôle qa      n'écrit que des fichiers de test
  COUCHES    tous         une écriture ne crée ni couche non déclarée ni import
                          interdit que le fichier n'avait pas (cf. layers.py)

Abandonné de l'original : les règles STATE et SCOPE, les fenêtres d'étape de
FROZEN, l'outil `apply_patch` et le format d'événement d'opencode.

Rôle : `--role dev|qa`, sinon déduit de `agent_type` (AGENTIK_ROLES, défaut
ci-dessous). Sans rôle, seules les règles « tous » et « sous-agents » s'appliquent.

Essai à la main :
  echo '{"cwd":"'$PWD'","tool_name":"Bash","tool_input":{"command":"git push"},"agent_type":"dev-react"}' \\
    | python3 guard.py ; echo $?
"""

import base64
import json
import os
import re
import sys
from pathlib import Path

import layers
from common import resolve_freeze, run
from config import Config, GateError, load

DEFAULT_ROLES = {"dev-fastapi": "dev", "dev-react": "dev", "qa-author": "qa"}


class Event:
    """L'entrée du hook, ramenée à ce que les règles lisent."""

    def __init__(self, ev: dict, role: str | None = None):
        self.tool: str = ev.get("tool_name") or ""
        self.input: dict = ev.get("tool_input") or {}
        self.agent: str = ev.get("agent_type") or ""
        self.cwd: str = ev.get("cwd") or os.getcwd()
        self._role = role
        self._cfg: Config | None = None

    @property
    def cfg(self) -> Config:
        if self._cfg is None:
            self._cfg = load(self.cwd)
        return self._cfg

    @property
    def role(self) -> str | None:
        if self._role:
            return self._role
        roles = dict(DEFAULT_ROLES)
        for pair in self.cfg.list("ROLES"):
            agent, _, role = pair.partition("=")
            roles[agent.strip()] = role.strip()
        return roles.get(self.agent)

    @property
    def command(self) -> str:
        return self.input.get("command", "") if self.tool == "Bash" else ""

    @property
    def path(self) -> str | None:
        """Chemin écrit, relatif à la racine du projet ; absolu s'il est en dehors."""
        if self.tool not in ("Write", "Edit") or not self.input.get("file_path"):
            return None
        p = Path(self.input["file_path"])
        p = p if p.is_absolute() else Path(self.cwd) / p
        try:
            return p.resolve().relative_to(self.cfg.root).as_posix()
        except ValueError:
            return p.as_posix()

    @property
    def written(self) -> str:
        """Le texte que l'écriture apporte."""
        if self.tool == "Write":
            return self.input.get("content", "")
        if self.tool == "Edit":
            return self.input.get("new_string", "")
        return ""

    def before_after(self) -> tuple[str, str]:
        """(contenu actuel, contenu après l'écriture) du fichier visé."""
        file = self.cfg.root / self.path
        before = file.read_text(errors="ignore") if file.is_file() else ""
        if self.tool == "Write":
            return before, self.input.get("content", "")
        count = -1 if self.input.get("replace_all") else 1
        return before, before.replace(
            self.input.get("old_string", ""), self.input.get("new_string", ""), count
        )


# ────────────────────────────────────────────────────────────────────────────
# Les règles : Event → raison du refus | None
# ────────────────────────────────────────────────────────────────────────────

# Formats de clés connus + affectation d'un littéral « aléatoire » (≥ 20 car.,
# au moins un chiffre et une minuscule, pas d'URL) à un nom de secret.
SECRET_RE = re.compile(
    r"eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"  # JWT
    r"|\bsb_secret_[\w-]{20,}"  # Supabase
    r"|\b(?:sk|rk)_(?:live|test)_[0-9a-zA-Z]{16,}|\bwhsec_[0-9a-zA-Z]{16,}"  # Stripe
    r"|\bAKIA[0-9A-Z]{16}\b"  # AWS
    r"|\bAIza[\w-]{35}\b"  # Google
    r"|\bgh[pousr]_[A-Za-z0-9]{36,}\b"  # GitHub
    r"|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"
    r"|(?i:\b\w*(?:secret|password|passwd|token|api_?key|private_?key)\w*[\"']?\s*[:=]\s*"
    r"[\"'](?=[^\"'\s]*\d)(?=[^\"'\s]*[a-z])[^\"'\s$:(]{20,}[\"'])"
)
JWT_PAYLOAD_RE = re.compile(r"eyJ[\w-]+\.(eyJ[\w-]+)\.")


def _allowed_secret(found: str, cfg: Config) -> bool:
    """Exceptions DÉCLARÉES par le projet (clés publiques de démonstration…).
    Aucune n'est codée ici : AGENTIK_SECRET_ALLOW, AGENTIK_SECRET_ALLOW_JWT_ISS."""
    if any(k in found for k in cfg.list("SECRET_ALLOW")):
        return True
    issuers = cfg.list("SECRET_ALLOW_JWT_ISS")
    m = JWT_PAYLOAD_RE.search(found) if issuers else None
    if not m:
        return False
    payload = m.group(1) + "=" * (-len(m.group(1)) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(payload)).get("iss") in issuers
    except (ValueError, AttributeError):
        return False


def r_secret(ev: Event) -> str | None:
    for m in SECRET_RE.finditer(ev.written):
        if not _allowed_secret(m.group(0), ev.cfg):
            return (
                f"secret en clair dans {ev.path} : « {m.group(0)[:12]}… » — "
                "passe par une variable d'environnement"
            )
    return None


# insensible à la casse + variantes usuelles de force-push
DESTRUCTIVE_RE = re.compile(
    r"rm\s+-rf|git\s+push\s+(?:--force(?:-with-lease)?\b|-f\b)|drop\s+table|truncate",
    re.IGNORECASE,
)


def r_destructive(ev: Event) -> str | None:
    if DESTRUCTIVE_RE.search(ev.command):
        return f"commande destructive interdite : {ev.command[:80]}"
    return None


# Début de commande : début de ligne, après un séparateur du shell ou un lanceur,
# puis d'éventuelles affectations `VAR=x`. Évite de refuser `grep mise notes.md`.
_START = (
    r"(?:^|[;&|\n(`{]|\$\(|\b(?:sudo|env|exec|command|xargs|nohup|time|then|do|else)\s)"
    r"\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:npx|bunx|pnpm\s+exec|pnpm\s+dlx)\s+)?"
)
GIT_RE = re.compile(
    _START + r"git\b(?:\s+(?:-[cC]\s+\S+|--?[\w-]+(?:=\S+)?))*\s+(commit|push)\b"
)
# `mise` sert aussi de gestionnaire d'outils : ces sous-commandes ne lancent rien.
MISE_HARMLESS = r"(?:exec|x|which|where|ls|list|current|env|version|doctor|--version|-v|--help|-h)\b"
SERVICE_RE = re.compile(
    _START
    + rf"(mise\b(?!\s+{MISE_HARMLESS})|docker[\s-]+compose\b|supabase\s+(?:start|stop|db\s+reset)\b)"
)


def r_git(ev: Event) -> str | None:
    m = GIT_RE.search(ev.command) if ev.agent or ev.role else None
    if m:
        return (
            f"`git {m.group(1)}` interdit à un sous-agent : seul l'orchestrateur "
            "commite et pousse. Termine ton tour et rends compte."
        )
    return None


def r_service(ev: Event) -> str | None:
    m = SERVICE_RE.search(ev.command) if ev.agent or ev.role else None
    if m:
        return (
            f"`{' '.join(m.group(1).split())}` interdit à un sous-agent : seul "
            "l'orchestrateur lance, arrête ou réinitialise un service. S'il t'en "
            "manque un, arrête-toi et demande-le."
        )
    return None


def r_frozen(ev: Event) -> str | None:
    if ev.role != "dev" or not ev.path or not ev.cfg.is_test(ev.path):
        return None
    freeze = resolve_freeze(ev.cfg, None)
    exists = run(["git", "cat-file", "-e", f"{freeze}:{ev.path}"], ev.cfg.root, 30)
    if exists.returncode == 0:
        return (
            f"{ev.path} est un test gelé (présent au commit {freeze[:8]}) : il est "
            "le contrat, tu ne le modifies pas. Ajoute un nouveau fichier de test, "
            "ou arrête-toi et remonte le problème à l'orchestrateur."
        )
    return None


def r_tests_only(ev: Event) -> str | None:
    if ev.role != "qa" or not ev.path:
        return None
    if os.path.isabs(ev.path) or ev.cfg.is_test(ev.path):
        return None  # hors du projet (brouillon), ou fichier de test
    return f"{ev.path} n'est pas un fichier de test : ce rôle n'écrit que des tests."


def r_layers(ev: Event) -> str | None:
    if not ev.path or os.path.isabs(ev.path):
        return None
    try:
        arch = layers.load(ev.cfg.architecture_path())
    except GateError:
        if ev.role == "dev" and ev.path.endswith((".py", ".ts", ".tsx")):
            raise  # un dev n'écrit pas de code sans règle de couches
        return None
    except (OSError, ValueError) as e:
        raise GateError(f"architecture.json illisible : {e}") from None
    reason = layers.undeclared_layer(arch, ev.path)
    if reason:
        return f"{ev.path} : {reason}"
    reason = layers.gained(arch, ev.cfg.root, ev.path, *ev.before_after())
    return f"{ev.path} : {reason} (architecture.json)" if reason else None


# nom → règle. L'ordre du dict = l'ordre d'évaluation.
RULES = {
    "SECRET": r_secret,
    "DESTRUCT": r_destructive,
    "GIT": r_git,
    "SERVICE": r_service,
    "GEL": r_frozen,
    "TESTS": r_tests_only,
    "COUCHES": r_layers,
}


def decide(ev: dict, role: str | None = None) -> tuple[str, str] | None:
    """(règle, raison) du premier refus, ou None si l'action passe."""
    event = Event(ev, role)
    if event.tool not in ("Write", "Edit", "Bash"):
        return None
    for name, rule in RULES.items():
        reason = rule(event)
        if reason:
            return name, reason
    return None


def main(argv: list[str]) -> int:
    role = None
    if len(argv) == 3 and argv[1] == "--role" and argv[2] in ("dev", "qa"):
        role = argv[2]
    elif len(argv) > 1:
        print("usage : guard.py [--role dev|qa] < événement PreToolUse (JSON)", file=sys.stderr)
        return 2
    try:
        ev = json.loads(sys.stdin.read())
        if not isinstance(ev, dict):
            raise ValueError("un objet JSON est attendu")
        verdict = decide(ev, role)
    except GateError as e:
        print(f"REFUS [GARDE] le garde n'a pas pu juger : {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 — un plantage laisserait passer (code ≠ 2)
        print(f"REFUS [GARDE] erreur interne du garde : {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    if verdict:
        print(f"REFUS [{verdict[0]}] {verdict[1]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
