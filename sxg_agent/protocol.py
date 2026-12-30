"""One model response describes exactly one transition."""

import json
import os
from typing import Protocol
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class ModelError(Exception):
    pass


class InvalidDecision(Exception):
    pass


class Model(Protocol):
    def complete(self, messages: list[dict]) -> str: ...


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("重复字段")
    return obj


def parse(raw: str) -> dict:
    if not isinstance(raw, str) or len(raw) > 8192:
        raise InvalidDecision("请输出长度不超过 8192 字符的单个 JSON 对象")
    try:
        obj = json.loads(raw, object_pairs_hook=_unique)
        encode(obj).encode("utf-8")  # reject NaN, Infinity and unpaired surrogates
    except (ValueError, RecursionError) as exc:
        raise InvalidDecision("请输出合法 JSON，不要代码围栏或重复键") from exc
    if not isinstance(obj, dict):
        raise InvalidDecision("决策必须是 JSON 对象")
    summary = obj.pop("summary", "")
    if not isinstance(summary, str) or len(summary) > 160:
        raise InvalidDecision("summary 应为 160 字以内的字符串")
    match obj:
        case {"action": "call", "name": str(name), "arguments": dict()} if len(obj) == 3:
            if not name.strip() or len(name) > 64:
                raise InvalidDecision("工具名长度应为 1 至 64")
        case {"action": "final", "answer": str(answer)} if len(obj) == 2:
            if not answer.strip() or len(answer) > 4000:
                raise InvalidDecision("answer 应为 1 至 4000 字的非空文本")
        case _:
            raise InvalidDecision("只能选择 call(name, arguments 对象) 或 final(answer 文本)")
    return {**obj, "summary": summary}


class ChatModel:
    """OpenAI-compatible Chat Completions transport. Decisions live in content."""

    def __init__(self, base_url: str, model: str, api_key: str = "", timeout: float = 45):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    @classmethod
    def from_env(cls):
        model = os.getenv("SXG_MODEL")
        base = os.getenv("SXG_BASE_URL", "https://api.openai.com/v1")
        key = os.getenv("SXG_API_KEY", "")
        if not model or (base.rstrip("/") == "https://api.openai.com/v1" and not key):
            raise ModelError(
                "请配置 SXG_MODEL 和 SXG_API_KEY，本地模型可指定 SXG_BASE_URL。离线体验用 --demo"
            )
        return cls(base, model, key)

    def complete(self, messages: list[dict]) -> str:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        body = encode({"model": self.model, "messages": messages, "stream": False})
        try:
            request = Request(self.url, data=body.encode(), headers=headers)
            with urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read(1_048_576))
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise ValueError()
            return content
        except HTTPError as exc:
            raise ModelError(f"模型服务 HTTP {exc.code}，请检查接口、权限或额度") from exc
        except (OSError, ValueError, KeyError, IndexError, TypeError, RecursionError) as exc:
            raise ModelError("模型连接失败、超时或返回格式异常") from exc
