#!/usr/bin/env python3
"""
mcp/server.py — ContextSlice MCP Server

Exposes ctxslice as an MCP tool so Claude (and any MCP-compatible agent)
can call it automatically before working on a task.

The agent calls `ctxslice_run` with a task description and optional file.
The server runs the pipeline and returns the .ctxslice.md content directly
— no manual file attachment needed.

Usage:
    python mcp/server.py

MCP config (add to claude_desktop_config.json or mcp_config.json):
    {
      "mcpServers": {
        "contextslice": {
          "command": "python",
          "args": ["/path/to/ContextSlice/mcp/server.py"],
          "env": {}
        }
      }
    }
"""
from __future__ import annotations

import json
import subprocess
import sys
import os
from pathlib import Path

# MCP uses stdio transport — read from stdin, write to stdout
# Protocol: JSON-RPC 2.0

def send(obj: dict):
    line = json.dumps(obj) + "\n"
    sys.stdout.write(line)
    sys.stdout.flush()

def send_error(id, code: int, message: str):
    send({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}})

def send_result(id, result: dict):
    send({"jsonrpc": "2.0", "id": id, "result": result})


# ── Tool definitions ──────────────────────────────────────────────────────────

TOOLS = [
    {
        "name": "ctxslice_run",
        "description": (
            "ALWAYS call this tool first before working on any coding task. "
            "Runs ContextSlice to pre-filter the codebase and returns only the "
            "relevant code chunks for the given task. Read the returned context "
            "before writing any code, making any edits, or answering questions "
            "about the codebase. This tool runs locally — no data leaves the machine."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Natural language description of the task. E.g. 'add pagination to UserList' or 'fix JWT token refresh'. Use the user's exact words."
                },
                "file": {
                    "type": "string",
                    "description": "Path to the file most relevant to the task, relative to repo root. E.g. 'src/components/UserList.tsx'. Omit if unknown."
                },
                "repo": {
                    "type": "string",
                    "description": "Absolute path to the repo root. Defaults to current working directory."
                },
                "tokens": {
                    "type": "integer",
                    "description": "Token budget for output context. Default: 40000. Increase for complex cross-module tasks.",
                    "default": 40000
                }
            },
            "required": ["task"]
        }
    },
    {
        "name": "ctxslice_index",
        "description": (
            "Pre-builds or updates the ContextSlice vector index for a repository. "
            "Call this when working in a repo for the first time, or after a large "
            "refactor. Not needed before every task — ctxslice_run handles incremental updates."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Absolute path to the repo root. Defaults to current working directory."
                },
                "force": {
                    "type": "boolean",
                    "description": "Wipe and rebuild the index from scratch. Use after large refactors or file moves.",
                    "default": False
                }
            }
        }
    },
    {
        "name": "ctxslice_stats",
        "description": "Returns index stats for a repository — chunk count, index status, location.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {
                    "type": "string",
                    "description": "Absolute path to the repo root. Defaults to current working directory."
                }
            }
        }
    }
]


# ── Tool handlers ─────────────────────────────────────────────────────────────

def handle_ctxslice_run(args: dict) -> dict:
    task = args.get("task", "").strip()
    if not task:
        return {"error": "task is required"}

    file_path = args.get("file")
    repo = args.get("repo") or os.getcwd()
    tokens = args.get("tokens", 40000)

    cmd = ["ctxslice", "run", task, "--repo", repo, "--tokens", str(tokens)]
    if file_path:
        # Resolve relative to repo root if not absolute
        fp = Path(file_path)
        if not fp.is_absolute():
            fp = Path(repo) / fp
        cmd += ["--file", str(fp)]

    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=repo,
    )

    if result.returncode != 0:
        return {
            "error": f"ctxslice exited with code {result.returncode}",
            "stderr": result.stderr.strip(),
            "stdout": result.stdout.strip(),
        }

    # Read the output file
    output_file = Path(repo) / ".ctxslice.md"
    if not output_file.exists():
        return {"error": ".ctxslice.md was not created. Check that ctxslice is installed."}

    content = output_file.read_text(encoding="utf-8")

    return {
        "context": content,
        "output_file": str(output_file),
        "cli_output": result.stdout.strip(),
        "instruction": (
            "Use the context above to answer the task. "
            "HIGH RELEVANCE chunks are your primary working surface. "
            "MEDIUM RELEVANCE chunks are supporting context. "
            "DEPENDENCY SURFACE is for type/interface reference only. "
            "Do not read files outside what is referenced here unless you hit a concrete blocker."
        )
    }


def handle_ctxslice_index(args: dict) -> dict:
    repo = args.get("repo") or os.getcwd()
    force = args.get("force", False)

    cmd = ["ctxslice", "index", "--repo", repo]
    if force:
        cmd.append("--force")

    result = subprocess.run(cmd, capture_output=True, text=True, cwd=repo)

    return {
        "success": result.returncode == 0,
        "output": result.stdout.strip(),
        "error": result.stderr.strip() if result.returncode != 0 else None,
    }


def handle_ctxslice_stats(args: dict) -> dict:
    repo = args.get("repo") or os.getcwd()

    result = subprocess.run(
        ["ctxslice", "stats", "--repo", repo],
        capture_output=True,
        text=True,
        cwd=repo,
    )

    return {
        "success": result.returncode == 0,
        "output": result.stdout.strip(),
    }


HANDLERS = {
    "ctxslice_run": handle_ctxslice_run,
    "ctxslice_index": handle_ctxslice_index,
    "ctxslice_stats": handle_ctxslice_stats,
}


# ── MCP protocol loop ─────────────────────────────────────────────────────────

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params", {})

        # ── Lifecycle ──
        if method == "initialize":
            send_result(req_id, {
                "protocolVersion": "2024-11-05",
                "serverInfo": {
                    "name": "contextslice",
                    "version": "0.2.0",
                },
                "capabilities": {
                    "tools": {}
                }
            })

        elif method == "tools/list":
            send_result(req_id, {"tools": TOOLS})

        elif method == "tools/call":
            tool_name = params.get("name")
            tool_args = params.get("arguments", {})

            handler = HANDLERS.get(tool_name)
            if not handler:
                send_error(req_id, -32601, f"Unknown tool: {tool_name}")
                continue

            try:
                result = handler(tool_args)
                send_result(req_id, {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, indent=2)
                        }
                    ]
                })
            except Exception as e:
                send_error(req_id, -32603, f"Tool execution error: {str(e)}")

        elif method == "notifications/initialized":
            pass  # no response needed

        else:
            if req_id is not None:
                send_error(req_id, -32601, f"Method not found: {method}")


if __name__ == "__main__":
    main()
