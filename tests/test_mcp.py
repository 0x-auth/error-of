import io
import json
import unittest
from unittest.mock import patch

from error_of import mcp


class TestMCP(unittest.TestCase):
    def _rpc(self, messages):
        raw = "\n".join(json.dumps(m) for m in messages) + "\n"
        out = io.StringIO()
        with patch("sys.stdin", io.StringIO(raw)), patch("sys.stdout", out):
            rc = mcp.serve()
        self.assertEqual(rc, 0)
        return [json.loads(line) for line in out.getvalue().strip().splitlines()]

    def test_initialize_and_tools_list(self):
        res = self._rpc([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ])
        self.assertEqual(res[0]["result"]["serverInfo"]["name"], "error-of")
        names = [t["name"] for t in res[1]["result"]["tools"]]
        self.assertEqual(names, ["observe_run", "walk_step", "search_cases", "patterns", "explore"])

    def test_walk_step_detects_cycle(self):
        res = self._rpc([
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "walk_step", "arguments": {"walk_id": "unit_test", "error": 5}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "walk_step", "arguments": {"walk_id": "unit_test", "error": -5}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "walk_step", "arguments": {"walk_id": "unit_test", "error": 5}}},
        ])
        payload = json.loads(res[2]["result"]["content"][0]["text"])
        self.assertEqual(payload["state"], "cycling")
        self.assertEqual(payload["k"], -2.0)


if __name__ == "__main__":
    unittest.main()
