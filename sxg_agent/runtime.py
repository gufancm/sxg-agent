"""The entire agent loop. No agent framework, router, or keyword matching."""

import json
from time import monotonic
from uuid import uuid4

from . import context
from .memory import Session, Store
from .protocol import InvalidDecision, Model, encode, parse
from .tools import Registry


class StepLimit(Exception):
    pass


class Agent:
    def __init__(
        self, model: Model, tools: Registry, store: Store, *, max_steps: int = 6, trace=None
    ):
        if max_steps < 1:
            raise ValueError("max_steps 必须为正数")
        self.model, self.tools, self.store = model, tools, store
        self.max_steps = max_steps
        self.trace = trace

    def chat(self, session: Session, question: str) -> str:
        if not question.strip() or len(question) > context.MAX_INPUT:
            raise ValueError(f"输入应为 1 至 {context.MAX_INPUT} 字的非空文本")
        version, state = self.store.load(session)
        turn = {"input": question, "tools": []}
        correction = ""
        run_id = uuid4().hex[:12]
        schemas = self.tools.schemas()

        def emit(event, **fields):
            if self.trace:
                self.trace({"run": run_id, "step": step, "event": event, **fields})

        for step in range(1, self.max_steps + 1):
            messages = context.build(schemas, state, question, turn["tools"], correction)
            raw = self.model.complete(messages)
            try:
                decision = parse(raw)
            except InvalidDecision as exc:
                correction = str(exc)
                emit("invalid", error=correction)
                continue

            correction = ""
            if decision["action"] == "final":
                turn["answer"] = decision["answer"]
                context.remember(state, turn)
                self.store.save(session, version, state)
                emit("committed", summary=decision["summary"])
                return turn["answer"]

            name, args = decision["name"], decision["arguments"]
            started = monotonic()
            result = self.tools.call(name, args, state)
            emit(
                "tool",
                name=name,
                ok=result["ok"],
                summary=decision["summary"],
                elapsed_ms=round((monotonic() - started) * 1000, 2),
            )
            # Snapshot mutable tool data now, so later writes cannot rewrite earlier observations.
            text = encode(result)
            snapshot = (
                json.loads(text)
                if len(text) <= 3000
                else {"ok": result["ok"], "truncated": True, "preview": context.clip(text, 1200)}
            )
            turn["tools"].append({"name": name, "arguments": args, "result": snapshot})

        emit("limit")
        raise StepLimit(f"已达 {self.max_steps} 次模型调用上限，本轮对话和待办未保存")
