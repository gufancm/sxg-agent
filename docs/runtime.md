# 跟着一次天气查询读懂 Agent Runtime

建议先打开 [Agent.chat](../sxg_agent/runtime.py)，再运行 `uv run python -m sxg_agent --demo --trace`。读第一段日志时，重点看同一个 run 下的 step 1、2、3。

## 1. 区分一轮对话和一次模型调用

用户说“查北京天气，若下雨帮我记待办带伞”。从收到这句话到给出最终答复，算一轮对话。这个例子需要三次模型调用，每次叫一步。

| 步 | 本次新增的输入 | 预期模型动作 | 运行时做什么 |
| --- | --- | --- | --- |
| 1 | 用户请求 | call weather，北京 | 校验 city，返回小雨、18°C |
| 2 | 上次调用和实际天气 | call todo，添加带伞 | 在本轮快照中新增 id=1，返回记录 |
| 3 | 两次调用及结果 | final | 将问答和待办一起写入 SQLite，再把答案交给用户 |

如果第一步查到上海为晴，这个条件请求应跳过添加，第二步即可返回。是否满足条件由模型依据工具结果判断。Python 没有写死“下雨就添加”的业务分支。离线 demo 固定了模型输出，实际模型可能选择不同路径。

## 2. 一次 chat 持有哪些状态

- `Session(user, window)` 来自调用入口。模型无权指定 SQLite 查询的用户和窗口。
- `version, state = store.load(session)` 为当前调用取出一份独立快照。不存在时从版本 0 和空状态开始。之后的网络等待不会占用 SQLite 写锁。
- `state.recent` 是已提交的最近问答，`state.memory` 是更早的短摘录，`state.todos` 是当前窗口的结构化任务。
- `turn` 只属于这次调用。它先有 input 和空的 tools 列表，收到 final 时才有 answer。
- `correction` 保存最近一次格式错误。模型纠正后清空。运行编号 run 只用于把日志串在一起。

这使单个 Agent 实例可以处理不同窗口。重新创建实例时，只需给它相同的数据库路径和会话标识。

## 3. 模型如何知道有哪些工具

[Registry.register](../sxg_agent/tools.py) 拒绝重复名称并检查 JSON Schema 的合法性。`schemas()` 只导出名称、描述和参数 schema，Python 函数保留在本地。模型看到的 weather 定义如下。

```json
{
  "name": "weather",
  "description": "模拟天气，城市为北京、上海或杭州",
  "parameters": {
    "type": "object",
    "properties": {
      "city": {"type": "string", "minLength": 1, "maxLength": 20, "pattern": "\\S"}
    },
    "required": ["city"],
    "additionalProperties": false
  }
}
```

[context.build](../sxg_agent/context.py) 把导出的数组追加到系统提示。[ChatModel.complete](../sxg_agent/protocol.py) 发送聊天消息，读取 `choices[0].message.content`。这里使用自定义的 JSON 文本协议，服务端无需提供原生 function calling。仅返回原生 tool_calls 且 content 为空的接口需要另写适配器。

示例第一步模型输出如下。

```json
{"action":"call","name":"weather","arguments":{"city":"北京"},"summary":"先确认是否下雨"}
```

`parse` 先检查长度与 JSON 格式，拒绝重复键、非法数值，再取出可选的 summary。剩余字段必须精确匹配两种结构之一。

- call 需要字符串 name 和对象 arguments。
- final 需要非空字符串 answer。不能同时夹带调用参数。

summary 是模型给用户看的简短决策说明，仅用于 trace。运行时不请求或保存私有思维链。即使模型省略说明，动作和参数仍须通过完整校验。

## 4. 工具结果如何改变下一步

运行时取出名字，查找已注册的函数。调用之前用相同的 schema 校验实参。比如 `todo.add` 需要 text，传入额外的 window 字段会失败。合法调用才执行 `tool.run(args, state)`。

执行结果被包成 `{"ok":true,"data":...}` 或 `{"ok":false,"error":"..."}`。第二步模型看到的尾部消息在逻辑上如下表所示。

