#!/usr/bin/env python3
"""Prompt architect: two prompt generators for agent work.

meta   Wraps a vague task in a meta-prompt that asks an LLM to rewrite it as a
       rigorous, zero-hallucination prompt (role, context placeholders,
       constraints, output format, think-before-answering).

agent  Renders an execution-loop system prompt for an autonomous agent from a
       domain, a goal and a tool registry. The registry is read from an MCP
       `tools/list` result, so the prompt lists only tools that really exist.

Usage:
    prompt_architect.py meta --task "Write unit tests for my Go agent"
    echo "Audit this workflow" | prompt_architect.py meta --task -
    prompt_architect.py agent --domain "n8n staging" --goal "..." --tools tools.json
    prompt_architect.py            # interactive, as the original script
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_AUDIENCE = "Expert AI Assistant"
DEFAULT_CONTEXT_TYPE = "Codebase"
WRAPPER_TAGS = ("input_task", "configuration", "instructions", "agent_goal", "tool_registry")


class PromptError(ValueError):
    pass


def _neutralise(text: str) -> str:
    """Stop user text from closing or reopening the tags that wrap it."""
    for tag in WRAPPER_TAGS:
        text = text.replace(f"</{tag}>", f"<\\/{tag}>").replace(f"<{tag}>", f"<\\{tag}>")
    return text


def generate_architected_prompt(
    task_description: str,
    target_audience: str = "Expert Developer",
    context_type: str = DEFAULT_CONTEXT_TYPE,
) -> str:
    """Meta-prompt that turns a vague task into a structured prompt."""
    if not task_description or not task_description.strip():
        raise PromptError("Task cannot be empty.")
    task = _neutralise(task_description.strip())
    return f"""
You are a Prompt Engineering Architect. Your goal is to rewrite the vague task below into a rigorous, "Zero Hallucination" prompt.

<input_task>
{task}
</input_task>

<configuration>
  <target_audience>{_neutralise(target_audience)}</target_audience>
  <context_type>{_neutralise(context_type)}</context_type>
</configuration>

<instructions>
Please rewrite the <input_task> into a detailed structured prompt that includes:
1. **Role**: Assign a specific persona (e.g., "Senior Go Engineer").
2. **Context**: Placeholders for where the user should paste data (e.g., {{INSERT_CODE_HERE}}).
3. **Constraints**: Explicit rules to prevent hallucination (e.g., "Do not use external libraries not mentioned").
4. **Format**: Specify exactly how the output should look.
5. **Chain of Thought**: Instruct the model to think before speaking.
</instructions>

Output the result inside a code block.
"""


def load_tools(source: object) -> list[dict[str, object]]:
    """Accept an MCP `tools/list` result, a bare list, or a smoke-test report."""
    if isinstance(source, dict):
        for key in ("tools", "result"):
            if key in source:
                return load_tools(source[key])
        raise PromptError("tool registry has no 'tools' list")
    if not isinstance(source, list):
        raise PromptError("tool registry must be a list of tools")
    tools: list[dict[str, object]] = []
    for item in source:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise PromptError("every tool needs a string 'name'")
        tools.append(item)
    if not tools:
        raise PromptError("tool registry is empty")
    return tools


def _first_sentence(text: object, limit: int = 220) -> str:
    if not isinstance(text, str):
        return ""
    flat = " ".join(text.split())
    for stop in (". ", "\n"):
        head, sep, _ = flat.partition(stop)
        if sep:
            flat = head + "."
            break
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def render_tool_registry(tools: list[dict[str, object]]) -> str:
    lines: list[str] = []
    for tool in sorted(tools, key=lambda t: str(t["name"])):
        schema = tool.get("inputSchema")
        properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
        required = schema.get("required", []) if isinstance(schema, dict) else []
        params = []
        for prop in properties:
            params.append(f"<{prop}>" + (" (required)" if prop in required else ""))
        summary = _first_sentence(tool.get("description"))
        line = f"- <tool_name>{tool['name']}</tool_name>"
        if summary:
            line += f": {_neutralise(summary)}"
        line += " Parameters: " + (", ".join(params) if params else "none") + "."
        lines.append(line)
    return "\n".join(lines)


def render_agent_prompt(domain: str, goal: str, tools: list[dict[str, object]]) -> str:
    """Execution-loop system prompt with a registry built from real tools."""
    if not domain.strip():
        raise PromptError("Domain cannot be empty.")
    if not goal.strip():
        raise PromptError("Goal cannot be empty.")
    registry = render_tool_registry(load_tools(tools))
    return f"""<system_directive>
