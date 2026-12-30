import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from sxg_agent import context
from sxg_agent.memory import Session, SessionConflict, State, Store
from sxg_agent.protocol import InvalidDecision, ModelError, encode, parse
from sxg_agent.runtime import Agent, StepLimit
from sxg_agent.tools import Tool, builtins, fields


def call(name, **args):
    return encode({"action": "call", "name": name, "arguments": args, "summary": "日志专用"})


def final(text):
    return encode({"action": "final", "answer": text})


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state.db"
        self.store = Store(self.path)
        self.session = Session("A", "1")
        self.model = Mock()
        self.tools = builtins()
        self.events = []
        self.agent = Agent(self.model, self.tools, self.store, trace=self.events.append)

    def messages(self, index=-1):
        return self.model.complete.call_args_list[index].args[0]

    def test_plain_followup(self):
        self.model.complete.side_effect = [final("我记住了海星"), final("海星")]
        self.agent.chat(self.session, "代号是海星")
        self.assertEqual(self.agent.chat(self.session, "代号是什么？"), "海星")
        messages = self.messages()
        self.assertEqual(messages[1]["content"], "代号是海星")
        self.assertEqual(json.loads(messages[2]["content"])["answer"], "我记住了海星")
        self.assertEqual(messages[-1]["content"], "代号是什么？")
        self.assertEqual([e["event"] for e in self.events], ["committed"] * 2)

    def test_weather_conditional_todo_and_calculation(self):
        self.model.complete.side_effect = [
            call("weather", city="北京"),
            call("todo", action="add", text="带伞"),
            final("已记录"),
            call("calculator", expression="18+5"),
            final("23"),
        ]
        self.agent.chat(self.session, "北京下雨就记带伞")
        self.assertEqual(
            json.loads(self.messages(1)[-1]["content"])["observation"]["data"]["sky"], "小雨"
        )
        self.assertIn("带伞", self.messages(2)[-1]["content"])
        self.assertEqual(self.agent.chat(self.session, "刚才气温加 5？"), "23")
        self.assertIn('"celsius":18', self.messages(3)[2]["content"])
        self.assertEqual(json.loads(self.messages()[-1]["content"])["observation"]["data"], 23)
        self.assertEqual([e["step"] for e in self.events], [1, 2, 3, 1, 2])
        self.assertEqual(self.events[0]["summary"], "日志专用")
        self.assertNotIn("日志专用", encode(self.messages()))
        self.assertNotIn("带伞", encode(self.events))

    def test_window_user_and_restart_isolation(self):
        sessions = [Session("A", "1"), Session("A", "2"), Session("B", "1")]
        labels = ["带蓝伞", "周报复核", "订车票"]
        for session, text in zip(sessions, labels):
            self.model.complete.side_effect = [call("todo", action="add", text=text), final("已记")]
            self.agent.chat(session, text)
            self.assertEqual(len(self.messages(-2)), 2)
        self.assertEqual(self.store.windows("A"), ["1", "2"])
        self.assertEqual(self.store.windows("B"), ["1"])
        for session, label in zip(sessions, labels):
            agent = Agent(self.model, self.tools, Store(self.path))
            self.model.complete.side_effect = [call("todo", action="list"), final(label)]
            agent.chat(session, "还有什么？")
            data = json.loads(self.messages()[-1]["content"])["observation"]["data"]
            self.assertEqual([item["text"] for item in data], [label])
            for other in set(labels) - {label}:
                self.assertNotIn(other, encode(self.messages()))

    def test_new_tool_without_router_changes(self):
        self.tools.register(Tool("ping", "连通检查", fields(), lambda args, state: "pong"))
        self.model.complete.side_effect = [call("ping"), final("连通")]
        self.agent.chat(self.session, "检查")
        self.assertIn(encode(self.tools.schemas()), self.messages(0)[0]["content"])
        self.assertIn("pong", self.messages()[-1]["content"])

    def test_corrections_share_budget(self):
        self.model.complete.side_effect = [
            "bad json",
            call("absent"),
            call("todo", action="add", window="2"),
            call("calculator", expression="1/0"),
            call("calculator", expression="2+2"),
            final("4"),
        ]
        self.assertEqual(self.agent.chat(self.session, "算一下"), "4")
        self.assertIn("protocol_error", self.messages(1)[-1]["content"])
        self.assertEqual(
            [e["ok"] for e in self.events if e["event"] == "tool"], [False, False, False, True]
        )
        self.assertFalse(self.store.load(self.session)[1].todos)

    def test_immutable_observations(self):
        self.model.complete.side_effect = [
            call("todo", action="add", text="测试"),
            call("todo", action="complete", id=1),
            final("完成"),
        ]
        self.agent.chat(self.session, "创建再完成")
        state = self.store.load(self.session)[1]
        self.assertFalse(state.recent[0]["tools"][0]["result"]["data"]["done"])
        self.assertTrue(state.todos[0]["done"])

    def test_limit_rolls_back(self):
        self.model.complete.side_effect = [call("todo", action="add", text="临时")] + ["{}"] * 5
        with self.assertRaises(StepLimit):
            self.agent.chat(self.session, "测试")
        self.assertEqual(self.model.complete.call_count, 6)
        self.assertEqual(self.store.load(self.session), (0, State()))
        self.assertEqual(self.events[-1]["event"], "limit")

    def test_model_error_rolls_back(self):
        self.model.complete.side_effect = [call("todo", action="add", text="撤销"), ModelError()]
        with self.assertRaises(ModelError):
            self.agent.chat(self.session, "测试")
        self.assertEqual(self.store.load(self.session), (0, State()))

    def test_concurrent_commit(self):
        for version in [0, 1]:
            self.store.save(self.session, version, State(memory=["先到"]))
            with self.assertRaises(SessionConflict):
                self.store.save(self.session, version, State(memory=["迟到"]))
            self.assertEqual(self.store.load(self.session)[1].memory, ["先到"])

    def test_memory_recall_expiration_and_durable_todo(self):
        self.model.complete.side_effect = [call("todo", action="add", text="持久项")] + [
            final("好")
        ] * 15
        for i in range(15):
            self.agent.chat(self.session, f"消息-{i}号")
            if i == 5:
                self.assertIn("消息-0号", json.loads(self.messages()[1]["content"])["memory"][0])
        state = self.store.load(self.session)[1]
        self.assertEqual((len(state.memory), len(state.recent)), (8, 4))
        self.assertNotIn("消息-0号", encode(self.messages()))
        self.assertNotIn("持久项", encode(self.messages()))
        self.assertEqual(state.todos[0]["text"], "持久项")

    def test_context_budget(self):
        self.model.complete.return_value = final("长" * 4000)
        for i in range(7):
            request = str(i) * 2000
            self.agent.chat(self.session, request)
            self.assertLessEqual(
                sum(len(m["content"]) for m in self.messages()), context.MAX_CONTEXT
            )
            self.assertEqual(self.messages()[-1]["content"], request)
        with self.assertRaises(ValueError):
            self.agent.chat(self.session, "问" * 2001)
        with self.assertRaises(context.ContextFull):
            context.build([{"description": "a" * context.MAX_CONTEXT}], State(), "问", [])

    def test_strict_protocol(self):
        for raw in [
            "null",
            "[]",
            "plain",
            final(" "),
            '{"action":"call","arguments":[],"name":"x"}',
            '{"action":"final","answer":"a","answer":"b"}',
            '{"action":"final","answer":"ok","name":"todo"}',
            '{"action":"call","name":"x","arguments":{"n":NaN}}',
        ]:
            with self.subTest(raw=raw), self.assertRaises(InvalidDecision):
                parse(raw)
