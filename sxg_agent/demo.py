"""Deterministic model responses for an offline walkthrough of the real runtime."""

from .memory import Session, Store
from .protocol import encode
from .runtime import Agent
from .tools import builtins


class Replay:
    def __init__(self, decisions):
        self.responses = iter(decisions)

    def complete(self, messages):
        return encode(next(self.responses))


def demo(store: Store, trace):
    def call(name, summary, **arguments):
        return dict(action="call", name=name, arguments=arguments, summary=summary)

    def final(text):
        return dict(action="final", answer=text)

    script = [
        (
            "1",
            "查北京天气，若下雨帮我记待办带伞。",
            [
                call("weather", "先确认是否下雨", city="北京"),
                call("todo", "模拟预报为小雨，满足条件", action="add", text="带伞"),
                final("北京模拟天气为小雨，18°C。已记下带伞。"),
            ],
        ),
        (
            "2",
            "查周报模板，本周完成登录功能，帮我写周报，记待办下周补测试。",
            [
                call("search", "查周报格式", query="周报"),
                call("todo", "记录下周计划", action="add", text="补测试"),
                final("按模拟模板整理：本周完成登录功能，风险待确认，下周补测试。已记待办。"),
            ],
        ),
        ("2", "把刚才的周报改成一句话。", [final("本周完成登录功能，下周将补充测试。")]),
        (
            "1",
            "刚才的温度加 5 是多少？再列出这里的待办。",
            [
                call("calculator", "使用本窗口上次查到的气温", expression="18+5"),
                call("todo", "仅查询本窗口", action="list"),
                final("23°C。本窗口待办：带伞。"),
            ],
        ),
        (
            "2",
            "那这个窗口呢？",
            [call("todo", "查询周报所在窗口的待办", action="list"), final("本窗口待办：补测试。")],
        ),
    ]
    print("离线回放 · 模型决策预设，工具与 SQLite 实际执行，使用临时库")
    for window, question, decisions in script:
        session = Session("A", window)
        print(f"\n[A/{window}] {question}", flush=True)
        agent = Agent(Replay(decisions), builtins(), store, trace=trace)
        print(agent.chat(session, question), flush=True)
        print("库中待办", store.load(session)[1].todos)
