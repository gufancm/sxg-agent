"""Tool schemas are the single source of truth for both prompting and validation."""

import ast
import math
import operator
from dataclasses import dataclass
from typing import Callable

from jsonschema import Draft202012Validator

from .memory import State


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[[dict, State], object]


class Registry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool):
        if not tool.name or tool.name in self._tools:
            raise ValueError(f"工具名为空或重复: {tool.name}")
        Draft202012Validator.check_schema(tool.parameters)
        self._tools[tool.name] = tool

    def schemas(self) -> list[dict]:
        return [
            {"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in self._tools.values()
        ]

    def call(self, name: str, args: dict, state: State) -> dict:
        tool = self._tools.get(name)
        if tool is None:
            return {"ok": False, "error": "未知工具，请使用注册表中的名称"}
        error = next(Draft202012Validator(tool.parameters).iter_errors(args), None)
        if error:
            return {"ok": False, "error": f"参数错误 {error.json_path}: {error.message[:200]}"}
        try:
            return {"ok": True, "data": tool.run(args, state)}
        except (ValueError, ArithmeticError) as exc:
            return {"ok": False, "error": str(exc)[:200]}
        except Exception:
            return {"ok": False, "error": "工具内部异常，请调整请求或告知用户"}


_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}


def calculator(args: dict, _: State):
    try:
        root = ast.parse(args["expression"].strip(), mode="eval")
    except SyntaxError:
        raise ValueError("算式语法错误") from None

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            n = node.value
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            n = _BINARY[type(node.op)](visit(node.left), visit(node.right))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            n = visit(node.operand)
            return -n if isinstance(node.op, ast.USub) else n
        else:
            raise ValueError("只支持数字、括号和 + - * / %")
        if abs(n) > 10**100 or not math.isfinite(n):
            raise ValueError("计算结果超出范围")
        return n

    return visit(root.body)


def search(args: dict, _: State):
    docs = [
        "周报模板：本周完成、风险与阻塞、下周计划。",
        "雨天出行：带伞，注意路滑，预留通勤时间。",
        "项目验收：检查功能、测试、运行说明和问题记录。",
    ]
    query = args["query"].strip().lower()
    return {"mock": True, "hits": [doc for doc in docs if query in doc.lower()]}


def weather(args: dict, _: State):
    city = args["city"].strip().removesuffix("市")
    forecasts = {"北京": ("小雨", 18), "上海": ("晴", 26), "杭州": ("多云", 23)}
    if city not in forecasts:
        raise ValueError("模拟天气仅包含北京、上海、杭州")
    sky, celsius = forecasts[city]
    return {"mock": True, "city": city, "sky": sky, "celsius": celsius}


def todo(args: dict, state: State):
    items = state.todos
    match args["action"]:
        case "list":
            return items
        case "add":
            text = args["text"].strip()
            for item in items:
                if item["text"] == text and not item["done"]:
                    return item
            if len(items) >= 20:
                raise ValueError("演示版每个窗口最多保存 20 条待办（含已完成）")
            item = {"id": len(items) + 1, "text": text, "done": False}
            items.append(item)
            return item
        case "complete":
            for item in items:
                if item["id"] == args["id"]:
                    item["done"] = True
                    return item
            raise ValueError("没有这个编号的待办")


def fields(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def string(limit):
    return {"type": "string", "minLength": 1, "maxLength": limit, "pattern": r"\S"}


def builtins() -> Registry:
    registry = Registry()
    registry.register(
        Tool(
            "calculator",
            "计算含括号、加减乘除和取余的算式",
            fields(expression=string(120)),
            calculator,
        )
    )
    registry.register(
        Tool(
            "search",
            "在模拟资料库按子串搜索，用短关键词，如周报、雨天、验收",
            fields(query=string(80)),
            search,
        )
    )
    registry.register(
        Tool("weather", "模拟天气，城市为北京、上海或杭州", fields(city=string(20)), weather)
    )
    registry.register(
        Tool(
            "todo",
            "当前窗口的待办，支持添加、列出、按编号完成",
            {
                "oneOf": [
                    fields(action={"const": "add"}, text=string(80)),
                    fields(action={"const": "list"}),
                    fields(action={"const": "complete"}, id={"type": "integer", "minimum": 1}),
                ]
            },
            todo,
        )
    )
    return registry
