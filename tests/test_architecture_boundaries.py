"""AST architecture boundary, layering DAG, and repository sanitization guards.

Enforces the architectural redlines (RL-01 ~ RL-11) defined in
``docs/01_architecture_and_boundaries.md`` and the configuration/sanitization
contracts frozen in ``docs/02_data_and_config_contracts.md``.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final, cast

import yaml  # pyright: ignore[reportMissingTypeStubs]

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
CORE_DIR: Final[Path] = REPO_ROOT / "core"
MAIN_FILE: Final[Path] = REPO_ROOT / "main.py"
METADATA_FILE: Final[Path] = REPO_ROOT / "metadata.yaml"
CONF_SCHEMA_FILE: Final[Path] = REPO_ROOT / "_conf_schema.json"
PYPROJECT_FILE: Final[Path] = REPO_ROOT / "pyproject.toml"
PLUGIN_CONFIG_EXAMPLE_FILE: Final[Path] = REPO_ROOT / "templates" / "plugin_config.example.json"

STDLIB_MODULES: Final[frozenset[str]] = frozenset(sys.stdlib_module_names)

FORBIDDEN_IO_MODULES: Final[frozenset[str]] = frozenset(
    {
        "aiohttp",
        "dbm",
        "ftplib",
        "http",
        "httpx",
        "pickle",
        "requests",
        "shelve",
        "shutil",
        "smtplib",
        "socket",
        "sqlite3",
        "ssl",
        "subprocess",
        "tempfile",
        "urllib",
        "xmlrpc",
    }
)

FORBIDDEN_FS_METHODS: Final[frozenset[str]] = frozenset(
    {
        "mkdir",
        "rmdir",
        "touch",
        "unlink",
        "write_bytes",
        "write_text",
    }
)

FORBIDDEN_HOST_ASSET_STRINGS: Final[tuple[str, ...]] = (
    "cmd_config.json",
    "begin_dialogs",
)

CORE_ALLOWED_INTERNAL_IMPORTS: Final[dict[str, frozenset[str]]] = {
    "core": frozenset(
        {
            "core.models",
            "core.ports",
            "core.config",
            "core.identity",
            "core.buffer",
            "core.followup",
            "core.formatter",
            "core.prompt_builder",
        }
    ),
    "core.models": frozenset(),
    "core.ports": frozenset({"core.models"}),
    "core.config": frozenset({"core.models"}),
    "core.identity": frozenset({"core.models", "core.ports"}),
    "core.buffer": frozenset({"core.models", "core.ports"}),
    "core.followup": frozenset({"core.models", "core.ports"}),
    "core.formatter": frozenset({"core.models", "core.ports"}),
    "core.prompt_builder": frozenset({"core.models", "core.ports"}),
}

_HEX_32_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32}(?![0-9A-Fa-f])"
)
_HOST_PATH_PREFIXES: Final[tuple[str, ...]] = ("opt", "root", "home", "Users")
_HOST_PATH_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s\"'`(=:])/(?:" + "|".join(_HOST_PATH_PREFIXES) + r")/[^\s\"'`)>]*"
)

_SKIP_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pyright",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "env",
        "venv",
    }
)

EXPECTED_PARTNER_HINT: Final[str] = (
    "当前发言者是你的亲密伴侣（并非普通群友）。"
    "即使在公开群聊中也要立刻认出对方，语气自然熟稔、适当偏袒护短。"
)
EXPECTED_MEMBER_HINT: Final[str] = (
    "当前发言者是普通群友，请保持公开群聊应有的分寸与距离，勿当作亲密伴侣对待。"
)

EXPECTED_CONF_SCHEMA_SPEC: Final[dict[str, tuple[str, object]]] = {
    "enabled": ("bool", True),
    "buffer_max_size": ("int", 80),
    "max_inject_messages": ("int", 25),
    "initial_inject_messages": ("int", 15),
    "max_chars_per_message": ("int", 160),
    "record_bot_replies": ("bool", True),
    "bot_display_name": ("string", "助手"),
    "strip_builtin_group_context": ("bool", True),
    "inject_identity_reminder": ("bool", True),
    "inject_identity_in_private": ("bool", True),
    "partner_ids": ("list", []),
    "partner_label": ("string", "亲密伴侣"),
    "partner_hint": ("text", EXPECTED_PARTNER_HINT),
    "member_hint": ("text", EXPECTED_MEMBER_HINT),
    "user_profiles_json": ("text", "{}"),
    "group_whitelist": ("list", []),
    "group_blacklist": ("list", []),
    "followup_enable": ("bool", False),
    "followup_scope": ("string", "partner_only"),
    "followup_window_seconds": ("int", 60),
    "followup_max_turns": ("int", 5),
    "followup_exclude_prefixes": ("list", []),
    "followup_intent_gate_enable": ("bool", False),
    "followup_intent_provider_id": ("string", ""),
    "followup_intent_context_messages": ("int", 5),
    "followup_intent_timeout_seconds": ("float", 3.0),
    "followup_intent_fallback_allow": ("bool", False),
}


def _module_name_for_path(path: Path, repo_root: Path = REPO_ROOT) -> tuple[str, bool]:
    """Map a Python file path under ``repo_root`` to ``(module_name, is_package)``."""
    rel = path.relative_to(repo_root)
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        return ".".join(parts[:-1]), True
    return ".".join(parts), False


def _collect_docstring_constant_ids(tree: ast.AST) -> set[int]:
    """Return ``id(...)`` of ``ast.Constant`` nodes acting as docstrings."""
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            if not node.body:
                continue
            first_stmt = node.body[0]
            if (
                isinstance(first_stmt, ast.Expr)
                and isinstance(first_stmt.value, ast.Constant)
                and isinstance(first_stmt.value.value, str)
            ):
                docstring_ids.add(id(first_stmt.value))
    return docstring_ids


def _resolve_import_targets(
    tree: ast.AST,
    current_module: str,
    *,
    is_package: bool = False,
) -> list[tuple[int, str]]:
    """Extract all resolved import module targets from an AST."""
    package_parts = current_module.split(".") if is_package else current_module.split(".")[:-1]
    targets: list[tuple[int, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base = node.module or ""
                if base == "core":
                    for alias in node.names:
                        candidate = f"core.{alias.name}"
                        if candidate in CORE_ALLOWED_INTERNAL_IMPORTS:
                            targets.append((node.lineno, candidate))
                        else:
                            targets.append((node.lineno, "core"))
                elif base:
                    targets.append((node.lineno, base))
            else:
                up_levels = node.level - 1
                if up_levels > len(package_parts):
                    escaped = node.module or (
                        node.names[0].name if node.names else "<relative-escape>"
                    )
                    targets.append((node.lineno, escaped))
                    continue
                base_parts = package_parts[: len(package_parts) - up_levels]
                if node.module:
                    resolved = ".".join([*base_parts, node.module])
                    targets.append((node.lineno, resolved))
                else:
                    for alias in node.names:
                        resolved = ".".join([*base_parts, alias.name])
                        targets.append((node.lineno, resolved))

    return targets


def _normalize_core_module_target(target: str) -> str:
    """Collapse ``core.<submod>.<attr>`` to ``core.<submod>`` for DAG checks."""
    parts = target.split(".")
    if len(parts) >= 2 and parts[0] == "core":
        return f"core.{parts[1]}"
    return target


def _check_common_source_rules(tree: ast.AST, label: str) -> list[str]:
    """Check rules shared by ``core/**`` and ``main.py`` (RL-06, RL-07, RL-11)."""
    violations: list[str] = []
    docstring_ids = _collect_docstring_constant_ids(tree)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                if func.id == "open":
                    violations.append(f"{label}:{node.lineno}: forbidden builtin open() call")
                elif func.id == "stop_event":
                    violations.append(f"{label}:{node.lineno}: forbidden stop_event() call")
            elif isinstance(func, ast.Attribute):
                if func.attr == "stop_event":
                    violations.append(f"{label}:{node.lineno}: forbidden .stop_event() call")
                elif func.attr == "open":
                    violations.append(f"{label}:{node.lineno}: forbidden .open() disk I/O call")
                elif func.attr in FORBIDDEN_FS_METHODS:
                    violations.append(
                        f"{label}:{node.lineno}: forbidden filesystem method .{func.attr}()"
                    )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstring_ids
        ):
            for forbidden_asset in FORBIDDEN_HOST_ASSET_STRINGS:
                if forbidden_asset in node.value:
                    violations.append(
                        f"{label}:{node.lineno}: forbidden host asset reference {forbidden_asset!r}"
                    )

    return violations


def _check_no_runtime_checkable(tree: ast.AST, label: str) -> list[str]:
    """Reject any import, decorator, or call using ``runtime_checkable`` in ``core/``."""
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "runtime_checkable":
                    violations.append(
                        f"{label}:{node.lineno}: forbidden import of runtime_checkable"
                    )
        elif isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Name) and dec.id == "runtime_checkable") or (
                    isinstance(dec, ast.Attribute) and dec.attr == "runtime_checkable"
                ):
                    violations.append(
                        f"{label}:{dec.lineno}: forbidden @runtime_checkable decorator"
                    )
        elif isinstance(node, ast.Call):
            func = node.func
            if (isinstance(func, ast.Name) and func.id == "runtime_checkable") or (
                isinstance(func, ast.Attribute) and func.attr == "runtime_checkable"
            ):
                violations.append(f"{label}:{node.lineno}: forbidden runtime_checkable() call")

    return violations


def validate_core_module_source(
    source: str,
    module_name: str,
    *,
    is_package: bool = False,
) -> list[str]:
    """Validate a single ``core`` module against RL-01..RL-07, RL-11, and hot-path rules."""
    tree = ast.parse(source, filename=module_name)
    violations: list[str] = []

    for lineno, target in _resolve_import_targets(tree, module_name, is_package=is_package):
        top_level = target.split(".", maxsplit=1)[0]
        if top_level == "astrbot":
            violations.append(f"{module_name}:{lineno}: RL-01 forbidden astrbot import {target!r}")
            continue
        if top_level == "main":
            violations.append(
                f"{module_name}:{lineno}: RL-04 forbidden import of host adapter {target!r}"
            )
            continue
        if top_level in FORBIDDEN_IO_MODULES:
            violations.append(
                f"{module_name}:{lineno}: RL-06 forbidden I/O or persistence module {target!r}"
            )
            continue
        if top_level == "core":
            normalized = _normalize_core_module_target(target)
            allowed = CORE_ALLOWED_INTERNAL_IMPORTS.get(module_name)
            if normalized == module_name:
                violations.append(
                    f"{module_name}:{lineno}: RL-05 self-import detected ({normalized!r})"
                )
            elif allowed is not None and normalized not in allowed:
                violations.append(
                    f"{module_name}:{lineno}: RL-04 forbidden internal dependency "
                    f"{normalized!r} (allowed: {sorted(allowed)})"
                )
            continue
        if top_level not in STDLIB_MODULES:
            violations.append(
                f"{module_name}:{lineno}: forbidden third-party dependency {target!r}"
            )

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and (
                (isinstance(node.func, ast.Name) and node.func.id == "__import__")
                or (isinstance(node.func, ast.Attribute) and node.func.attr == "import_module")
            )
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and node.args[0].value.split(".", maxsplit=1)[0] == "astrbot"
        ):
            violations.append(
                f"{module_name}:{node.lineno}: RL-01 forbidden dynamic astrbot import"
            )

    violations.extend(_check_common_source_rules(tree, module_name))
    violations.extend(_check_no_runtime_checkable(tree, module_name))
    return violations


def validate_main_module_source(source: str, label: str = "main.py") -> list[str]:
    """Validate ``main.py`` against RL-06, RL-07, RL-11, and zero third-party runtime deps."""
    tree = ast.parse(source, filename=label)
    violations: list[str] = []

    for lineno, target in _resolve_import_targets(tree, "main", is_package=False):
        top_level = target.split(".", maxsplit=1)[0]
        if top_level in FORBIDDEN_IO_MODULES:
            violations.append(
                f"{label}:{lineno}: RL-06 forbidden I/O or persistence module {target!r}"
            )
            continue
        if top_level not in {"astrbot", "core"} and top_level not in STDLIB_MODULES:
            violations.append(
                f"{label}:{lineno}: forbidden third-party runtime dependency {target!r}"
            )

    violations.extend(_check_common_source_rules(tree, label))
    return violations


def find_import_cycles(dependency_graph: Mapping[str, Iterable[str]]) -> list[list[str]]:
    """Detect directed cycles in an internal module dependency graph using DFS."""
    state: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[list[str]] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for neighbor in sorted(dependency_graph.get(node, ())):
            neighbor_state = state.get(neighbor, 0)
            if neighbor_state == 1:
                cycle_start = stack.index(neighbor)
                cycles.append([*stack[cycle_start:], neighbor])
            elif neighbor_state == 0 and neighbor in dependency_graph:
                dfs(neighbor)
        stack.pop()
        state[node] = 2

    for module_name in sorted(dependency_graph):
        if state.get(module_name, 0) == 0:
            dfs(module_name)

    return cycles


def scan_text_for_sensitive_literals(text: str, source_label: str) -> list[str]:
    """Scan text for 32-char hexadecimal OpenIDs and hardcoded host absolute paths."""
    violations: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if _HEX_32_PATTERN.search(line):
            violations.append(
                f"{source_label}:{lineno}: RL-10 detected 32-char hexadecimal literal"
            )
        if _HOST_PATH_PATTERN.search(line):
            violations.append(
                f"{source_label}:{lineno}: RL-10 detected hardcoded host absolute path prefix"
            )
    return violations


def _iter_repo_files_to_sanitize(repo_root: Path = REPO_ROOT) -> list[Path]:
    """Collect source, config, manifest, docs, task, and template files for RL-10 audit."""
    files: list[Path] = []
    explicit_files = (
        repo_root / "metadata.yaml",
        repo_root / "_conf_schema.json",
        repo_root / "pyproject.toml",
        repo_root / "README.md",
        repo_root / "main.py",
    )
    for path in explicit_files:
        if path.is_file():
            files.append(path)

    scan_dirs: tuple[tuple[Path, str], ...] = (
        (repo_root / "core", "*.py"),
        (repo_root / "tests", "*.py"),
        (repo_root / "docs", "*.md"),
        (repo_root / "tasks", "*.md"),
        (repo_root / "templates", "*.md"),
        (repo_root / "templates", "*.json"),
    )
    for directory, glob_pattern in scan_dirs:
        if not directory.is_dir():
            continue
        for candidate in sorted(directory.rglob(glob_pattern)):
            if any(part in _SKIP_DIR_NAMES for part in candidate.parts):
                continue
            if candidate.is_file():
                files.append(candidate)

    return files


# ==============================================================================
# Live Repository Architecture & Contract Guards
# ==============================================================================


def test_core_modules_comply_with_dependency_and_io_boundaries() -> None:
    """Every file under ``core/`` must satisfy RL-01..RL-07, RL-11, and zero runtime_checkable."""
    core_files = sorted(CORE_DIR.rglob("*.py"))
    assert core_files, "Expected at least core/__init__.py to exist"

    all_violations: list[str] = []
    for path in core_files:
        module_name, is_package = _module_name_for_path(path)
        source = path.read_text(encoding="utf-8")
        all_violations.extend(
            validate_core_module_source(source, module_name, is_package=is_package)
        )

    assert not all_violations, "Core boundary violations:\n" + "\n".join(all_violations)


def test_internal_module_dependency_graph_is_acyclic() -> None:
    """Internal module import graph across ``core/`` and ``main.py`` must be a DAG (RL-05)."""
    module_files = sorted(CORE_DIR.rglob("*.py"))
    if MAIN_FILE.is_file():
        module_files.append(MAIN_FILE)

    graph: dict[str, set[str]] = {}
    for path in module_files:
        module_name, is_package = _module_name_for_path(path)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        deps: set[str] = set()
        for _, target in _resolve_import_targets(tree, module_name, is_package=is_package):
            top = target.split(".", maxsplit=1)[0]
            if top == "core":
                deps.add(_normalize_core_module_target(target))
            elif top == "main":
                deps.add("main")
        graph[module_name] = deps

    cycles = find_import_cycles(graph)
    assert not cycles, f"RL-05 cyclic dependencies detected: {cycles}"


def test_main_module_complies_with_host_adapter_boundaries() -> None:
    """When ``main.py`` exists, it must comply with RL-06, RL-07, RL-11, and zero 3rd-party deps."""
    if not MAIN_FILE.is_file():
        return
    violations = validate_main_module_source(MAIN_FILE.read_text(encoding="utf-8"))
    assert not violations, "main.py boundary violations:\n" + "\n".join(violations)


def test_repository_files_pass_sanitization_scan() -> None:
    """All repository source, config, doc, task, and template files must pass RL-10 scan."""
    files = _iter_repo_files_to_sanitize()
    assert files, "Sanitization scan discovered no files"
    assert PLUGIN_CONFIG_EXAMPLE_FILE in files, (
        "Sanitization scan must include templates/plugin_config.example.json"
    )

    all_violations: list[str] = []
    for path in files:
        rel_label = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        all_violations.extend(scan_text_for_sensitive_literals(text, rel_label))

    assert not all_violations, "RL-10 sanitization violations:\n" + "\n".join(all_violations)


def _as_str_object_dict(value: object, label: str) -> dict[str, object]:
    """Narrow an untyped parsed object to ``dict[str, object]`` for strict pyright."""
    assert isinstance(value, Mapping), f"{label} must be a mapping"
    raw_map = cast(Mapping[object, object], value)
    return {str(k): v for k, v in raw_map.items()}


def _as_object_list(value: object, label: str) -> list[object]:
    """Narrow an untyped parsed object to ``list[object]`` for strict pyright."""
    assert isinstance(value, list), f"{label} must be a list"
    return list(cast(list[object], value))


def test_metadata_yaml_contract_and_sanitization() -> None:
    """``metadata.yaml`` must exist, use spaces only, and match docs/02 section 5."""
    assert METADATA_FILE.is_file(), "metadata.yaml is missing"
    raw = METADATA_FILE.read_text(encoding="utf-8")
    assert "\t" not in raw, "metadata.yaml must not contain tab characters"

    loaded: object = yaml.safe_load(raw)
    data = _as_str_object_dict(loaded, "metadata.yaml top-level")
    assert data.get("name") == "astrbot_plugin_group_awareness"
    assert data.get("version") == "v0.2.0"
    assert data.get("author") == "local"
    assert data.get("repo") == ""

    desc = data.get("desc")
    help_text = data.get("help")
    assert isinstance(desc, str) and desc.strip(), "metadata.yaml desc must be a non-empty string"
    assert isinstance(help_text, str) and help_text.strip(), (
        "metadata.yaml help must be a non-empty string"
    )


def test_conf_schema_27_frozen_keys_and_sanitized_defaults() -> None:
    """``_conf_schema.json`` must define the exact 27 frozen keys with sanitized defaults."""
    assert CONF_SCHEMA_FILE.is_file(), "_conf_schema.json is missing"
    raw = CONF_SCHEMA_FILE.read_text(encoding="utf-8")
    loaded: object = json.loads(raw)
    schema = _as_str_object_dict(loaded, "_conf_schema.json top-level")

    expected_keys = set(EXPECTED_CONF_SCHEMA_SPEC.keys())
    actual_keys = set(schema.keys())
    assert actual_keys == expected_keys, (
        f"Schema keys mismatch: missing={sorted(expected_keys - actual_keys)}, "
        f"extra={sorted(actual_keys - expected_keys)}"
    )
    assert len(schema) == 27

    typed_entries: dict[str, dict[str, object]] = {}
    for key, (expected_type, expected_default) in EXPECTED_CONF_SCHEMA_SPEC.items():
        entry_dict = _as_str_object_dict(schema[key], f"Schema entry {key!r}")
        typed_entries[key] = entry_dict

        description = entry_dict.get("description")
        hint = entry_dict.get("hint")
        assert isinstance(description, str) and description.strip(), (
            f"Schema entry {key!r} must have non-empty description"
        )
        assert isinstance(hint, str) and hint.strip(), (
            f"Schema entry {key!r} must have non-empty hint"
        )
        assert entry_dict.get("type") == expected_type, (
            f"Schema entry {key!r} type mismatch: {entry_dict.get('type')!r} != {expected_type!r}"
        )

        actual_default = entry_dict.get("default")
        assert type(actual_default) is type(expected_default), (
            f"Schema entry {key!r} default Python type mismatch: "
            f"{type(actual_default).__name__} != {type(expected_default).__name__}"
        )
        assert actual_default == expected_default, (
            f"Schema entry {key!r} default mismatch: {actual_default!r} != {expected_default!r}"
        )

    assert typed_entries["partner_ids"]["default"] == []
    assert typed_entries["bot_display_name"]["default"] == "助手"
    assert typed_entries["inject_identity_in_private"]["default"] is True
    assert typed_entries["user_profiles_json"]["default"] == "{}"
    assert typed_entries["group_whitelist"]["default"] == []
    assert typed_entries["group_blacklist"]["default"] == []

    assert typed_entries["followup_enable"]["default"] is False
    assert typed_entries["followup_scope"]["default"] == "partner_only"
    assert typed_entries["followup_scope"].get("options") == ["partner_only", "all"]
    assert typed_entries["followup_intent_gate_enable"]["default"] is False
    assert typed_entries["followup_intent_provider_id"]["default"] == ""
    assert typed_entries["followup_intent_provider_id"].get("_special") == "select_provider"
    assert typed_entries["followup_intent_timeout_seconds"]["default"] == 3.0
    assert typed_entries["followup_intent_fallback_allow"]["default"] is False

    profiles_hint = typed_entries["user_profiles_json"]["hint"]
    assert isinstance(profiles_hint, str) and "<KNOWN_USER_1_OPENID>" in profiles_hint
    intent_provider_hint = typed_entries["followup_intent_provider_id"]["hint"]
    assert (
        isinstance(intent_provider_hint, str)
        and "<FAST_INTENT_PROVIDER_ID>" in intent_provider_hint
    )


def test_example_plugin_config_matches_27_schema_keys() -> None:
    """``templates/plugin_config.example.json`` must align with all 27 frozen schema keys."""
    assert PLUGIN_CONFIG_EXAMPLE_FILE.is_file(), "templates/plugin_config.example.json is missing"
    loaded: object = json.loads(PLUGIN_CONFIG_EXAMPLE_FILE.read_text(encoding="utf-8"))
    example = _as_str_object_dict(loaded, "templates/plugin_config.example.json top-level")

    expected_keys = set(EXPECTED_CONF_SCHEMA_SPEC.keys())
    actual_keys = set(example.keys())
    assert actual_keys == expected_keys, (
        f"Example config keys mismatch: missing={sorted(expected_keys - actual_keys)}, "
        f"extra={sorted(actual_keys - expected_keys)}"
    )
    assert len(example) == 27


def test_pyproject_runtime_zero_third_party_dependencies() -> None:
    """``pyproject.toml`` must enforce version 0.2.0, Python >=3.11, and zero runtime deps."""
    assert PYPROJECT_FILE.is_file(), "pyproject.toml is missing"
    data = _as_str_object_dict(
        tomllib.loads(PYPROJECT_FILE.read_text(encoding="utf-8")),
        "pyproject.toml top-level",
    )

    project = _as_str_object_dict(data.get("project"), "pyproject.toml [project]")
    assert project.get("version") == "0.2.0"
    assert project.get("dependencies") == [], "Runtime dependencies must be empty []"

    requires_python = project.get("requires-python")
    assert isinstance(requires_python, str) and "3.11" in requires_python

    dep_groups = _as_str_object_dict(
        data.get("dependency-groups"),
        "pyproject.toml [dependency-groups]",
    )
    dev_deps = _as_object_list(dep_groups.get("dev"), "pyproject.toml dependency-groups.dev")
    dev_joined = " ".join(str(item).lower() for item in dev_deps)
    for required_tool in ("pytest", "ruff", "pyright", "pyyaml"):
        assert required_tool in dev_joined, f"Missing dev dependency: {required_tool}"


# ==============================================================================
# Negative Unit Tests for AST & Sanitization Validators
# ==============================================================================


def test_guard_rejects_astrbot_imports_in_core() -> None:
    """AST validator must block top-level, delayed, TYPE_CHECKING, and dynamic astrbot imports."""
    samples = (
        "import astrbot\n",
        "from astrbot.api import logger\n",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from astrbot.api import star\n",
        "def helper() -> None:\n    import astrbot.core\n",
        "import importlib\nimportlib.import_module('astrbot.api')\n",
    )
    for sample in samples:
        violations = validate_core_module_source(sample, "core.buffer")
        assert violations, f"Expected RL-01 violation for:\n{sample}"
        assert any("RL-01" in msg for msg in violations)


def test_guard_rejects_layering_and_third_party_violations_in_core() -> None:
    """AST validator must reject cross-layer, reverse, main, and third-party imports in core/."""
    bad_cases: tuple[tuple[str, str, str], ...] = (
        ("core.models", "from core.ports import GroupBufferPort\n", "RL-04"),
        ("core.ports", "from core.config import parse_plugin_settings\n", "RL-04"),
        ("core.config", "from core.ports import IdentityLookupPort\n", "RL-04"),
        ("core.formatter", "from core.identity import IdentityResolver\n", "RL-04"),
        ("core.formatter", "from .identity import IdentityResolver\n", "RL-04"),
        ("core.prompt_builder", "from core.buffer import GroupRingBuffer\n", "RL-04"),
        ("core.followup", "from core.buffer import GroupRingBuffer\n", "RL-04"),
        ("core.followup", "from core.config import parse_plugin_settings\n", "RL-04"),
        ("core.followup", "from core.identity import IdentityResolver\n", "RL-04"),
        ("core.followup", "from core.formatter import MessageFormatter\n", "RL-04"),
        ("core.followup", "from core.prompt_builder import PromptBuilder\n", "RL-04"),
        ("core.followup", "import astrbot\n", "RL-01"),
        ("core.followup", "import main\n", "RL-04"),
        ("core.followup", "import httpx\n", "RL-06"),
        ("core.buffer", "import main\n", "RL-04"),
        ("core.identity", "import yaml\n", "third-party"),
    )
    for module_name, source, expected_fragment in bad_cases:
        violations = validate_core_module_source(source, module_name)
        assert violations, f"Expected violation for {module_name}: {source!r}"
        assert any(expected_fragment in msg for msg in violations), violations

    good_cases: tuple[tuple[str, str], ...] = (
        ("core.models", "from dataclasses import dataclass\nfrom typing import Final\n"),
        ("core.ports", "from typing import Protocol\nfrom core.models import SenderIdentity\n"),
        ("core.config", "import json\nfrom .models import PluginSettings\n"),
        (
            "core.identity",
            "from .models import SenderIdentity\nfrom .ports import IdentityLookupPort\n",
        ),
        ("core.buffer", "from collections import deque\nfrom core.models import GroupRecord\n"),
        (
            "core.followup",
            "from collections import OrderedDict\n"
            "from core.models import FollowupDecision\n"
            "from core.ports import FollowupTrackerPort\n",
        ),
        ("core.formatter", "from core.ports import IdentityLookupPort\n"),
        ("core.prompt_builder", "from core.models import PromptBlocks\n"),
    )
    for module_name, source in good_cases:
        assert validate_core_module_source(source, module_name) == []


def test_guard_rejects_forbidden_io_and_runtime_checkable_in_core() -> None:
    """AST validator must block I/O libs, disk writes, and @runtime_checkable in core/."""
    bad_samples: tuple[tuple[str, str], ...] = (
        ("import sqlite3\n", "RL-06"),
        ("import requests\n", "RL-06"),
        ("import httpx\n", "RL-06"),
        ("import aiohttp\n", "RL-06"),
        ("from urllib import request\n", "RL-06"),
        ("with open('cache.txt', 'w', encoding='utf-8') as f:\n    f.write('x')\n", "open()"),
        ("from pathlib import Path\nPath('x').write_text('y')\n", "write_text"),
        (
            "from typing import Protocol, runtime_checkable\n"
            "@runtime_checkable\n"
            "class TextPartLike(Protocol):\n"
            "    text: str\n",
            "runtime_checkable",
        ),
        (
            "import typing\n"
            "@typing.runtime_checkable\n"
            "class TextPartLike(typing.Protocol):\n"
            "    text: str\n",
            "runtime_checkable",
        ),
    )
    for source, expected_fragment in bad_samples:
        violations = validate_core_module_source(source, "core.ports")
        assert violations, f"Expected violation for:\n{source}"
        assert any(expected_fragment in msg for msg in violations), violations


def test_guard_detects_import_cycles() -> None:
    """Cycle detector must identify both direct 2-node and indirect 3-node cycles."""
    acyclic: dict[str, set[str]] = {
        "core.models": set(),
        "core.ports": {"core.models"},
        "core.buffer": {"core.models", "core.ports"},
    }
    assert find_import_cycles(acyclic) == []

    cyclic_two = {
        "core.a": {"core.b"},
        "core.b": {"core.a"},
    }
    assert find_import_cycles(cyclic_two)

    cyclic_three = {
        "core.a": {"core.b"},
        "core.b": {"core.c"},
        "core.c": {"core.a"},
    }
    assert find_import_cycles(cyclic_three)


def test_guard_rejects_main_stop_event_and_host_mutation() -> None:
    """``main.py`` validator must catch stop_event(), host asset mutation, and I/O calls."""
    bad_samples: tuple[tuple[str, str], ...] = (
        ("def on_msg(event):\n    event.stop_event()\n", "stop_event"),
        ("def bad():\n    open('data.txt', 'w')\n", "open()"),
        ("def bad():\n    cfg = 'cmd_config.json'\n    return cfg\n", "cmd_config.json"),
        ("def bad(persona):\n    persona['begin_dialogs'] = []\n", "begin_dialogs"),
        ("import requests\n", "RL-06"),
        ("import yaml\n", "third-party"),
    )
    for source, expected_fragment in bad_samples:
        violations = validate_main_module_source(source)
        assert violations, f"Expected violation for main.py sample:\n{source}"
        assert any(expected_fragment in msg for msg in violations), violations

    valid_main = (
        '"""Host adapter doc mentioning cmd_config.json is not modified."""\n'
        "from astrbot.api import logger\n"
        "from core.models import PluginSettings\n"
        "def ok(text: str) -> str:\n"
        "    return text.replace('a', 'b')\n"
    )
    assert validate_main_module_source(valid_main) == []


def test_sanitization_scanner_detects_32_hex_openid_and_host_paths() -> None:
    """Sanitization scanner must catch dynamically assembled 32-hex IDs and host paths."""
    synthetic_openid = "a1b2c3d4" * 4
    synthetic_opt_path = "/" + "opt" + "/astrbot/data/plugins"
    synthetic_root_path = "/" + "root" + "/.astrbot/config"
    synthetic_home_path = "/" + "home" + "/deploy/astrbot"

    openid_hits = scan_text_for_sensitive_literals(
        f'partner_ids = ["{synthetic_openid}"]\n',
        "synthetic_openid.py",
    )
    assert len(openid_hits) == 1
    assert "32-char hexadecimal" in openid_hits[0]

    for label, host_path in (
        ("opt.md", synthetic_opt_path),
        ("root.md", synthetic_root_path),
        ("home.md", synthetic_home_path),
    ):
        path_hits = scan_text_for_sensitive_literals(f"deploy_dir = {host_path}\n", label)
        assert len(path_hits) == 1
        assert "host absolute path" in path_hits[0]

    clean_sample = (
        'partner_ids = ["test_partner_uid_1"]\n'
        'known_uid = "test_known_uid_1"\n'
        'placeholder = "<PARTNER_OPENID>"\n'
        'plugins_dir = "<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness"\n'
    )
    assert scan_text_for_sensitive_literals(clean_sample, "clean.py") == []
