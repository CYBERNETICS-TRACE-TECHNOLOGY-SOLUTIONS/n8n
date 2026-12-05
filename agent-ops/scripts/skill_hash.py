#!/usr/bin/env python3
"""Content hash for an Agent Skill folder.

Implements the `computedHash` algorithm documented in the vercel-labs/skills
README ("Lock File Content Hash"), so a skill reviewed once can be recognised
byte-for-byte later, with or without the `skills` CLI installed.

Usage:
    skill_hash.py <skill-dir> [<skill-dir> ...]
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

EXCLUDED_DIRS = frozenset({".git", "__pycache__", "__pypackages__"})
EXCLUDED_FILES = frozenset({"metadata.json"})


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def collect_files(skill_dir: Path) -> dict[str, bytes]:
    """Map of POSIX relative path -> normalised content for every hashed file.

    A symlink counts as the file or folder it points to. A symlink that is
    broken, loops, or resolves outside the skill folder is left out.
    """
    root = skill_dir.resolve()
    files: dict[str, bytes] = {}

    def walk(directory: Path, rel_parts: tuple[str, ...], ancestors: frozenset[Path]) -> None:
        try:
            real = directory.resolve(strict=True)
        except (OSError, RuntimeError):
            return
        if real in ancestors or not _is_inside(real, root):
            return
        for entry in sorted(os.scandir(directory), key=lambda e: e.name):
            path = Path(entry.path)
            try:
                target = path.resolve(strict=True)
            except (OSError, RuntimeError):
                continue  # broken or looping symlink
            if not _is_inside(target, root):
                continue
            if target.is_dir():
                if entry.name in EXCLUDED_DIRS:
                    continue
                walk(path, (*rel_parts, entry.name), ancestors | {real})
            elif target.is_file():
                if entry.name in EXCLUDED_FILES:
                    continue
                content = target.read_bytes()
                if b"\x00" not in content:  # text file: normalise line endings
                    content = content.replace(b"\r\n", b"\n")
                files["/".join((*rel_parts, entry.name))] = content

    walk(skill_dir, (), frozenset())
    return files


def hash_files(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for rel_path in sorted(files, key=lambda p: p.encode("utf-8")):
        content = files[rel_path]
        digest.update(rel_path.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(len(content)).encode("ascii"))
        digest.update(b"\x00")
        digest.update(content)
    return digest.hexdigest()


def compute_hash(skill_dir: Path | str) -> str:
    return hash_files(collect_files(Path(skill_dir)))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    status = 0
    for arg in argv[1:]:
        path = Path(arg)
        if not path.is_dir():
            print(f"error: not a directory: {arg}", file=sys.stderr)
            status = 1
            continue
        print(f"{compute_hash(path)}  {arg}")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