| role | content |
| --- | --- |
| user | 查北京天气，若下雨帮我记待办带伞。 |
| assistant | `{"action":"call","name":"weather","arguments":{"city":"北京"}}` |
| user | `{"observation":{"ok":true,"data":{"mock":true,"city":"北京","sky":"小雨","celsius":18}}}` |

这里用 user 角色下的 observation 显式标注外部数据，避免构造没有对应原生调用 ID 的 tool 消息。模型接着选择添加待办。运行时对每次结果做 JSON 快照，否则“完成待办”可能顺带修改“添加待办”那一步引用的对象，导致回看日志时看到错误的先后状态。

第二次工具调用后，循环再次从原始请求和累积的两条记录组装消息。直到模型输出如下对象才会结束本轮。

```json
{"action":"final","answer":"北京模拟天气为小雨，18°C。已记下带伞。"}
```

## 5. 提交和并发

`remember` 把这轮记录追加到近期历史并维护摘录。随后 `Store.save` 在一个 SQL 语句中提交整份状态。假设两个进程同时读到版本 7，第一个写入版本 8，第二个尝试提交时数据库中的版本已经不等于 7。第二次写入影响 0 行，触发 SessionConflict，提示用户重试。不同窗口使用不同主键。

仅当提交成功，chat 才返回最终答案。在模型超时、耗尽步数或发生写冲突时，本轮暂存的待办会随快照一起丢弃。此保证只覆盖当前 SQLite 快照。将来加入发送邮件等外部操作，需要另行设计确认、幂等和重试机制。

## 6. 追问与压缩的取舍

“把刚才的周报改短”需要上次的原文。近期历史保留问答全文，模型可以直接 final。“把刚才气温加 5”还需要天气结果，即使上次助手只回答“已记下”，近期的 past_tools 仍能提供 18 这个数，模型可生成 `calculator({"expression":"18+5"})`。

当第 5 轮完成，最早一轮被摘成至多 120 字的问题、240 字的工具事实和 160 字的回答。摘录超过 8 条就淘汰最早的一条。第 14 轮询问第 1 轮的任意细节时可能已无法恢复，模型应要求用户补充。待办仍可通过 list 准确查询。

每次发请求前先给系统提示和本轮数据预留空间，再逐轮尝试加入最近问答以及能放下的历史工具证据，最后尽量加入摘录。问答成对保留。单次工具结果编码后超过 3,000 字符时改发带 truncated 标记的 1,200 字符预览。当前任务本身超出预算时，抛出 ContextFull 提示拆分。更复杂的方案可按真实 token 数预算并对旧记忆做相关性检索。

## 7. 失败路径与调试

| 现象 | 处理 |
| --- | --- |
| 非法 JSON、混合动作 | 不执行工具，下次请求附 protocol_error，不回放原始无效文本 |
| 未注册工具、参数错误、除零 | 产生失败 observation，允许模型调整或向用户说明 |
| 一直纠错或调用工具 | 每次模型调用都消耗一步，默认 6 步用完抛出 StepLimit |
| HTTP 401、网络异常、超时 | 转为 ModelError，终止本轮，CLI 可继续接收下一条消息 |
| 并发覆盖风险 | SessionConflict，不自动重复执行工具 |

工具的 ok=true 表示本次函数执行成功。看到 committed 才能确认写入。模型的最终自然语言仍可能描述有误，调试时以实际工具结果和数据库为准。

## 8. 扩展练习

向已有注册表加入一个只读工具即可，主循环无需增加路由条件。

```python
from sxg_agent.tools import Tool, builtins, fields, string

registry = builtins()
registry.register(Tool(
    "length",
    "统计文本的字符数",
    fields(text=string(200)),
    lambda args, state: len(args["text"]),
))
# 创建 Agent 时把 registry 作为第二个参数传入。
```

自定义工具应返回可 JSON 序列化的数据。写工具先做完可能失败的检查，再修改快照。外部工具还应设置自己的超时。可参照 [动态注册测试](../tests/test_runtime.py) 检查 schema 出现在 system 消息中且执行结果进入下一步。
