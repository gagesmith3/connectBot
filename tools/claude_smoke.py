"""Live check that the production request shape works against the real API.

One small conversation: code execution plus a local `echo` tool that code may
call. Prints only whether the key is present, stop reasons, the caller types
seen and cache usage. Never prints a key or any .env value.

    venv\\Scripts\\python.exe tools\\claude_smoke.py --env-file E:/connectBot/.env [--caller code_execution_20260120]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

from src.connectbot.claude_client import CODE_EXECUTION_TOOL, ClaudeClient


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--caller", default=CODE_EXECUTION_TOOL["type"])
    args = parser.parse_args()
    load_dotenv(args.env_file)
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    print("ANTHROPIC_API_KEY", "present" if key else "missing")
    if not key:
        return 1

    import anthropic

    client = ClaudeClient(anthropic.Anthropic(api_key=key), model="claude-opus-5-5", effort="medium")
    tools = [
        {"type": args.caller, "name": "code_execution"},
        {
            "name": "echo",
            "description": "Returns the number it is given.",
            "input_schema": {
                "type": "object",
                "properties": {"n": {"type": "integer"}},
                "required": ["n"],
                "additionalProperties": False,
            },
            "allowed_callers": ["direct", args.caller],
        },
    ]
    system = [{"type": "text", "text": "You are a test harness. Follow the instruction exactly."}]
    messages: list = [
        {
            "role": "user",
            "content": "Using code execution, call the echo tool with n=2 and with n=3 from inside your code, "
            "then print the sum. Reply with the sum only.",
        }
    ]
    container = None
    callers: list[str] = []
    for _ in range(8):
        reply = client.create(system=system, tools=tools, messages=messages, container=container)
        if getattr(reply, "container", None):
            container = reply.container.id
        messages.append({"role": "assistant", "content": reply.content})
        usage = reply.usage
        print(
            "stop_reason",
            reply.stop_reason,
            "cache_read",
            getattr(usage, "cache_read_input_tokens", None),
            "cache_write",
            getattr(usage, "cache_creation_input_tokens", None),
        )
        uses = [b for b in reply.content if b.type == "tool_use"]
        if reply.stop_reason == "pause_turn":
            continue
        if not uses:
            break
        results = []
        for block in uses:
            caller = getattr(getattr(block, "caller", None), "type", "direct")
            callers.append(caller)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(block.input["n"])})
        messages.append({"role": "user", "content": results})
    print("callers", sorted(set(callers)))
    print("programmatic", any(c != "direct" for c in callers))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
