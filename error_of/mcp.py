"""Zero-dependency MCP (Model Context Protocol) server over stdio.

Exposes error-of to AI coding agents (Claude Code, Cursor, OpenCode):
  - observe_run: run a command, classify boundary/side, log to cases.jsonl
  - walk_step:   O(1) 3-point cycle/drift detector (k = (e_now + e_prev) / e_last)
  - search_cases: query prior boundary observations
"""
import json
import os
import shlex
import sys
from collections import Counter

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
    {
        "name": "patterns",
        "description": (
            "Summarize recurring failure patterns across all stored observations: "
            "which boundary classes repeat and which exact error signatures recur. "
            "Use before retrying to see if this failure is a known loop."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "explore",
        "description": (
            "Wave-search solver: given a target expression (e.g. 'x*x-2') or the path "
            "to a verifier.py, search for a solution and return it, learning move "
            "weights across runs. Offload a bounded search instead of hand-looping."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "An expression, or a path to a verifier.py file"},
                "int": {"type": "boolean", "description": "Search integers only (default false)"},
                "waves": {"type": "number", "description": "Max waves (default 150)"},
            },
            "required": ["target"],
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

    if name == "patterns":
        cases = core.load_cases()
        cls = Counter(x.get("class") for c in cases for x in c["observations"] + c["inferences"])
        sig = Counter(c["signature"] for c in cases if c["signature"])
        out = {
            "cases": len(cases),
            "classes": [{"class": k, "count": v} for k, v in cls.most_common()],
            "recurring_signatures": [
                {
                    "signature": k,
                    "count": v,
                    "example": " ".join(next(c for c in cases if c["signature"] == k)["command"]),
                }
                for k, v in sig.most_common() if v > 1
            ],
        }
        return json.dumps(out, indent=2)

    if name == "explore":
        from . import explore as _ex
        t = args["target"]
        is_i = bool(args.get("int", False))
        waves = int(args.get("waves", 150))
        width = 48
        bounds = (-100.0, 100.0) if is_i else (-10.0, 10.0)
        if os.path.isfile(t):
            vf, vn, dm, di, tol = _ex.load_file(t)
            lbl = os.path.basename(t)
        else:
            vf, vn, dm, di = _ex.compile_inline(t, is_i)
            tol = 0.0 if is_i else 1e-6
            lbl = t
        pri = _ex.load_priors(dm, di)
        ex = _ex.WaveExplorer(vf, dm, di, bounds, width, tol, priors=pri)
        st, err, best, w, _sy = ex.run(waves, lbl)
        solved = err <= tol
        _ex.save_priors(dm, di, w, ex.vocab, solved, st)
        sol = dict(zip(vn, best)) if isinstance(best, list) and len(best) == len(vn) else best
        top = {k: round(w[k], 2) for k in sorted(w, key=w.get, reverse=True)[:4]}
        return json.dumps(
            {"target": lbl, "waves": st, "err": err, "solved": solved, "solution": sol, "top_moves": top},
            indent=2, default=str,
        )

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
                "serverInfo": {"name": "error-of", "version": "0.4.0"},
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
