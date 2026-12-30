import argparse
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .context import ContextFull
from .demo import demo
from .memory import Session, SessionConflict, Store
from .protocol import ChatModel, ModelError, encode
from .runtime import Agent, StepLimit
from .tools import builtins

ERRORS = (ModelError, SessionConflict, ContextFull, StepLimit, ValueError, sqlite3.Error, OSError)


def log(event):
    print(encode(event), file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="sxg-agent · 多窗口命令行助手")
    parser.add_argument("--user", default="A")
    parser.add_argument("--window", default="1")
    parser.add_argument("--db", default=".sxg/sessions.sqlite3")
    parser.add_argument("--max-steps", type=int, default=6)
    parser.add_argument("--trace", action="store_true", help="输出 JSON 执行日志到 stderr")
    parser.add_argument("--demo", action="store_true", help="离线回放，不读写个人会话")
    parser.add_argument("-m", "--message", help="发送单条消息后退出")
    args = parser.parse_args()
    trace = log if args.trace else None
    if args.demo:
        with TemporaryDirectory() as tmp:
            demo(Store(Path(tmp) / "demo.db"), trace)
        return

    session = Session(args.user, args.window)
    model = ChatModel.from_env()
    store = Store(args.db)
    agent = Agent(model, builtins(), store, max_steps=args.max_steps, trace=trace)
    if args.message is not None:
        print(agent.chat(session, args.message))
        return

    print("/switch 窗口名  切换或新建   /sessions  列出窗口   /quit  退出")
    while True:
        try:
            text = input(f"[{session.user}/{session.window}] > ").strip()
            if text == "/quit":
                return
            if text == "/sessions":
                print(store.windows(session.user))
            elif text.startswith("/switch "):
                session = Session(session.user, text[8:].strip())
            elif text:
                print(agent.chat(session, text))
        except ERRORS as exc:
            print(f"错误：{exc}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        print()
    except ERRORS as exc:
        sys.exit(f"错误：{exc}")
