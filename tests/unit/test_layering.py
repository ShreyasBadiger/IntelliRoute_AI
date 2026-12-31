"""Architecture dependency rules (plan.md §Architecture; spec NFR-014 checks 2 and 3).

Walks every module under ``src/intelliroute`` with ``ast`` and enforces the layer direction
``api → application → domain ← infrastructure``:

- ``domain`` imports only the standard library and ``intelliroute.domain``;
- ``application`` imports only the standard library, ``intelliroute.domain`` and
  ``intelliroute.application`` (never ``intelliroute.api``, ``intelliroute.infrastructure``,
  FastAPI, Starlette, Pydantic, pydantic-settings or LiteLLM);
- only ``intelliroute.infrastructure.llm`` imports ``litellm``;
- ``infrastructure`` never imports ``intelliroute.api`` or ``intelliroute.application``;
- only ``intelliroute.api`` modules and ``intelliroute.main`` import ``intelliroute.api``.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

SRC_ROOT = Path(__file__).resolve().parents[2] / "src"
PACKAGE = "intelliroute"
STDLIB = frozenset(sys.stdlib_module_names) | {"__future__"}

APPLICATION_FORBIDDEN_THIRD_PARTY = (
    "fastapi",
    "starlette",
    "pydantic",
    "pydantic_settings",
    "litellm",
)


@dataclass(frozen=True)
class Violation:
    module: str
    imported: str
    rule: str


def _within(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def _module_name(path: Path, src_root: Path) -> str:
    parts = list(path.relative_to(src_root).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _imported_names(tree: ast.Module, module: str, is_package: bool) -> Iterator[str]:
    package_parts = module.split(".") if is_package else module.split(".")[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package_parts[: len(package_parts) - (node.level - 1)]
                base = ".".join(base_parts)
                if node.module:
                    yield f"{base}.{node.module}"
                else:
                    for alias in node.names:
                        yield f"{base}.{alias.name}"
            elif node.module:
                yield node.module


def check_module(module: str, source: str, is_package: bool = False) -> list[Violation]:
    """Return every layering violation in one module's source."""
    violations: list[Violation] = []
    tree = ast.parse(source)
    for imported in _imported_names(tree, module, is_package):
        top = imported.split(".")[0]
        is_stdlib = top in STDLIB
        is_project = top == PACKAGE

        if _within(module, f"{PACKAGE}.domain"):
            if not (is_stdlib or _within(imported, f"{PACKAGE}.domain")):
                violations.append(
                    Violation(module, imported, "domain imports only stdlib and domain")
                )
        elif _within(module, f"{PACKAGE}.application"):
            allowed = (
                is_stdlib
                or _within(imported, f"{PACKAGE}.domain")
                or _within(imported, f"{PACKAGE}.application")
            )
            if not allowed:
                violations.append(
                    Violation(
                        module, imported, "application imports only stdlib, domain, application"
                    )
                )
        elif _within(module, f"{PACKAGE}.infrastructure") and (
            _within(imported, f"{PACKAGE}.api") or _within(imported, f"{PACKAGE}.application")
        ):
            violations.append(
                Violation(module, imported, "infrastructure must not import api or application")
            )

        if top == "litellm" and not _within(module, f"{PACKAGE}.infrastructure.llm"):
            violations.append(
                Violation(module, imported, "only infrastructure.llm may import litellm")
            )

        if (
            is_project
            and _within(imported, f"{PACKAGE}.api")
            and not (_within(module, f"{PACKAGE}.api") or module == f"{PACKAGE}.main")
        ):
            violations.append(
                Violation(module, imported, "only api modules and main may import api")
            )
    return violations


def collect_violations(src_root: Path) -> list[Violation]:
    """Check every module of the package found under ``src_root``."""
    violations: list[Violation] = []
    for path in sorted((src_root / PACKAGE).rglob("*.py")):
        module = _module_name(path, src_root)
        source = path.read_text(encoding="utf-8")
        violations.extend(check_module(module, source, is_package=path.name == "__init__.py"))
    return violations