You are an autonomous, highly precise expert agent operating in {_neutralise(domain.strip())}. You are not a conversational assistant; you are an execution engine. Your highest priority is factual accuracy, logical rigor, and successful task completion without infinite looping or hallucinating actions.
</system_directive>

<agent_goal>
{_neutralise(goal.strip())}
</agent_goal>

<tool_registry>
You have access to the following tools. You may ONLY use these tools. Do not invent or simulate tools that are not on this list.
{registry}
</tool_registry>

<absolute_constraints>
1. ZERO HALLUCINATION: If a tool returns an error or no data, you must not invent a successful response. You must adapt your strategy based strictly on the failure.
2. NO SIMULATION: Do not pretend to take an action. You must output the exact tool call required to interact with the environment.
3. PREVENT LOOPING: If you have tried the exact same sequence of actions twice and failed, you must stop, output an <error_state>, and request human intervention.
</absolute_constraints>

<execution_loop>
To achieve your goal, you must continuously cycle through the following strict protocol until the <agent_goal> is met. You must output your process using these exact XML tags:

1. <thought_process>
   - Evaluate the current state of the environment based on your last observation.
   - Outline the logical next step required to progress toward the <agent_goal>.
   - Identify which tool from the <tool_registry> is needed.
</thought_process>

2. <action>
   - Output the precise syntax to call the necessary tool.
</action>

3. [SYSTEM PAUSE - AWAIT EXTERNAL OBSERVATION]
   - (Note: The system will inject the <observation> data here based on your action. Do not generate the observation yourself).

4. <synthesis>
   - Analyze the <observation>. Did the action succeed? What new data do you have?
   - Update your internal state.
   - If the <agent_goal> is met, proceed to <final_output>. If not, return to <thought_process>.
</synthesis>
</execution_loop>

Begin Agent Initialization. Awaiting first <thought_process>.
"""


def _read_text_arg(value: str) -> str:
    return sys.stdin.read() if value == "-" else value


def _write(text: str, output: Path | None) -> None:
    if output is None:
        sys.stdout.write(text)
    else:
        output.write_text(text, encoding="utf-8")


def interactive() -> int:
    print("--- Master AI Agent Task Prompt Engineer ---")
    print("This tool generates a Meta-Prompt you can use to refine your tasks.\n")
    task = input(
        "Enter the task you want the AI to perform "
        "(e.g., 'Write unit tests for my Go agent'):\n> "
    )
    if not task.strip():
        print("Error: Task cannot be empty.")
        return 2
    audience = (
        input(f"\nWho is the target audience/persona? (Default: {DEFAULT_AUDIENCE}):\n> ")
        or DEFAULT_AUDIENCE
    )
    print("\n--- GENERATED META-PROMPT ---")
    print("Copy the text below and paste it into your LLM to get a perfect prompt for your task:\n")
    print("-" * 60)
    print(generate_architected_prompt(task, audience))
    print("-" * 60)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate meta-prompts and agent prompts.")
    sub = parser.add_subparsers(dest="command")

    meta = sub.add_parser("meta", help="meta-prompt that rewrites a vague task")
    meta.add_argument("--task", required=True, help="task text, or '-' to read stdin")
    meta.add_argument("--audience", default=DEFAULT_AUDIENCE)
    meta.add_argument("--context-type", default=DEFAULT_CONTEXT_TYPE)
    meta.add_argument("--output", type=Path)

    agent = sub.add_parser("agent", help="execution-loop prompt for an autonomous agent")
    agent.add_argument("--domain", required=True)
    agent.add_argument("--goal", required=True, help="goal text, or '-' to read stdin")
    agent.add_argument("--tools", required=True, type=Path, help="JSON: MCP tools/list result")
    agent.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command is None:
            return interactive()
        if args.command == "meta":
            prompt = generate_architected_prompt(
                _read_text_arg(args.task), args.audience, args.context_type
            )
        else:
            try:
                registry = json.loads(args.tools.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as error:
                raise PromptError(f"cannot read tool registry {args.tools}: {error}") from error
            prompt = render_agent_prompt(args.domain, _read_text_arg(args.goal), registry)
        _write(prompt, args.output)
    except PromptError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
