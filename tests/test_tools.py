import unittest

from jsonschema.exceptions import SchemaError

from sxg_agent.memory import State
from sxg_agent.tools import Tool, builtins, fields


class ToolsTest(unittest.TestCase):
    def setUp(self):
        self.state = State()
        self.tools = builtins()

    def invoke(self, name, **args):
        return self.tools.call(name, args, self.state)

    def test_arithmetic(self):
        self.assertEqual(self.invoke("calculator", expression="-(3+2)*4/2")["data"], -10)
        for expr in ("1/0", "1+", "2**30", "True", "abs(-3)", "1e999", "1" * 121):
            with self.subTest(expr=expr):
                self.assertFalse(self.invoke("calculator", expression=expr)["ok"])

    def test_mock_sources(self):
        self.assertIn("下周", self.invoke("search", query="周报")["data"]["hits"][0])
        self.assertEqual(self.invoke("search", query="不存在")["data"]["hits"], [])
        self.assertEqual(self.invoke("weather", city="上海市")["data"]["sky"], "晴")
        self.assertFalse(self.invoke("weather", city="未知")["ok"])

    def test_todo_schema_and_idempotence(self):
        for args in (
            {"action": "complete", "id": "1"},
            {"action": "add", "text": " "},
            {"action": "add", "text": "a", "user": "B"},
            {"action": "list", "id": 1},
        ):
            self.assertFalse(self.invoke("todo", **args)["ok"])
        for _ in range(2):
            self.invoke("todo", action="add", text="相同")
        self.assertEqual(len(self.state.todos), 1)
        self.assertTrue(self.invoke("todo", action="complete", id=1)["data"]["done"])
        self.assertFalse(self.invoke("todo", action="complete", id=99)["ok"])

    def test_registration_and_exception_boundary(self):
        def broken(args, state):
            raise RuntimeError("private diagnostic")

        with self.assertRaises(ValueError):
            self.tools.register(Tool("todo", "重复", fields(), broken))
        with self.assertRaises(SchemaError):
            self.tools.register(Tool("bad", "非法", {"type": "nonsense"}, broken))
        self.tools.register(Tool("broken", "异常", fields(), broken))
        result = self.invoke("broken")
        self.assertFalse(result["ok"])
        self.assertNotIn("private", result["error"])
