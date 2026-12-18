"""Deterministic risk rules (spec §7.5, step 3). They can only raise a risk, never lower it.

A rule fires on words of the Spec (Spanish or English, accents ignored) or on the paths
the Expander found relevant. The model's opinion is combined with them by `max`, so a model
that misses an auth change cannot make it low-risk (ADR 4).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sfai_git_proxy.rules import blocked_paths
from sfai_schemas import Spec

from sfai_developer.expander.expander import fold, spec_text


@dataclass(frozen=True)
class Rule:
    name: str
    # Whole words or phrases; a trailing * makes a prefix ("contrasen*" finds "contraseña").
    words: tuple[str, ...]
    paths: tuple[str, ...] = ()  # globs over context-pack paths


RULES: tuple[Rule, ...] = (
    Rule(
        "auth",
        (
            "contrasen*", "password*", "login", "logout", "iniciar sesion", "cerrar sesion",
            "inicio de sesion", "autentic*", "authenticat*", "credencial*", "credential*",
            "registr*", "sign in", "sign up", "signup", "token*", "sesion*", "session*",
        ),
        ("**/auth/**", "**/*auth*", "**/*login*", "**/*session*"),
    ),
    Rule(
        "access control",
        (
            "permiso*", "permission*", "acceso*", "access", "invitad*", "invite*",
            "compart*", "share*", "shared", "rol", "roles", "role*", "dueno*", "owner*",
            "ajen*", "privad*", "private", "autoriz*", "authoriz*",
        ),
    ),
    Rule(
        "security",
        (
            "inyect*", "inject*", "xss", "sanitiz*", "escap*", "vulnerab*", "seguridad",
            "security", "csrf", "cifr*", "encrypt*", "hash*",
        ),
    ),
    Rule(
        "payments",
        (
            "pago*", "pagar", "cobro*", "cobrar", "factura*", "tarjeta de credito",
            "tarjeta de debito", "credit card", "payment*", "checkout", "billing", "invoice*",
            "refund*", "reembols*", "precio*", "price*",
        ),
        ("**/payment*/**", "**/billing/**", "**/checkout/**"),
    ),
    Rule(
        "data model",
        (
            "migracion*", "migration*", "esquema*", "schema*", "base de datos", "database*",
            "columna*", "column*", "tabla", "tablas", "table", "tables",
        ),
        ("**/migrations/**", "**/*.sql", "**/schema.*"),
    ),
    Rule(
        "ci, infra, dependencies, secrets",
        (
            "dependencia*", "dependenc*", "librer*", "library", "libraries", "paquete*",
            "package*", "pipeline*", "deploy*", "despleg*", "docker*", "kubernetes",
            "secret*", "secreto*", "api key*", "variable de entorno", "environment variable*",
        ),
        (
            ".github/**", "**/Dockerfile", "**/docker-compose*.yml", "infra/**",
            "**/package.json", "**/package-lock.json", "**/pyproject.toml",
            "**/requirements*.txt", "**/.env*", "**/config.js", "**/*.sh",
        ),
    ),
)  # fmt: skip


@dataclass(frozen=True)
class RuleHit:
    rule: str
    because: str


def _word_pattern(word: str) -> re.Pattern[str]:
    if word.endswith("*"):
        return re.compile(r"(?<![a-z0-9])" + re.escape(word[:-1]))
    return re.compile(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])")


def check(spec: Spec, paths: Sequence[str] = ()) -> list[RuleHit]:
    text = fold(spec_text(spec))
    hits: list[RuleHit] = []
    for rule in RULES:
        word = next((w for w in rule.words if _word_pattern(w).search(text)), None)
        if word is not None:
            hits.append(RuleHit(rule.name, f"the request mentions '{word.rstrip('*')}'"))
            continue
        touched = blocked_paths(list(paths), list(rule.paths))
        if touched:
            hits.append(RuleHit(rule.name, f"it likely touches {touched[0]}"))
    return hits
