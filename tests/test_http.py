"""Exercise the CLI through a real HTTP socket. No provider credentials needed."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from sxg_agent.memory import Session, Store
from sxg_agent.protocol import ChatModel, ModelError, encode
from sxg_agent.runtime import Agent
from sxg_agent.tools import builtins


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers.get("Authorization"), req))
        if req["model"] == "denied":
            self.send_error(401)
            return
        messages = req["messages"]
        if len(messages) == 2:
            decision = {"action": "call", "name": "calculator", "arguments": {"expression": "7*8"}}
        else:
            result = json.loads(messages[-1]["content"])["observation"]["data"]
            decision = {"action": "final", "answer": str(result)}
        data = {"choices": [{"message": {"content": encode(decision)}}]}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(encode(data).encode())


class HTTPTest(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.requests = []
        self.requests = server.requests
        self.url = f"http://127.0.0.1:{server.server_port}/v1"
        thread = threading.Thread(target=server.serve_forever, args=(0.04,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

    def test_cli_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "cli.db"
            result = subprocess.run(
                [sys.executable, "-m", "sxg_agent", "--db", str(db), "--trace", "-m", "七乘八"],
                capture_output=True,
                encoding="utf-8",
                timeout=20,
                env={
                    **os.environ,
                    "SXG_BASE_URL": self.url,
                    "SXG_API_KEY": "test-only",
                    "SXG_MODEL": "stub",
                    "NO_PROXY": "127.0.0.1",
                    "PYTHONUTF8": "1",
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "56")
            self.assertNotIn("test-only", result.stderr)
            self.assertEqual(Store(db).load(Session("A", "1"))[0], 1)
        self.assertEqual(len(self.requests), 2)
        path, auth, req = self.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer test-only")
        self.assertEqual(req["model"], "stub")
        self.assertIn("parameters", req["messages"][0]["content"])
        self.assertEqual(req["messages"][1]["content"], "七乘八")

    def test_http_error(self):
        with (
            patch.dict(os.environ, NO_PROXY="127.0.0.1"),
            self.assertRaisesRegex(ModelError, "401"),
        ):
            ChatModel(self.url, "denied").complete([])

    @patch("sxg_agent.protocol.urlopen", side_effect=TimeoutError)
    def test_timeout(self, mock):
        with self.assertRaises(ModelError):
            ChatModel(self.url, "stub").complete([])


@unittest.skipUnless(os.getenv("SXG_LIVE") == "1", "设置 SXG_LIVE=1 才调用真实模型")
class LiveTest(unittest.TestCase):
    def test_live_tool_and_followup(self):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            agent = Agent(
                ChatModel.from_env(), builtins(), Store(Path(tmp) / "live.db"), trace=events.append
            )
            session = Session("test", "1")
            answer = agent.chat(session, "请使用计算器计算 37*19，以阿拉伯数字回答。")
            self.assertIn("703", answer)
            self.assertTrue(any(e.get("name") == "calculator" and e["ok"] for e in events))
            events.clear()
            answer = agent.chat(session, "刚才的结果再加 8，仍使用计算器，以阿拉伯数字回答。")
            self.assertIn("711", answer)
            self.assertTrue(any(e.get("name") == "calculator" and e["ok"] for e in events))