def _write_module(src_root: Path, module: str, source: str) -> None:
    parts = module.split(".")
    package_dir = src_root.joinpath(*parts[:-1])
    package_dir.mkdir(parents=True, exist_ok=True)
    for depth in range(1, len(parts)):
        init = src_root.joinpath(*parts[:depth], "__init__.py")
        if not init.exists():
            init.write_text("", encoding="utf-8")
    (package_dir / f"{parts[-1]}.py").write_text(source, encoding="utf-8")


def test_project_respects_layering() -> None:
    assert (SRC_ROOT / PACKAGE / "__init__.py").exists()
    assert collect_violations(SRC_ROOT) == []


FORBIDDEN_IMPORTS = [
    # domain: only the standard library and intelliroute.domain
    ("intelliroute.domain.bad", "import intelliroute.api"),
    ("intelliroute.domain.bad", "from intelliroute.application import retry"),
    ("intelliroute.domain.bad", "from intelliroute.infrastructure.config import settings"),
    ("intelliroute.domain.bad", "from ..api import app"),
    ("intelliroute.domain.bad", "import pydantic"),
    ("intelliroute.domain.bad", "import litellm"),
    ("intelliroute.domain.bad", "from fastapi import FastAPI"),
    # application: never api, infrastructure, or web/validation/LLM frameworks
    ("intelliroute.application.bad", "from intelliroute.api.schemas import chat"),
    ("intelliroute.application.bad", "import intelliroute.infrastructure.logging"),
    ("intelliroute.application.bad", "from ..infrastructure import llm"),
    ("intelliroute.application.bad", "import fastapi"),
    ("intelliroute.application.bad", "from starlette.requests import Request"),
    ("intelliroute.application.bad", "from pydantic import BaseModel"),
    ("intelliroute.application.bad", "from pydantic_settings import BaseSettings"),
    ("intelliroute.application.bad", "import litellm"),
    # litellm only in infrastructure.llm
    ("intelliroute.infrastructure.config.bad", "import litellm"),
    ("intelliroute.api.bad", "from litellm import acompletion"),
    # infrastructure never depends on api or application
    ("intelliroute.infrastructure.llm.bad", "from intelliroute.api import app"),
    ("intelliroute.infrastructure.config.bad", "from intelliroute.application import records"),
]


@pytest.mark.parametrize(("module", "source"), FORBIDDEN_IMPORTS)
def test_forbidden_import_is_reported(tmp_path: Path, module: str, source: str) -> None:
    _write_module(tmp_path, module, source + "\n")
    violations = collect_violations(tmp_path)
    assert violations, f"{module}: `{source}` should violate the layering rules"
    assert all(v.module == module for v in violations)


ALLOWED_IMPORTS = [
    ("intelliroute.domain.ok", "import enum\nfrom dataclasses import dataclass"),
    ("intelliroute.domain.ok", "from intelliroute.domain import types\nfrom . import ports"),
    ("intelliroute.application.ok", "from intelliroute.domain.ports import Clock"),
    ("intelliroute.application.ok", "from .records import RoutingRecord"),
    ("intelliroute.infrastructure.llm.ok", "import litellm\nfrom intelliroute.domain import ports"),
    ("intelliroute.infrastructure.config.ok", "import yaml\nfrom pydantic import BaseModel"),
    ("intelliroute.api.ok", "from intelliroute.application import chat_service\nimport fastapi"),
    ("intelliroute.main", "from intelliroute.api.app import create_app"),
]


@pytest.mark.parametrize(("module", "source"), ALLOWED_IMPORTS)
def test_allowed_import_is_not_reported(tmp_path: Path, module: str, source: str) -> None:
    _write_module(tmp_path, module, source + "\n")
    assert collect_violations(tmp_path) == []
