#!/usr/bin/env python3
"""Search the pinned n8n workflow corpora for templates to start from.

Walks one or more folders of exported n8n workflow JSON (Zie619/n8n-workflows,
awesome-n8n-templates, n8n-ai-automations) and ranks workflows against a
query. Only names, node types and triggers are printed: workflow files are
third-party data, so node parameters, prompts and notes are never echoed.

Usage:
    corpus_search.py "slack webhook" [--node slack] [--trigger webhook]
                     [--root DIR ...] [--limit 10] [--json]

With no --root, every folder under agent-ops/.vendor/ is searched.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_VENDOR = Path(__file__).resolve().parent.parent / ".vendor"
SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv"})
MAX_FILE_BYTES = 5_000_000
TRIGGER_HINTS = ("trigger", "webhook", "cron", "schedule", "form", "chat")
WORD_RE = re.compile(r"[a-z0-9]+")


@dataclass
class Workflow:
    path: str
    name: str
    node_count: int
    node_types: list[str]
    triggers: list[str]
    score: float = 0.0


def short_type(node_type: str) -> str:
    """'n8n-nodes-base.slack' -> 'slack'; '@n8n/n8n-nodes-langchain.agent' -> 'agent'."""
    return node_type.rsplit(".", 1)[-1]


def is_trigger(node_type: str) -> bool:
    lowered = short_type(node_type).lower()
    return any(hint in lowered for hint in TRIGGER_HINTS)


def parse_workflow(path: Path) -> Workflow | None:
    """Return a summary when the file is an n8n workflow export, else None."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        return None
    nodes = data.get("nodes")
    if not isinstance(nodes, list) or not isinstance(data.get("connections", {}), dict):
        return None
    types = sorted(
        {node["type"] for node in nodes if isinstance(node, dict) and isinstance(node.get("type"), str)}
    )
    if not types:
        return None
    name = data.get("name")
    return Workflow(
        path=str(path),
        name=name if isinstance(name, str) and name.strip() else path.stem,
        node_count=len(nodes),
        node_types=[short_type(t) for t in types],
        triggers=[short_type(t) for t in types if is_trigger(t)],
    )


def iter_workflow_files(roots: list[Path]):
    for root in roots:
        if root.is_file():
            if root.suffix == ".json":
                yield root
            continue
        stack = [root]
        while stack:
            current = stack.pop()
            try:
                entries = sorted(current.iterdir())
            except OSError:
                continue
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if entry.name not in SKIP_DIRS:
                        stack.append(entry)
                elif entry.suffix == ".json":
                    yield entry


def tokenise(text: str) -> list[str]:
    return WORD_RE.findall(text.lower())


def score(workflow: Workflow, terms: list[str]) -> float:
    """Name hits weigh most, then node types, then the file path."""
    if not terms:
        return 1.0
    name_tokens = set(tokenise(workflow.name))
    type_tokens = {token for t in workflow.node_types for token in tokenise(t)}
    path_tokens = set(tokenise(workflow.path))
    total = 0.0
    for term in terms:
        hit = 0.0
        if term in name_tokens:
            hit = 3.0
        elif any(term in token for token in name_tokens):
            hit = 1.5
        if term in type_tokens:
            hit += 2.0
        elif any(term in token for token in type_tokens):
            hit += 1.0
        if hit == 0.0 and term in path_tokens:
            hit = 0.5
        if hit == 0.0:
            return 0.0  # every query term has to match somewhere
        total += hit
    return total


def search(
    roots: list[Path],
    query: str,
    node: list[str] | None = None,
    trigger: str | None = None,
    limit: int = 10,
) -> list[Workflow]:
    terms = tokenise(query)
    wanted_nodes = [n.lower() for n in node or []]
    wanted_trigger = trigger.lower() if trigger else None
    matches: list[Workflow] = []
    for path in iter_workflow_files(roots):
        workflow = parse_workflow(path)
        if workflow is None:
            continue
        lowered_types = [t.lower() for t in workflow.node_types]
        if any(not any(w in t for t in lowered_types) for w in wanted_nodes):
            continue
        if wanted_trigger and not any(wanted_trigger in t.lower() for t in workflow.triggers):
            continue
        workflow.score = score(workflow, terms)
        if workflow.score > 0:
            matches.append(workflow)
    matches.sort(key=lambda w: (-w.score, w.node_count, w.path))
    return matches[: max(limit, 0)]


def default_roots() -> list[Path]:
    if not DEFAULT_VENDOR.is_dir():
        return []
    return sorted(child for child in DEFAULT_VENDOR.iterdir() if child.is_dir())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Search n8n workflow corpora.")
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("--root", action="append", type=Path, help="folder or file to search")
    parser.add_argument("--node", action="append", help="require a node type containing this text")
    parser.add_argument("--trigger", help="require a trigger type containing this text")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    roots = args.root or default_roots()
    if not roots:
        print(
            "error: no corpus found. Run agent-ops/scripts/bootstrap.sh or pass --root.",
            file=sys.stderr,
        )
        return 2
    missing = [str(root) for root in roots if not root.exists()]
    if missing:
        print("error: not found: " + ", ".join(missing), file=sys.stderr)
        return 2

    results = search(roots, args.query, args.node, args.trigger, args.limit)
    if args.json:
        print(json.dumps([asdict(w) for w in results], indent=2))
    elif not results:
        print("no matching workflows")
    else:
        for w in results:
            triggers = ", ".join(w.triggers) or "none"
            print(f"{w.score:5.1f}  {w.name}  [{w.node_count} nodes; trigger: {triggers}]")
            print(f"       {w.path}")
            print(f"       nodes: {', '.join(w.node_types)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
