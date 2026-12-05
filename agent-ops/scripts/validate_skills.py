#!/usr/bin/env python3
"""Validate Agent Skill folders against the agentskills.io specification.

Checks the rules published at https://agentskills.io/specification:
  name           required, 1-64 chars, lowercase letters, digits and single
                 hyphens, no leading or trailing hyphen, equal to the parent
                 directory name
  description    required, 1-1024 chars
  compatibility  optional, 1-500 chars
  metadata       optional, mapping of string -> string
  license / allowed-tools  optional strings
  SKILL.md body  recommended under 500 lines (warning)

Two cases are warnings here, so that a catalogue can be surveyed without every
host-specific skill failing. `--strict` turns both into failures:
  - fields outside the specification (host extensions such as Claude Code's
    `argument-hint`); the reference validator `skills-ref` rejects these
  - metadata values that are not strings; `skills-ref` converts them

Usage:
    validate_skills.py [--json] [--strict] <path> [<path> ...]

Each path is a skill folder (contains SKILL.md) or a folder of skill folders.
Exit status is 1 when any skill has an error (or a warning with --strict).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path



def is_valid_name(name: str) -> bool:
    """Same rule as skills-ref: lowercase letters or digits in any script, single hyphens."""
    return (
        bool(name)
        and name == name.lower()
        and not name.startswith("-")
        and not name.endswith("-")
        and "--" not in name
        and all(char.isalnum() or char == "-" for char in name)
    )

SPEC_FIELDS = ("name", "description", "license", "compatibility", "metadata", "allowed-tools")
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_COMPATIBILITY = 500
MAX_BODY_LINES = 500


class FrontmatterError(ValueError):
    pass


@dataclass
class Result:
    path: str
    name: str | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def split_frontmatter(text: str) -> tuple[str, str]:
    """Return (frontmatter, body). Raises FrontmatterError when absent."""
    lines = text.lstrip("﻿").splitlines()
    if not lines or lines[0].strip() != "---":
        raise FrontmatterError("SKILL.md must start with a '---' frontmatter line")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :])
    raise FrontmatterError("frontmatter is not closed with a '---' line")


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_frontmatter_minimal(frontmatter: str) -> dict[str, object]:
    """Small YAML subset: scalars, block scalars (| and >) and one nested map.

    Used only when PyYAML is not installed, so the validator has no hard
    dependency. Lists and deeper nesting are kept as raw text.
    """
    data: dict[str, object] = {}
    lines = frontmatter.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t":
            raise FrontmatterError(f"unexpected indentation: {line!r}")
        key, sep, rest = line.partition(":")
        if not sep:
            raise FrontmatterError(f"expected 'key: value', got {line!r}")
        key, rest = key.strip(), rest.strip()
        block: list[str] = []
        while index < len(lines) and (not lines[index].strip() or lines[index][0] in " \t"):
            block.append(lines[index])
            index += 1
        if rest[:1] in ("|", ">"):
            parts = [part.strip() for part in block]
            joiner = "\n" if rest[0] == "|" else " "
            data[key] = joiner.join(part for part in parts if part or rest[0] == "|").strip()
        elif rest:
            data[key] = _unquote(rest)
        elif block:
            nested: dict[str, object] = {}
            for part in block:
                if not part.strip():
                    continue
                sub_key, sub_sep, sub_value = part.strip().partition(":")
                if not sub_sep:
                    data[key] = "\n".join(block)
                    break
                nested[sub_key.strip()] = _unquote(sub_value.strip())
            else:
                data[key] = nested
        else:
            data[key] = ""
    return data


def parse_frontmatter(frontmatter: str) -> dict[str, object]:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return parse_frontmatter_minimal(frontmatter)
    try:
        loaded = yaml.safe_load(frontmatter)
    except yaml.YAMLError as error:
        raise FrontmatterError(f"invalid YAML: {error}") from error
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise FrontmatterError("frontmatter must be a mapping")
    return {str(key): value for key, value in loaded.items()}


def check_fields(data: dict[str, object], dir_name: str, body: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    name = data.get("name")
    if name is None or name == "":
        errors.append("missing required field: name")
    elif not isinstance(name, str):
        errors.append("name must be a string")
    else:
        if len(name) > MAX_NAME:
            errors.append(f"name is {len(name)} characters; the limit is {MAX_NAME}")
        if not is_valid_name(name):
            errors.append(
                f"name {name!r} must use only lowercase letters, digits and single hyphens, "
                "and must not start or end with a hyphen"
            )
        if name != dir_name:
            errors.append(f"name {name!r} must match the directory name {dir_name!r}")

    description = data.get("description")
    if description is None or (isinstance(description, str) and not description.strip()):
        errors.append("missing required field: description")
    elif not isinstance(description, str):
        errors.append("description must be a string")
    elif len(description) > MAX_DESCRIPTION:
        errors.append(
            f"description is {len(description)} characters; the limit is {MAX_DESCRIPTION}"
        )

    compatibility = data.get("compatibility")
    if compatibility is not None:
        if not isinstance(compatibility, str) or not compatibility.strip():
            errors.append("compatibility must be a non-empty string when present")
        elif len(compatibility) > MAX_COMPATIBILITY:
            errors.append(
                f"compatibility is {len(compatibility)} characters; "
                f"the limit is {MAX_COMPATIBILITY}"
            )

    metadata = data.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, dict):
            errors.append("metadata must be a mapping")
        else:
            for key, value in metadata.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    warnings.append(f"metadata.{key} is not a string")

    for optional in ("license", "allowed-tools"):
        value = data.get(optional)
        if value is not None and not isinstance(value, str):
            errors.append(f"{optional} must be a string")

    extensions = sorted(key for key in data if key not in SPEC_FIELDS)
    if extensions:
        warnings.append("fields outside the specification: " + ", ".join(extensions))

    body_lines = len(body.splitlines())
    if body_lines > MAX_BODY_LINES:
        warnings.append(
            f"SKILL.md body is {body_lines} lines; the specification recommends "
            f"under {MAX_BODY_LINES}"
        )
    return errors, warnings


def validate_skill(skill_dir: Path) -> Result:
    result = Result(path=str(skill_dir))
    skill_file = skill_dir / "SKILL.md"
    if not skill_file.is_file():
        result.errors.append("SKILL.md not found")
        return result
    try:
        text = skill_file.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        result.errors.append("SKILL.md is not valid UTF-8")
        return result
    try:
        frontmatter, body = split_frontmatter(text)
        data = parse_frontmatter(frontmatter)
    except FrontmatterError as error:
        result.errors.append(str(error))
        return result
    name = data.get("name")
    result.name = name if isinstance(name, str) else None
    result.errors, result.warnings = check_fields(data, skill_dir.resolve().name, body)
    return result


def discover(path: Path) -> list[Path]:
    """A path is one skill, or a folder whose children are skills."""
    if (path / "SKILL.md").is_file():
        return [path]
    if not path.is_dir():
        return []
    return sorted(child for child in path.iterdir() if (child / "SKILL.md").is_file())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Agent Skill folders.")
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--json", action="store_true", help="print machine-readable results")
    parser.add_argument("--strict", action="store_true", help="treat warnings as failures")
    args = parser.parse_args(argv)

    results: list[Result] = []
    missing: list[str] = []
    for path in args.paths:
        skills = discover(path)
        if not skills:
            missing.append(str(path))
        results.extend(validate_skill(skill) for skill in skills)

    failed = [r for r in results if r.errors or (args.strict and r.warnings)]
    if args.json:
        print(
            json.dumps(
                {
                    "checked": len(results),
                    "failed": len(failed),
                    "no_skills_found": missing,
                    "results": [
                        {
                            "path": r.path,
                            "name": r.name,
                            "ok": r.ok,
                            "errors": r.errors,
                            "warnings": r.warnings,
                        }
                        for r in results
                    ],
                },
                indent=2,
            )
        )
    else:
        for r in results:
            print(f"{'PASS' if r.ok else 'FAIL'}  {r.path}")
            for message in r.errors:
                print(f"      error: {message}")
            for message in r.warnings:
                print(f"      warning: {message}")
        for path in missing:
            print(f"FAIL  {path}\n      error: no skill found (no SKILL.md here or one level down)")
        print(f"\n{len(results) - len(failed)} passed, {len(failed)} failed, {len(results)} checked")
    return 1 if failed or missing else 0


if __name__ == "__main__":
    sys.exit(main())
