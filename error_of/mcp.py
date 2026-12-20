"""Zero-dependency MCP (Model Context Protocol) server over stdio.

Exposes error-of to AI coding agents (Claude Code, Cursor, OpenCode):
  - observe_run: run a command, classify boundary/side, log to cases.jsonl
  - walk_step:   O(1) 3-point cycle/drift detector (k = (e_now + e_prev) / e_last)
  - search_cases: query prior boundary observations
"""
import json
import shlex
import sys

from . import core
from . import walk

_WALKS: dict[str, walk.Walk] = {}

TOOLS = [
    {
        "name": "observe_run",
        "description": (
            "Run a shell command and return structured boundary classification "
            "(class, boundary, assumption, invariant, directional side, and "
            "suggested transformations) instead of raw stack-trace guesswork."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Command to execute"},
                "timeout": {"type": "number", "description": "Optional timeout in seconds"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "walk_step",
        "description": (
            "Feed a signed error metric from an iterative fix/optimization loop. "
            "Detects cycling (|k|<2), stalling/drifting (k=+2), or geometric "
            "convergence/divergence from only the last two errors (O(1) memory)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "walk_id": {"type": "string", "description": "Identifier for this retry loop"},
                "error": {"type": "number", "description": "Signed error (0 = arrived)"},
            },
            "required": ["walk_id", "error"],
        },
    },
    {
        "name": "search_cases",
        "description": "Search past boundary observations stored in ~/.error-of/cases.jsonl.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword, class, or boundary text"},
            },
            "required": ["query"],
        },
    },
]


def _call_tool(name: str, args: dict) -> str:
    if name == "observe_run":
        argv = shlex.split(args["command"])
        cap = core.capture(argv, timeout=args.get("timeout"))
        case = core.build_case(cap)
        core.store(case)
        summary = {
            "id": case["id"],
            "status": case["status"],
            "exit_code": case["exit_code"],
            "side": case["side"],
            "signature": case["signature"],
            "seen_before": case["seen_before"],
            "observations": case["observations"],
            "inferences": case["inferences"],
            "stderr_tail": case["stderr"][-1500:],
        }
        return json.dumps(summary, indent=2)

    if name == "walk_step":
        wid = args["walk_id"]
        w = _WALKS.setdefault(wid, walk.Walk())
        diag = w.step(float(args["error"]))
        diag["walk_id"] = wid
        diag["summary"] = walk.describe(diag)
        if diag["state"] in ("cycling", "stuck", "diverging"):
            diag["advice"] = "STOP current retry strategy; representation or step rule is trapped."
        return json.dumps(diag, indent=2)

    if name == "search_cases":
        q = args["query"].lower()
        hits = []
        for c in core.load_cases():
            blob = json.dumps(c["observations"] + c["inferences"]).lower() + c["stderr"].lower()
            if q in blob:
                hits.append({
                    "id": c["id"],
                    "time": c["time"],
                    "status": c["status"],
                    "side": c["side"],
                    "command": " ".join(c["command"]),
                    "inferences": [h["class"] + ": " + h["boundary"] for h in c["inferences"]],
                })
        return json.dumps(hits[-20:], indent=2)

    raise ValueError(f"Unknown tool: {name}")


def serve() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "notifications/initialized":
            continue
        if method == "initialize":
            res = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "error-of", "version": "0.3.0"},
            }
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                text = _call_tool(params["name"], params.get("arguments") or {})
                res = {"content": [{"type": "text", "text": text}]}
            except Exception as e:
                res = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        elif req_id is not None:
            out = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
            continue
        else:
            continue

        if req_id is not None:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}) + "\n")
            sys.stdout.flush()
    return 0
