"""SQLite snapshots. Never hold a database transaction while waiting for a model."""

import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path


class SessionConflict(Exception):
    """A newer turn committed while this one was running."""


@dataclass(frozen=True)
class Session:
    user: str
    window: str

    def __post_init__(self):
        if any(not s.strip() or len(s) > 100 for s in (self.user, self.window)):
            raise ValueError("用户和窗口标识需为 1 到 100 个字符")


@dataclass
class State:
    memory: list[str] = field(default_factory=list)
    recent: list[dict] = field(default_factory=list)
    todos: list[dict] = field(default_factory=list)


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS sessions(
                user TEXT NOT NULL, window TEXT NOT NULL,
                version INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(user, window))""")

    def windows(self, user: str) -> list[str]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT window FROM sessions WHERE user=? ORDER BY window", (user,))
            return [row[0] for row in rows]

    def load(self, session: Session) -> tuple[int, State]:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT version, data FROM sessions WHERE user=? AND window=?",
                (session.user, session.window),
            ).fetchone()
        return (row[0], State(**json.loads(row[1]))) if row else (0, State())

    def save(self, session: Session, version: int, state: State):
        data = json.dumps(asdict(state), ensure_ascii=False)
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.execute(
                """INSERT INTO sessions VALUES (?, ?, ?, ?)
                   ON CONFLICT(user, window) DO UPDATE
                   SET version=excluded.version, data=excluded.data
                   WHERE sessions.version=?""",
                (session.user, session.window, version + 1, data, version),
            )
            if result.rowcount != 1:
                raise SessionConflict("此窗口已有新消息，本轮未保存，请重试")
